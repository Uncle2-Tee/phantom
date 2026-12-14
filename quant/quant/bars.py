"""Ticks -> bars with order-flow fields.

Honest limits: on forex/CFD feeds there is no exchange tape. Quotes carry bid/ask, sometimes a 'last' with BUY/SELL
flags. We classify each tick as buyer- or seller-initiated by (1) the BUY/SELL flag when present, otherwise (2) the
tick rule (price up = buy, price down = sell, unchanged = same side as before). That gives a usable estimate of
pressure, not true footprint data."""
from __future__ import annotations

from typing import Iterable

from .models import Bar, Tick

FLAG_BUY, FLAG_SELL = 32, 64


def from_ticks(ticks: Iterable[Tick], tf_seconds: int, tick_size: float) -> list[Bar]:
    bars: list[Bar] = []
    cur: Bar | None = None
    book: dict[int, float] = {}
    prev_px: float | None = None
    side = 0  # +1 buyer, -1 seller, 0 unknown

    def close():
        if cur is not None and book:
            cur.poc = max(book, key=book.get) * tick_size

    for tk in ticks:
        start = (tk.t_ms // 1000) // tf_seconds * tf_seconds
        px = tk.bid if tk.bid > 0 else tk.last
        mid = (tk.bid + tk.ask) / 2 if tk.bid > 0 and tk.ask > 0 else px
        if tk.flags & FLAG_BUY and not tk.flags & FLAG_SELL:
            side = 1
        elif tk.flags & FLAG_SELL and not tk.flags & FLAG_BUY:
            side = -1
        elif prev_px is not None:
            side = 1 if mid > prev_px else -1 if mid < prev_px else side
        prev_px = mid
        vol = tk.volume if tk.volume > 0 else 1.0

        if cur is None or start != cur.t:
            close()
            cur = Bar(t=start, o=px, h=px, l=px, c=px, v=0.0, spread=0.0, buy_vol=0.0, sell_vol=0.0)
            bars.append(cur)
            book = {}
        cur.h, cur.l, cur.c = max(cur.h, px), min(cur.l, px), px
        cur.v += vol
        if tk.ask > 0 and tk.bid > 0:
            cur.spread = tk.ask - tk.bid
        if side > 0:
            cur.buy_vol += vol
        elif side < 0:
            cur.sell_vol += vol
        else:  # unknown direction (very first tick): split evenly
            cur.buy_vol += vol / 2
            cur.sell_vol += vol / 2
        key = round(px / tick_size)
        book[key] = book.get(key, 0.0) + vol
    close()
    return bars


def merge_orderflow(bars: list[Bar], flow_bars: list[Bar]) -> list[Bar]:
    """Attach tick-derived order flow to candles from another source (matched by open time)."""
    by_t = {b.t: b for b in flow_bars}
    for b in bars:
        f = by_t.get(b.t)
        if f:
            b.buy_vol, b.sell_vol, b.poc = f.buy_vol, f.sell_vol, f.poc
    return bars
