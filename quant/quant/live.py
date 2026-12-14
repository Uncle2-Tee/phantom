"""Runs a registry strategy on a live MT5 terminal. Plugs into worker_agent's terminal_worker as its `strategy`.

Mirrors the backtest on purpose
- The strategy only ever sees COMPLETED bars (the forming bar is excluded), one at a time, in order.
- A signal made at a bar's close becomes a market order right after it, which is the live equivalent of the
  backtest's 'next bar open'. Stops and targets are placed on the broker's server with the order.
- One decision per bar: calling on_tick many times between bars never repeats an order.
- Position size comes from risk % of balance and the stop distance, using the REAL symbol spec read from MT5.
"""
from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timezone

from . import registry
from .backtest import BtConfig
from .bars import from_ticks
from .models import Bar, CloseIntent, Entry, Exit, Instrument, OrderIntent, Position, Tick
from .recommend import MIN_BARS, recommend
from .sizing import lots_for_risk

AUTO_BARS = 4000          # history the engine judges the strategies on in "auto" mode
MAGIC = 770077
MAX_RISK_PCT = 2.0
log = logging.getLogger("quant.live")
if not log.handlers:
    log.addHandler(logging.StreamHandler(sys.stderr))
    log.setLevel(logging.INFO)


def _g(r, k):
    """MT5 returns numpy records (r['time']); tests pass namespaces (r.time)."""
    try:
        return r[k]
    except (TypeError, IndexError, KeyError, ValueError):
        return getattr(r, k)


class LiveStrategy:
    def __init__(self, cfg: dict, magic: int = MAGIC):
        self.auto = cfg.get("mode") == "auto"      # engine-recommended: it picks the strategy from recent history
        self.name, self.symbol, self.tf = (cfg.get("name") or "auto"), cfg["symbol"], cfg["timeframe"]
        self.tf_s = registry.TIMEFRAMES[self.tf]
        self.risk_pct = min(float(cfg.get("risk_pct", 0.5)), MAX_RISK_PCT)
        self.max_spread_points = float(cfg.get("max_spread_points", 0) or 0)
        self.strategy = None if self.auto else registry.create(self.name, cfg.get("params") or {})
        if self.strategy is not None:
            self.strategy.bind_timeframe(self.tf_s)
        self.recommendation: dict | None = None    # set once, in auto mode
        self._auto_done = False
        self._retry_at = 0.0
        self.magic = magic
        self.inst: Instrument | None = None
        self.info = None
        self.last_t: int | None = None
        self.ready = False
        self.clock = None  # trade_sync.ServerClock, for aligning tick requests

    def bind_clock(self, clock) -> None:
        self.clock = clock

    # ------------------------------------------------------------------ setup
    def _bar(self, r) -> Bar:
        return Bar(t=int(_g(r, "time")), o=float(_g(r, "open")), h=float(_g(r, "high")), l=float(_g(r, "low")),
                   c=float(_g(r, "close")), v=float(_g(r, "tick_volume")), spread=float(_g(r, "spread")) * self.info.point)

    def _init(self, mt5) -> bool:
        info = mt5.symbol_info(self.symbol)
        if info is None:
            log.warning("symbol %s not found on this account", self.symbol)
            return False
        mt5.symbol_select(self.symbol, True)
        self.info = info
        self.inst = Instrument(self.symbol, info.trade_tick_size, info.trade_tick_value, point=info.point, digits=info.digits,
                               min_lot=info.volume_min, lot_step=info.volume_step, max_lot=info.volume_max)
        if self.auto:
            return self._init_auto(mt5)
        warm = max(self.strategy.warmup + 50, 300)
        rates = mt5.copy_rates_from_pos(self.symbol, getattr(mt5, f"TIMEFRAME_{self.tf}"), 1, warm)  # 1 = skip the forming bar
        if rates is None or len(rates) < self.strategy.warmup:
            log.warning("not enough history yet (%s bars)", 0 if rates is None else len(rates))
            return False
        for r in rates:
            self.strategy.update(self._bar(r))
            self.last_t = int(_g(r, "time"))
        self.ready = True
        log.info("%s ready on %s %s (risk %.2f%%)", self.name, self.symbol, self.tf, self.risk_pct)
        return True

    def _init_auto(self, mt5) -> bool:
        """Engine-recommended mode: backtest every catalog strategy on this symbol's recent history (costs included) and run
        the best one that held up out-of-sample. If none qualifies, stay out of the market: the bot only monitors."""
        if self._auto_done or time.monotonic() < self._retry_at:
            return False
        rates = mt5.copy_rates_from_pos(self.symbol, getattr(mt5, f"TIMEFRAME_{self.tf}"), 1, AUTO_BARS)
        if rates is None or len(rates) < MIN_BARS:
            log.warning("auto mode: not enough history on %s %s yet (%s bars, need %d); will retry", self.symbol, self.tf,
                        0 if rates is None else len(rates), MIN_BARS)
            self._retry_at = time.monotonic() + 60
            return False
        bars = [self._bar(r) for r in rates]
        cfg = BtConfig(self.inst, 10_000.0, self.risk_pct, max_spread_points=self.max_spread_points,
                       max_daily_loss_pct=100.0, max_drawdown_pct=100.0)   # judge the strategies, not the account limits
        rec = recommend(bars, cfg)
        self.recommendation, self._auto_done = rec, True
        for r in rec["ranked"]:
            o = r["out_of_sample"]
            log.info("auto: %-13s %-15s out-of-sample trades=%s PF=%s exp(R)=%s %s", r["name"],
                     "RECOMMENDED" if r["recommended"] else "no", o.get("trades"), o.get("profit_factor"),
                     o.get("expectancy_r"), "; ".join(r["reasons_against"]))
        if rec["best"] is None:
            log.warning("auto: no strategy held up on %s %s: staying out of the market (monitor only)", self.symbol, self.tf)
            return False
        self.name = rec["best"]
        self.strategy = registry.create(self.name)
        self.strategy.bind_timeframe(self.tf_s)
        if len(bars) < self.strategy.warmup:
            log.warning("auto: %s needs %d bars of history, have %d", self.name, self.strategy.warmup, len(bars))
            return False
        for b in bars:
            self.strategy.update(b)
            self.last_t = b.t
        self.ready = True
        log.info("auto: chose %s for %s %s (risk %.2f%%)", self.name, self.symbol, self.tf, self.risk_pct)
        return True

    # ------------------------------------------------------------------ per loop
    def on_tick(self, ctx) -> list:
        mt5 = ctx.mt5
        if not self.ready and not self._init(mt5):
            return []
        rates = mt5.copy_rates_from_pos(self.symbol, getattr(mt5, f"TIMEFRAME_{self.tf}"), 0, 6)
        if rates is None or len(rates) < 2:
            return []
        done = [r for r in list(rates)[:-1] if int(_g(r, "time")) > self.last_t]  # last element is the forming bar
        if not done:
            return []
        for r in done[:-1]:  # missed bars (e.g. after a reconnect): keep the indicators in step, don't trade on them
            self.strategy.update(self._bar(r))
        bar = self._bar(done[-1])
        self._attach_ticks(mt5, bar)
        self.strategy.update(bar)
        self.last_t = bar.t
        pos = self._position(mt5, bar)
        return self._intents(mt5, ctx, self.strategy.signal(pos), pos)

    def _position(self, mt5, bar: Bar) -> Position | None:
        mine = [p for p in (mt5.positions_get(symbol=self.symbol) or ()) if p.magic == self.magic]
        if not mine:
            return None
        p = mine[0]
        return Position("buy" if p.type == mt5.POSITION_TYPE_BUY else "sell", p.price_open, p.sl, p.tp or None,
                        int(p.time), max(0, (bar.t - int(p.time)) // self.tf_s), p.volume)

    def _attach_ticks(self, mt5, bar: Bar) -> None:
        if not self.strategy.needs_ticks:
            return
        off = getattr(self.clock, "offset", None)
        if off is None:
            return  # server clock not learned yet: leave the proxy in place (the strategy warns about it)
        a = datetime.fromtimestamp(bar.t - off - 5, timezone.utc)
        b = datetime.fromtimestamp(bar.t - off + self.tf_s + 5, timezone.utc)
        raw = mt5.copy_ticks_range(self.symbol, a, b, mt5.COPY_TICKS_ALL)
        if raw is None or len(raw) == 0:
            return
        lo, hi = bar.t * 1000, (bar.t + self.tf_s) * 1000
        ticks = [Tick(int(_g(k, "time_msc")), float(_g(k, "bid")), float(_g(k, "ask")), float(_g(k, "last")),
                      float(_g(k, "volume")), int(_g(k, "flags"))) for k in raw if lo <= int(_g(k, "time_msc")) < hi]
        fb = from_ticks(ticks, self.tf_s, self.inst.tick_size)
        if fb:
            bar.buy_vol, bar.sell_vol, bar.poc = fb[0].buy_vol, fb[0].sell_vol, fb[0].poc

    def _intents(self, mt5, ctx, sig, pos: Position | None) -> list:
        if sig is None:
            return []
        if isinstance(sig, Exit):
            return [CloseIntent(self.symbol, sig.reason)] if pos else []
        out: list = []
        if pos:
            if sig.reverse and pos.side != sig.side:
                out.append(CloseIntent(self.symbol, "reversed"))
            else:
                return []
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return out
        point, spread = self.info.point, tick.ask - tick.bid
        if self.max_spread_points and spread / point > self.max_spread_points:
            log.info("skip entry: spread %.1f pts > %.1f", spread / point, self.max_spread_points)
            return out
        min_dist = max(getattr(self.info, "trade_stops_level", 0) * point + spread, 2 * spread, 2 * self.inst.tick_size)
        if sig.sl_dist < min_dist:
            log.info("skip entry: stop %.5f is inside the broker's minimum %.5f", sig.sl_dist, min_dist)
            return out
        lots = lots_for_risk(self.inst, float(ctx.account.balance) * self.risk_pct / 100, sig.sl_dist)
        if lots <= 0:
            log.info("skip entry: risk %.2f%% is too small for the minimum lot at this stop distance", self.risk_pct)
            return out
        sgn, price = (1, tick.ask) if sig.side == "buy" else (-1, tick.bid)
        d = self.info.digits
        out.append(OrderIntent(self.symbol, sig.side, lots, round(price - sgn * sig.sl_dist, d),
                               round(price + sgn * sig.tp_dist, d) if sig.tp_dist else None, comment=sig.tag[:30]))
        return out
