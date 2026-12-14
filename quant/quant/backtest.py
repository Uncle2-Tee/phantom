"""Bar-based backtest engine. Deliberately pessimistic where it has to guess.

Rules that keep it honest
- A signal made on a bar's CLOSE is executed at the NEXT bar's OPEN (never at the price that triggered it).
- Bars are BID prices. Longs buy at ask (= bid + spread) and exit at bid; shorts do the reverse. Spread is paid on every trade.
- A stop and a target inside the same bar: we cannot know which came first, so the STOP wins (set both_hit="tp" to flip).
- A bar that opens beyond a stop fills at the open (gap), not at the stop.
- Position size comes from risk %: lots = risk money / (stop distance x tick value), rounded DOWN to the lot step.
  If even the minimum lot would risk more than allowed, the trade is skipped and counted.
- The same loss limits as live trading: daily loss (flatten, no new trades until the next UTC day) and max drawdown
  (flatten and stop for good).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Sequence

from .models import Bar, Entry, Exit, Instrument, Position
from .sizing import lots_for_risk
from .strategies.base import infer_timeframe


@dataclass
class BtConfig:
    instrument: Instrument
    balance: float = 10_000.0
    risk_pct: float = 1.0
    spread_points: float = 0.0        # used for bars with no spread data (MT5 points)
    slippage_points: float = 0.0      # extra cost on entries and stop exits (points)
    commission_per_lot: float = 0.0   # per side, in account currency
    max_spread_points: float = 0.0    # skip entries when the spread is wider than this (0 = off)
    max_daily_loss_pct: float = 3.0
    max_drawdown_pct: float = 10.0
    both_hit: str = "sl"              # sl | tp


@dataclass
class Trade:
    side: str
    open_t: int
    close_t: int
    entry: float
    exit: float
    sl: float
    tp: float | None
    volume: float
    pnl: float                  # net of commission
    r: float                    # pnl / money risked
    reason: str
    bars: int
    risk_money: float


@dataclass
class Result:
    cfg: BtConfig
    trades: list[Trade] = field(default_factory=list)
    equity: list[tuple[int, float]] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


@dataclass
class _Open:
    side: str
    entry: float
    sl: float
    tp: float | None
    volume: float
    open_t: int
    open_i: int
    risk_money: float
    bars: int = 0


def run_backtest(strategy, bars: Sequence[Bar], cfg: BtConfig, trade_from: int = 0) -> Result:
    from .metrics import compute

    inst, ts, tv, pt = cfg.instrument, cfg.instrument.tick_size, cfg.instrument.tick_value, cfg.instrument.point
    slip = cfg.slippage_points * pt
    bal = cfg.balance
    op: _Open | None = None
    pend: Entry | Exit | None = None
    trades: list[Trade] = []
    equity: list[tuple[int, float]] = []
    skipped: Counter = Counter()
    peak = last_eq = day_start = bal
    day = None
    halted = day_blocked = False
    n = len(bars)
    if getattr(strategy, "chart_s", 1) is None:           # multi-timeframe strategies need the chart timeframe
        strategy.bind_timeframe(infer_timeframe(bars))

    def pnl(side: str, entry: float, price: float, lots: float) -> float:
        return ((price - entry) if side == "buy" else (entry - price)) / ts * tv * lots

    def close(price: float, reason: str, t: int):
        nonlocal bal, op
        gross = pnl(op.side, op.entry, price, op.volume)
        comm = 2 * cfg.commission_per_lot * op.volume
        bal += gross - cfg.commission_per_lot * op.volume   # entry commission was taken at open
        net = gross - comm
        trades.append(Trade(op.side, op.open_t, t, op.entry, price, op.sl, op.tp, op.volume, net,
                            net / op.risk_money if op.risk_money else 0.0, reason, op.bars, op.risk_money))
        op = None

    for i, bar in enumerate(bars):
        sp = bar.spread if bar.spread > 0 else cfg.spread_points * pt
        d = bar.t // 86400
        if d != day:
            day, day_start, day_blocked = d, last_eq, False

        # ---- 1. execute what the strategy decided at the previous close, at this bar's open
        if pend is not None:
            act, pend = pend, None
            if isinstance(act, Exit):
                if op:
                    close(bar.o if op.side == "buy" else bar.o + sp, act.reason or "strategy exit", bar.t)
            else:
                if op and act.reverse and op.side != act.side:
                    close(bar.o if op.side == "buy" else bar.o + sp, "reversed", bar.t)
                if op:
                    skipped["entry ignored: already in a position"] += 1
                elif halted or day_blocked:
                    skipped["entry blocked: loss limit hit"] += 1
                elif cfg.max_spread_points and sp / pt > cfg.max_spread_points:
                    skipped["entry skipped: spread too wide"] += 1
                else:
                    fill = (bar.o + sp + slip) if act.side == "buy" else (bar.o - slip)
                    if act.sl_dist < max(2 * sp, 2 * ts):
                        skipped["entry skipped: stop too tight"] += 1
                    else:
                        risk_money = bal * cfg.risk_pct / 100
                        lots = lots_for_risk(inst, risk_money, act.sl_dist)
                        if lots <= 0:
                            skipped["entry skipped: risk too small for the minimum lot"] += 1
                        else:
                            sgn = 1 if act.side == "buy" else -1
                            op = _Open(act.side, fill, fill - sgn * act.sl_dist,
                                       fill + sgn * act.tp_dist if act.tp_dist else None, lots, bar.t, i, risk_money)
                            bal -= cfg.commission_per_lot * lots

        # ---- 2. stops and targets inside this bar
        if op:
            if op.side == "buy":
                sl_px = bar.o if bar.o <= op.sl else (op.sl - slip if bar.l <= op.sl else None)
                tp_px = None if op.tp is None else (bar.o if bar.o >= op.tp else (op.tp if bar.h >= op.tp else None))
            else:
                ao, ah, al = bar.o + sp, bar.h + sp, bar.l + sp
                sl_px = ao if ao >= op.sl else (op.sl + slip if ah >= op.sl else None)
                tp_px = None if op.tp is None else (ao if ao <= op.tp else (op.tp if al <= op.tp else None))
            if sl_px is not None and tp_px is not None:
                (close(tp_px, "target", bar.t) if cfg.both_hit == "tp" else close(sl_px, "stop", bar.t))
            elif sl_px is not None:
                close(sl_px, "stop", bar.t)
            elif tp_px is not None:
                close(tp_px, "target", bar.t)

        # ---- 3. mark to market
        floating = pnl(op.side, op.entry, bar.c if op.side == "buy" else bar.c + sp, op.volume) if op else 0.0
        eq = bal + floating
        peak = max(peak, eq)

        # ---- 4. loss limits (flatten at the close)
        if not halted and peak > 0 and (peak - eq) / peak * 100 >= cfg.max_drawdown_pct:
            if op:
                close(bar.c if op.side == "buy" else bar.c + sp, "max drawdown reached", bar.t)
            halted, eq = True, bal
        elif not day_blocked and day_start > 0 and (day_start - eq) / day_start * 100 >= cfg.max_daily_loss_pct:
            if op:
                close(bar.c if op.side == "buy" else bar.c + sp, "daily loss limit reached", bar.t)
            day_blocked, eq = True, bal
        equity.append((bar.t, eq))
        last_eq = eq
        if op:
            op.bars += 1

        # ---- 5. let the strategy see the completed bar and decide
        strategy.update(bar)
        if i >= trade_from and i < n - 1 and not halted:
            view = Position(op.side, op.entry, op.sl, op.tp, op.open_t, op.bars, op.volume) if op else None
            pend = strategy.signal(view)

    if op:
        last = bars[-1]
        sp = last.spread if last.spread > 0 else cfg.spread_points * pt
        close(last.c if op.side == "buy" else last.c + sp, "end of data", last.t)
        equity[-1] = (equity[-1][0], bal)

    res = Result(cfg, trades, equity, dict(skipped), list(strategy.warnings))
    res.metrics = compute(res)
    return res
