from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class Bar:
    """One completed candle. Prices are BID prices (like MT5 charts); `spread` is in PRICE units (ask = bid + spread)."""
    t: int                 # open time, epoch seconds
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0         # tick volume
    spread: float = 0.0
    buy_vol: float | None = None   # order-flow fields, filled when built from ticks
    sell_vol: float | None = None
    poc: float | None = None       # price with the most traded volume inside the bar

    @property
    def delta(self) -> float | None:
        return None if self.buy_vol is None or self.sell_vol is None else self.buy_vol - self.sell_vol


@dataclass(slots=True)
class Tick:
    t_ms: int
    bid: float
    ask: float
    last: float = 0.0
    volume: float = 0.0
    flags: int = 0         # MT5 TICK_FLAG_*: BUY=32, SELL=64


@dataclass(frozen=True)
class Instrument:
    """P/L for a price move d on `lots` is d / tick_size * tick_value * lots (the MT5 convention)."""
    symbol: str
    tick_size: float
    tick_value: float          # account currency per tick per 1 lot
    point: float = 0.0         # MT5 'point' (spread is quoted in points); defaults to tick_size
    digits: int = 5
    min_lot: float = 0.01
    lot_step: float = 0.01
    max_lot: float = 100.0

    def __post_init__(self):
        if self.point <= 0:
            object.__setattr__(self, "point", self.tick_size)


# Typical values for USD accounts. ALWAYS check your broker's symbol spec: live trading reads the real values from MT5.
PRESETS = {
    "EURUSD": Instrument("EURUSD", 0.00001, 1.0, digits=5),
    "GBPUSD": Instrument("GBPUSD", 0.00001, 1.0, digits=5),
    "AUDUSD": Instrument("AUDUSD", 0.00001, 1.0, digits=5),
    "USDJPY": Instrument("USDJPY", 0.001, 0.67, digits=3),   # tick value moves with the USDJPY rate
    "XAUUSD": Instrument("XAUUSD", 0.01, 1.0, digits=2),
    "BTCUSD": Instrument("BTCUSD", 0.01, 0.01, digits=2),
}


def preset(symbol: str) -> Instrument:
    s = symbol.upper()
    if s in PRESETS:
        return PRESETS[s]
    for name, inst in PRESETS.items():  # broker suffixes: EURUSDm, EURUSD.pro, EURUSD#
        if s.startswith(name):
            return Instrument(symbol, inst.tick_size, inst.tick_value, digits=inst.digits)
    raise KeyError(f"no preset for {symbol}; pass tick_size/tick_value explicitly")


# ---- what a strategy can ask for ------------------------------------------------------------
@dataclass(slots=True)
class Entry:
    """Open a position at the next opportunity. Distances are measured from the actual fill price, so the
    stop is always where the strategy meant it to be relative to entry."""
    side: str                      # "buy" | "sell"
    sl_dist: float                 # price distance, must be > 0: every trade has a stop
    tp_dist: float | None = None
    tag: str = ""
    reverse: bool = False          # if an opposite position is open: close it and open this one (stop-and-reverse)


@dataclass(slots=True)
class Exit:
    reason: str = ""


@dataclass(slots=True)
class Position:
    side: str
    entry: float
    sl: float
    tp: float | None
    open_t: int
    bars_held: int = 0
    volume: float = 0.0


# ---- live intents (the worker turns these into MT5 orders) -----------------------------------
@dataclass
class OrderIntent:
    symbol: str
    side: str
    volume: float
    sl: float | None = None
    tp: float | None = None
    comment: str = ""


@dataclass
class CloseIntent:
    symbol: str
    reason: str = ""
