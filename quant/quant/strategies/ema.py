"""The four EMA strategies of this platform. Every one is a 1:1 translation of a TradingView script's SIGNAL rule, plus
the one thing those scripts don't have and this platform requires: every trade carries an ATR stop.

  ema_cross     "Backtest single EMA cross"  EMA 10 crosses EMA 20
  ema_ma_cross  "EMA & MA Crossover"         SMA 10 against its own EMA 10 (HPotter)
  smart_ema     "Smart EMA Signals"          price crosses a higher-timeframe EMA (CrazedJEW)
  ema_ribbon    "EMA 20/50/100/200"          the four EMAs stacked in order (the script only draws them: the entry rule is ours)
"""
from __future__ import annotations

from ..indicators import ATR, EMA, SMA
from ..models import Bar, Entry, Exit, Position
from .base import Param, Strategy, atr_levels


def _risk_params(sl_atr: float, rr: float, reverse: bool):
    return (
        Param("atr_period", "ATR period for stops", "int", 14, 2, 100),
        Param("sl_atr", "Stop distance (ATR)", "float", sl_atr, 0.2, 10.0, 0.1,
              help="The TradingView original has no stop. Every trade here must have one, so this is added."),
        Param("rr", "Reward : risk (0 = no target, ride until the signal flips)", "float", rr, 0.0, 10.0, 0.1),
        Param("reverse", "Reverse on an opposite signal", "bool", reverse,
              help="On: close and flip (the original is always long or short). Off: close and wait for the next signal."),
    )


class SignalStrategy(Strategy):
    """Turns a +1 / -1 / 0 signal from `_advance` into trades with an ATR stop (and a stop-and-reverse option)."""

    def _init(self):
        self.atr = ATR(self.p.atr_period)
        self.bar: Bar | None = None
        self.sig = 0
        self._build()

    def _build(self) -> None: ...
    def _advance(self, bar: Bar) -> int: ...

    def update(self, bar: Bar) -> None:
        self.bar = bar
        self.atr.update(bar)
        self.sig = self._advance(bar)

    def signal(self, pos: Position | None):
        a, b = self.atr.value, self.bar
        if self.sig == 0 or a is None or b is None:
            return None
        side = "buy" if self.sig > 0 else "sell"
        if pos is not None:
            if pos.side == side:
                return None
            if not self.p.reverse:
                return Exit("opposite signal")
        sl, tp = atr_levels(a, self.p.sl_atr, self.p.rr)
        return Entry(side, sl, tp, tag=self.name, reverse=pos is not None)


# ------------------------------------------------------------------------------------------------ 4. single EMA cross
class EmaCross(SignalStrategy):
    name, title = "ema_cross", "Buy & Sell Backtest (EMA 10/20 cross)"
    description = ("Buy when the fast EMA crosses above the slow EMA, sell when it crosses below. Always in the market "
                   "(stop-and-reverse), like the original. The simplest trend-follower here: it wins in long trends "
                   "and bleeds small losses in ranges.")
    provenance = ("TradingView strategy 'Backtest single EMA cross' (EMA 10 / EMA 20, crossover = long, crossunder = short). "
                  "Same signal rule. Added: an ATR stop. Its backtest-window inputs are not needed: choose the date range "
                  "of your data file instead.")
    fidelity = "port"
    params = (Param("fast", "Fast EMA", "int", 10, 2, 200), Param("slow", "Slow EMA", "int", 20, 3, 400)) + _risk_params(2.0, 0.0, True)

    def _build(self):
        if self.p.fast == self.p.slow:
            raise ValueError("fast and slow must differ")
        self.f, self.s = EMA(self.p.fast), EMA(self.p.slow)

    @property
    def warmup(self):
        return max(self.p.fast, self.p.slow) * 3 + 20

    def _advance(self, bar):
        pf, ps = self.f.value, self.s.value
        f, s = self.f.update(bar.c), self.s.update(bar.c)
        if None in (f, s, pf, ps):
            return 0
        if f > s and pf <= ps:          # Pine crossover(a, b): a > b and a[1] <= b[1]
            return 1
        if f < s and pf >= ps:          # crossunder
            return -1
        return 0


# ------------------------------------------------------------------------------------------------ 5/7. EMA & MA crossover
class EmaMaCross(SignalStrategy):
    name, title = "ema_ma_cross", "EMA & MA Crossover"
    description = ("A simple moving average and an EMA of that same average. Buy when the average moves above its own "
                   "EMA (the average is rising faster than its smoothing), sell when it drops below. Slower and smoother "
                   "than a plain price/EMA cross.")
    provenance = ("HPotter's 'EMA & MA Crossover' (v1.0, 2014): xMA = SMA(close, 10), xEMA = EMA(xMA, 10); position +1 while "
                  "xEMA < xMA, -1 while xEMA > xMA. Same rule; a trade opens on each change of that position. Added: an ATR stop. "
                  "Items 5 and 7 of your list are the identical script, so it appears once.")
    fidelity = "port"
    params = (Param("ma_len", "SMA length", "int", 10, 1, 400), Param("ema_len", "EMA length (of the SMA)", "int", 10, 1, 400)) + _risk_params(2.0, 0.0, True)

    def _build(self):
        self.sma, self.ema = SMA(self.p.ma_len), EMA(self.p.ema_len)
        self.pos = 0

    @property
    def warmup(self):
        return self.p.ma_len + self.p.ema_len * 3 + 20

    def _advance(self, bar):
        x = self.sma.update(bar.c)
        e = self.ema.update(x) if x is not None else None
        if x is None or e is None:
            return 0
        new = 1 if e < x else -1 if e > x else self.pos        # the script's `pos`: it keeps the last state when equal
        sig = new if (new != self.pos and self.pos != 0) else 0  # the very first state is a reading, not a signal
        self.pos = new
        return sig


# ------------------------------------------------------------------------------------------------ 6. Smart EMA signals
HTF_SECONDS = {"D1": 86400, "H4": 14400, "H1": 3600}


class SmartEMA(SignalStrategy):
    name, title = "smart_ema", "Smart EMA Signals"
    description = ("Trades price crossing a higher-timeframe EMA (the daily 10 EMA by default): buy when the close crosses "
                   "above it, sell when it crosses below. Works on any chart timeframe below the EMA's.")
    provenance = ("CrazedJEW's 'Smart EMA Signals': signal = close crossing the EMA computed on another timeframe (default D, "
                  "length 10), using the still-forming higher-timeframe bar like the script does. The script's 'winning signal' "
                  "overlay looks into the future, so it is not a tradable rule: use `python -m quant study` for that. "
                  "Higher-timeframe bars are cut at UTC midnight / hour boundaries: broker 'day' start can differ.")
    fidelity = "port"
    params = (Param("length", "EMA length", "int", 10, 2, 400),
              Param("htf", "EMA timeframe", "choice", "D1", choices=("D1", "H4", "H1", "chart"),
                    help="chart = EMA of the chart's own bars (then it is a plain price/EMA cross).")) + _risk_params(2.0, 0.0, True)

    def _build(self):
        self.htf_s = HTF_SECONDS.get(self.p.htf)
        self.h = EMA(self.p.length)            # EMA over COMPLETED higher-timeframe closes
        self.k = 2.0 / (self.p.length + 1)
        self.bucket: int | None = None
        self.last_c: float | None = None
        self.prev_c = self.prev_e = None

    @property
    def warmup(self):
        per = (self.htf_s // (self.chart_s or 900)) if self.htf_s else 1
        return self.p.length * max(1, per) + 20

    def _live_ema(self, bar: Bar) -> float | None:
        if self.htf_s is None:
            return self.h.update(bar.c)
        bucket = bar.t // self.htf_s
        if self.bucket is not None and bucket != self.bucket:
            self.h.update(self.last_c)         # the previous higher-timeframe bar just completed
        self.bucket, self.last_c = bucket, bar.c
        base = self.h.value
        return None if base is None else base + self.k * (bar.c - base)   # EMA including the forming bar's close

    def _advance(self, bar):
        e = self._live_ema(bar)
        pc, pe = self.prev_c, self.prev_e
        self.prev_c, self.prev_e = bar.c, e
        if e is None or pe is None or pc is None:
            return 0
        if bar.c > e and pc <= pe:
            return 1
        if bar.c < e and pc >= pe:
            return -1
        return 0


# ------------------------------------------------------------------------------------------------ 8. EMA 20/50/100/200
class EmaRibbon(Strategy):
    name, title = "ema_ribbon", "EMA 20/50/100/200 stack"
    description = ("Trades only when all four EMAs are stacked in order: buy when price > EMA20 > EMA50 > EMA100 > EMA200 "
                   "first lines up, sell on the mirror. Exits when the four EMAs stop being in order. Very selective, "
                   "so expect few trades.")
    provenance = ("The TradingView script 'EMA 20/50/100/200' only DRAWS the four averages: it has no buy/sell rule. "
                  "The rule here (a full bullish/bearish stack) is our INTERPRETATION of how that ribbon is read. "
                  "Entries fire once when the stack forms, never again while it holds.")
    fidelity = "interpreted"
    params = (Param("p1", "EMA 1", "int", 20, 2, 400), Param("p2", "EMA 2", "int", 50, 3, 400),
              Param("p3", "EMA 3", "int", 100, 4, 400), Param("p4", "EMA 4", "int", 200, 5, 800),
              Param("require_price", "Entry needs price beyond EMA 1", "bool", True),
              Param("min_gap_atr", "Minimum gap between neighbouring EMAs (ATR)", "float", 0.05, 0.0, 2.0, 0.01,
                    help="Stops a flat, noisy market from counting as a 'stack' because the averages differ by a hair."),
              Param("exit_on_break", "Exit when the stack falls out of order", "bool", True),
              Param("atr_period", "ATR period for stops", "int", 14, 2, 100),
              Param("sl_atr", "Stop distance (ATR)", "float", 2.0, 0.2, 10.0, 0.1),
              Param("rr", "Reward : risk (0 = no target)", "float", 0.0, 0.0, 10.0, 0.1))

    def _init(self):
        p = self.p
        if not p.p1 < p.p2 < p.p3 < p.p4:
            raise ValueError("EMA 1 < EMA 2 < EMA 3 < EMA 4 is required")
        self.emas = [EMA(n) for n in (p.p1, p.p2, p.p3, p.p4)]
        self.atr = ATR(p.atr_period)
        self.bar: Bar | None = None
        self.order = 0          # +1 bullish stack, -1 bearish stack, 0 neither (EMAs only)
        self.state = self.prev_state = 0     # same, but entries may also need price beyond EMA 1

    @property
    def warmup(self):
        return self.p.p4 * 2 + self.p.atr_period + 10

    def update(self, bar: Bar) -> None:
        self.bar = bar
        self.atr.update(bar)
        v = [e.update(bar.c) for e in self.emas]
        self.prev_state = self.state
        a = self.atr.value
        if None in v or a is None:
            self.order = self.state = 0
            return
        g = self.p.min_gap_atr * a
        up = all(v[i] - v[i + 1] > g for i in range(3))
        dn = all(v[i + 1] - v[i] > g for i in range(3))
        self.order = 1 if up else -1 if dn else 0
        ok = self.order != 0 and (not self.p.require_price or (bar.c > v[0] if self.order == 1 else bar.c < v[0]))
        self.state = self.order if ok else 0

    def signal(self, pos: Position | None):
        a, b = self.atr.value, self.bar
        if a is None or b is None:
            return None
        if pos is not None:
            broke = (pos.side == "buy" and self.order != 1) or (pos.side == "sell" and self.order != -1)
            return Exit("EMA stack out of order") if self.p.exit_on_break and broke else None
        if self.state == 0 or self.state == self.prev_state:
            return None
        sl, tp = atr_levels(a, self.p.sl_atr, self.p.rr)
        return Entry("buy" if self.state == 1 else "sell", sl, tp, tag="EMA stack")
