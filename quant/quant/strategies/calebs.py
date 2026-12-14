"""Caleb's own strategies. Add new ones to this file (or a new one next to it) and list them in strategies/__init__.py.

  calebs_analysis   EMA 50/200 trend + RSI momentum + ATR stop   (port of the MT5 expert advisor 'XAUUSD Quantitative EA')
"""
from __future__ import annotations

from ..indicators import ATR, EMA, RSI
from ..models import Bar, Entry, Position
from .base import Param, Strategy, atr_levels


class CalebsAnalysis(Strategy):
    name, title = "calebs_analysis", "Caleb's Analysis"
    description = (
        "Trend-following with a momentum filter. Buy when the fast EMA is above the slow EMA, the last closed candle "
        "closed above the fast EMA, and RSI is at or above the buy level. Sell on the mirror image. Every trade has an "
        "ATR-based stop and a fixed reward:risk target, and only one position is open at a time. Built for gold "
        "(XAUUSD) on M15, but the rule works on any symbol."
    )
    provenance = (
        "Port of Caleb's MT5 expert advisor 'XAUUSD Quantitative EA': EMA 50 / EMA 200 trend, RSI 14 (buy at 55 or more, "
        "sell at 45 or less), stop = 1.5 x ATR 14, target = 2 x the stop. The entry is a STATE, not a cross: while the "
        "conditions hold and no position is open, it enters on the next bar, exactly like the EA does on each new bar. "
        "NOT ported: the EA's ATR trailing stop (this platform's stops are fixed once the order is placed). The EA's "
        "spread limit and risk-based lot size are handled by the platform: use the 'max spread' and 'risk per trade' settings."
    )
    fidelity = "port"
    params = (
        Param("fast_ema", "Fast EMA", "int", 50, 2, 400),
        Param("slow_ema", "Slow EMA", "int", 200, 3, 800),
        Param("rsi_period", "RSI period", "int", 14, 2, 100),
        Param("buy_rsi", "Buy when RSI is at or above", "float", 55.0, 1.0, 99.0, 0.5),
        Param("sell_rsi", "Sell when RSI is at or below", "float", 45.0, 1.0, 99.0, 0.5),
        Param("atr_period", "ATR period for stops", "int", 14, 2, 100),
        Param("sl_atr", "Stop distance (ATR)", "float", 1.5, 0.2, 10.0, 0.1),
        Param("rr", "Reward : risk", "float", 2.0, 0.1, 10.0, 0.1,
              help="Take-profit distance as a multiple of the stop distance. The EA always has a target, so this cannot be 0."),
    )

    def _init(self):
        p = self.p
        if p.slow_ema <= p.fast_ema:
            raise ValueError("the slow EMA must be longer than the fast EMA")
        self.fast, self.slow = EMA(p.fast_ema), EMA(p.slow_ema)
        self.rsi, self.atr = RSI(p.rsi_period), ATR(p.atr_period)
        self.bar: Bar | None = None

    @property
    def warmup(self) -> int:
        return max(self.p.slow_ema, self.p.rsi_period, self.p.atr_period) * 3 + 20

    def update(self, bar: Bar) -> None:
        self.bar = bar
        self.fast.update(bar.c)
        self.slow.update(bar.c)
        self.rsi.update(bar.c)
        self.atr.update(bar)

    def signal(self, pos: Position | None):
        if pos is not None:                     # one position at a time; the EA never flips or closes on a signal
            return None
        f, s, r, a, b = self.fast.value, self.slow.value, self.rsi.value, self.atr.value, self.bar
        if None in (f, s, r, a, b) or a <= 0:
            return None
        side = None
        if f > s and b.c > f and r >= self.p.buy_rsi:
            side = "buy"
        elif f < s and b.c < f and r <= self.p.sell_rsi:
            side = "sell"
        if side is None:
            return None
        sl, tp = atr_levels(a, self.p.sl_atr, self.p.rr)
        return Entry(side, sl, tp, tag=self.name)
