"""Export history from a running MT5 terminal (Windows only) into the CSV formats this package reads.

MT5 timestamps are the BROKER SERVER's clock. Pass --server-utc-offset-hours (e.g. 3 for UTC+3) so exported times are
true UTC; if you get it wrong, session-dependent behaviour and daily loss resets shift by that many hours."""
from __future__ import annotations

import csv
import datetime as dt

from .registry import TIMEFRAMES


def _mt5():
    import MetaTrader5 as mt5  # Windows only
    if not mt5.initialize():
        raise SystemExit(f"cannot connect to the MT5 terminal: {mt5.last_error()}")
    return mt5


def export_rates(symbol: str, tf: str, start: str, end: str, out: str, server_utc_offset_h: float = 0.0) -> int:
    mt5 = _mt5()
    mt5.symbol_select(symbol, True)
    a, b = (dt.datetime.fromisoformat(x) for x in (start, end))
    rates = mt5.copy_rates_range(symbol, getattr(mt5, f"TIMEFRAME_{tf}"), a, b)
    if rates is None or len(rates) == 0:
        raise SystemExit(f"no data returned for {symbol} {tf}: open the chart in MT5 and scroll back to load history")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "tick_volume", "spread"])
        for r in rates:
            w.writerow([int(r["time"]) - int(server_utc_offset_h * 3600), r["open"], r["high"], r["low"], r["close"], r["tick_volume"], r["spread"]])
    mt5.shutdown()
    return len(rates)


def export_ticks(symbol: str, start: str, end: str, out: str, server_utc_offset_h: float = 0.0) -> int:
    mt5 = _mt5()
    mt5.symbol_select(symbol, True)
    a, b = (dt.datetime.fromisoformat(x) for x in (start, end))
    ticks = mt5.copy_ticks_range(symbol, a, b, mt5.COPY_TICKS_ALL)
    if ticks is None or len(ticks) == 0:
        raise SystemExit(f"no ticks returned for {symbol}")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_msc", "bid", "ask", "last", "volume", "flags"])
        for k in ticks:
            w.writerow([int(k["time_msc"]) - int(server_utc_offset_h * 3600_000), k["bid"], k["ask"], k["last"], k["volume"], k["flags"]])
    mt5.shutdown()
    return len(ticks)
