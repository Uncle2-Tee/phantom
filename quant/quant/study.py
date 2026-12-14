"""Signal study: the 'did this signal work?' overlay of Smart EMA Signals, as an honest research tool.
It looks FORWARD from each signal, so it is hindsight by construction: use it to compare indicators, never as a result."""
from __future__ import annotations

from . import registry
from .strategies.base import infer_timeframe


def signal_study(name: str, params: dict | None, bars, tp_pct: float = 0.5, max_wait: int = 20) -> dict:
    strat = registry.create(name, params)
    strat.bind_timeframe(infer_timeframe(bars))
    sigs = []
    for i, b in enumerate(bars):
        strat.update(b)
        if i < strat.warmup:
            continue
        s = strat.signal(None)
        if s is not None and hasattr(s, "side"):
            sigs.append((i, s.side))
    out, hits = [], {"buy": [0, 0], "sell": [0, 0]}
    for i, side in sigs:
        ref = bars[i].c
        target = ref * (1 + tp_pct / 100) if side == "buy" else ref * (1 - tp_pct / 100)
        hit_at = None
        for j in range(i + 1, min(len(bars), i + 1 + max_wait)):
            if (side == "buy" and bars[j].h >= target) or (side == "sell" and bars[j].l <= target):
                hit_at = j - i
                break
        hits[side][0] += 1
        hits[side][1] += hit_at is not None
        out.append({"t": bars[i].t, "side": side, "hit": hit_at is not None, "bars_to_hit": hit_at})
    total, won = hits["buy"][0] + hits["sell"][0], hits["buy"][1] + hits["sell"][1]
    return {"signals": len(out), "hit_rate_pct": round(won / total * 100, 1) if total else None,
            "buy": {"n": hits["buy"][0], "hit": hits["buy"][1]}, "sell": {"n": hits["sell"][0], "hit": hits["sell"][1]},
            "tp_pct": tp_pct, "max_wait_bars": max_wait, "rows": out,
            "note": "Hindsight statistic: a signal 'hits' if price later reached the target within the wait. It ignores "
                    "stops, spread and what happened in between, so a high hit rate does NOT mean a profitable strategy."}
