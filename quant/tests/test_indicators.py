import pytest
from helpers import bar

from quant.bars import FLAG_SELL, from_ticks
from quant.indicators import ATR, EMA, SMA
from quant.models import Tick


def ohlc(closes, spread=0.0, wick=0.2):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append(bar(i, o, max(o, c) + wick, min(o, c) - wick, c, spread))
        prev = c
    return out


def test_ema_seeds_with_sma_and_pine_style_seeds_with_first_value():
    e = EMA(3)
    assert [e.update(x) for x in (1, 2, 3)] == [None, None, 2.0]
    assert e.update(4) == 3.0 and e.update(5) == 4.0           # k = 0.5
    p = EMA(3, "first")
    assert [p.update(x) for x in (1, 2, 3)] == [1, 1.5, 2.25]


def test_sma_and_atr_basics():
    s = SMA(3)
    assert [s.update(x) for x in (1, 2, 3, 4)] == [None, None, 2.0, 3.0]
    a = ATR(5)
    for i in range(10):
        a.update(bar(i, 10, 11, 9, 10))
    assert a.value == pytest.approx(2.0)                       # constant range of 2, no gaps


def test_ticks_to_bars_with_tick_rule_flags_and_poc():
    T = lambda s, bid, flags=0, vol=1.0: Tick(int(s * 1000), bid, bid + 0.0002, 0.0, vol, flags)
    ticks = [T(0, 1.1000), T(1, 1.1002), T(2, 1.1004), T(3, 1.1004), T(4, 1.1002), T(5, 1.1003, FLAG_SELL),
             T(61, 1.1010)]
    b1, b2 = from_ticks(ticks, 60, 0.0001)
    assert (b1.o, b1.h, b1.l, b1.c) == (1.1000, 1.1004, 1.1000, 1.1003)
    # first tick unknown (split), ups = buys (x2), 1.1004 repeat = still a buy, down = sell, FLAG_SELL overrides the uptick
    assert b1.buy_vol == pytest.approx(0.5 + 3) and b1.sell_vol == pytest.approx(0.5 + 2)
    assert b1.v == 6 and b1.spread == pytest.approx(0.0002)
    assert b1.poc == pytest.approx(1.1002) or b1.poc == pytest.approx(1.1004)   # most-visited price level
    assert b2.t == 60
