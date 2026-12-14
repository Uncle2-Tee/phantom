"""Loading price data, and a synthetic generator for demos and tests (synthetic data validates the MACHINERY: it says
nothing about whether a strategy makes money)."""
from __future__ import annotations

import csv
import datetime as dt
import random

from .models import Bar, Instrument, Tick

_FORMATS = ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S.%f", "%d.%m.%Y %H:%M:%S", "%Y.%m.%d")


def parse_time(s: str, tz_offset_h: float = 0.0) -> int:
    """Epoch seconds (UTC). `tz_offset_h` = hours the data's clock is AHEAD of UTC (MT5 exports use broker time)."""
    s = s.strip()
    if s.replace(".", "", 1).isdigit() and len(s) >= 9:
        v = float(s)
        return int(v / 1000 if v > 1e11 else v) - int(tz_offset_h * 3600)
    for f in _FORMATS:
        try:
            d = dt.datetime.strptime(s, f).replace(tzinfo=dt.timezone.utc)
            return int(d.timestamp()) - int(tz_offset_h * 3600)
        except ValueError:
            continue
    raise ValueError(f"unrecognised time '{s}'")


def _rows(path: str):
    with open(path, newline="", encoding="utf-8-sig") as f:
        head = f.readline()
        f.seek(0)
        delim = "\t" if "\t" in head else ";" if ";" in head and "," not in head else ","
        rd = csv.reader(f, delimiter=delim)
        cols = [c.strip().strip("<>").lower() for c in next(rd)]
        for r in rd:
            if r:
                yield dict(zip(cols, r))


def _num(r: dict, *names: str, default=None):
    for n in names:
        v = r.get(n)
        if v not in (None, ""):
            return float(v)
    return default


def load_bars_csv(path: str, inst: Instrument, tz_offset_h: float = 0.0) -> list[Bar]:
    """Accepts MT5 'Export Bars' (tab separated, <DATE> <TIME> <OPEN> ... <TICKVOL> <VOL> <SPREAD>) or a simple CSV with
    time,open,high,low,close[,tick_volume][,spread][,buy_vol,sell_vol]. Spread is in MT5 points."""
    bars: list[Bar] = []
    for r in _rows(path):
        ts = r["time"] if "time" in r and "date" not in r else (r["date"] + " " + r["time"] if "date" in r and "time" in r else r.get("datetime") or r.get("timestamp"))
        bars.append(Bar(
            t=parse_time(ts, tz_offset_h), o=float(r["open"]), h=float(r["high"]), l=float(r["low"]), c=float(r["close"]),
            v=_num(r, "tickvol", "tick_volume", "volume", "vol", default=0.0),
            spread=(_num(r, "spread", default=0.0) or 0.0) * inst.point,
            buy_vol=_num(r, "buy_vol"), sell_vol=_num(r, "sell_vol")))
    bars.sort(key=lambda b: b.t)
    bad = [i for i in range(1, len(bars)) if bars[i].t == bars[i - 1].t]
    if bad:
        raise ValueError(f"{len(bad)} duplicate timestamps (first at row {bad[0]}): is the file one symbol and one timeframe?")
    return bars


def load_ticks_csv(path: str, tz_offset_h: float = 0.0) -> list[Tick]:
    out = []
    for r in _rows(path):
        t = r.get("time_msc") or r.get("time")
        ms = int(float(t)) if t and t.replace(".", "", 1).isdigit() and float(t) > 1e11 else parse_time(t, tz_offset_h) * 1000
        out.append(Tick(ms - int(tz_offset_h * 3600_000) if (t and t.replace(".", "", 1).isdigit() and float(t) > 1e11) else ms,
                        _num(r, "bid", default=0.0), _num(r, "ask", default=0.0), _num(r, "last", default=0.0),
                        _num(r, "volume", "vol", default=0.0), int(_num(r, "flags", default=0))))
    out.sort(key=lambda k: k.t_ms)
    return out


def synth_bars(n: int = 20_000, tf_s: int = 900, seed: int = 1, start_price: float = 1.1000, tick_size: float = 1e-5,
               spread_points: float = 12.0, start_t: int = 1_700_000_000) -> list[Bar]:
    """Regime-switching random walk (trend up / flat / trend down, calm / normal / wild), weekends skipped."""
    rnd = random.Random(seed)
    price, t = start_price, start_t - start_t % tf_s
    sigma0 = start_price * 0.00028
    drift = vol = 0.0
    left = 0
    bars: list[Bar] = []
    while len(bars) < n:
        t += tf_s
        if ((t // 86400) + 3) % 7 >= 5:
            continue
        if left <= 0:
            drift = rnd.choice((-1.0, 0.0, 0.0, 1.0)) * 0.12 * sigma0
            vol = rnd.choice((0.6, 1.0, 1.0, 1.6))
            left = rnd.randint(150, 600)
        left -= 1
        o, hi, lo, p = price, price, price, price
        for _ in range(8):
            p += drift / 8 + rnd.gauss(0, sigma0 * vol / 8 ** 0.5)
            hi, lo = max(hi, p), min(lo, p)
        q = lambda x: round(round(x / tick_size) * tick_size, 8)
        bars.append(Bar(t, q(o), q(hi), q(lo), q(p), v=float(int(80 * vol * (0.5 + rnd.random()) + 20)),
                        spread=spread_points * tick_size * (0.8 + 0.5 * rnd.random())))
        price = p
    return bars
