"""Parameter research done the careful way.

- sweep(): picks parameters using ONLY the in-sample part of the data, then reports how those picks do on the
  untouched out-of-sample part. The out-of-sample result is never used to choose anything.
- walk_forward(): re-optimises on a rolling window and trades only the next unseen slice, chaining the results.
- monte_carlo(): reshuffles the trades you actually got to show how bad a normal run of bad luck could be.

None of this makes a strategy good. It exists to catch the ones that only look good because you tuned them to the past.
"""
from __future__ import annotations

import itertools
import math
import random
from dataclasses import replace

from . import registry
from .backtest import BtConfig, Result, run_backtest
from .metrics import compute

METRICS = ("calmar", "sharpe", "profit_factor", "net_profit", "expectancy_r", "return_pct")
MAX_COMBOS = 500


def expand_grid(grid: dict[str, list]) -> list[dict]:
    keys = list(grid)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*(grid[k] for k in keys))]
    if len(combos) > MAX_COMBOS:
        raise ValueError(f"{len(combos)} combinations is too many (limit {MAX_COMBOS}). More combinations means more "
                         "chances to find a fluke. Narrow the grid.")
    return combos


def _score(m: dict, metric: str, min_trades: int) -> float | None:
    if m.get("trades", 0) < min_trades:
        return None
    v = m.get(metric)
    return None if v is None else float(v)


def _run(name, params, bars, cfg, trade_from=0) -> dict | None:
    try:
        strat = registry.create(name, params)
    except ValueError:
        return None
    return run_backtest(strat, bars, cfg, trade_from).metrics


def sweep(name: str, base: dict, grid: dict[str, list], bars, cfg: BtConfig, is_frac: float = 0.7,
          metric: str = "calmar", min_trades: int = 30, top: int = 5) -> dict:
    if metric not in METRICS:
        raise ValueError(f"metric must be one of {', '.join(METRICS)}")
    combos = expand_grid(grid)
    split = int(len(bars) * is_frac)
    warm = min(split, max(registry.create(name, {**base, **c}).warmup for c in combos[:50]) + 10)
    is_bars, oos_bars = bars[:split], bars[split - warm:]

    scored = []
    for c in combos:
        m = _run(name, {**base, **c}, is_bars, cfg)
        s = _score(m, metric, min_trades) if m else None
        if s is not None:
            scored.append((s, c, m))
    scored.sort(key=lambda x: x[0], reverse=True)

    rows = []
    for s, c, m_is in scored[:top]:
        m_oos = _run(name, {**base, **c}, oos_bars, cfg, trade_from=warm)
        o = m_oos.get(metric) if m_oos else None
        rows.append({"params": c, "in_sample": m_is, "out_of_sample": m_oos,
                     "is_score": s, "oos_score": o,
                     "held_up": (o is not None and s > 0 and o >= 0.5 * s)})
    warnings = [f"{len(combos)} combinations were tried. The best in-sample result of that many tries is partly luck; "
                "only the out-of-sample column is evidence."]
    if not rows:
        warnings.append(f"No combination produced at least {min_trades} trades in-sample, so nothing was ranked.")
    elif not any(r["held_up"] for r in rows):
        warnings.append("None of the top picks held up out-of-sample (OOS score below half of in-sample). "
                        "Treat the in-sample numbers as overfit.")
    return {"strategy": name, "metric": metric, "combos_tested": len(combos), "bars_in_sample": len(is_bars),
            "bars_out_of_sample": len(bars) - split, "ranked": rows, "warnings": warnings}


def walk_forward(name: str, base: dict, grid: dict[str, list], bars, cfg: BtConfig, windows: int = 4,
                 is_frac: float = 0.7, metric: str = "calmar", min_trades: int = 20) -> dict:
    combos = expand_grid(grid)
    n = len(bars)
    train_len = int(n * is_frac)
    test_len = (n - train_len) // windows
    if test_len < 200:
        raise ValueError("not enough data for that many windows")
    warm = max(registry.create(name, {**base, **c}).warmup for c in combos[:50]) + 10
    bal, all_trades, all_eq, per = cfg.balance, [], [], []

    for k in range(windows):
        a = k * test_len
        train = bars[a: a + train_len]
        test_start = a + train_len
        test = bars[test_start - warm: test_start + test_len]
        best, best_s = None, None
        for c in combos:
            m = _run(name, {**base, **c}, train, cfg)
            s = _score(m, metric, min_trades) if m else None
            if s is not None and (best_s is None or s > best_s):
                best, best_s = c, s
        if best is None:
            per.append({"window": k + 1, "params": None, "note": "no combination had enough trades: stayed flat"})
            continue
        res = run_backtest(registry.create(name, {**base, **best}), test, replace(cfg, balance=bal), trade_from=warm)
        eq = [e for e in res.equity if e[0] >= bars[test_start].t]
        bal = res.equity[-1][1]
        all_trades += res.trades
        all_eq += eq
        per.append({"window": k + 1, "params": best, "train_score": best_s, "test": res.metrics})

    agg = Result(cfg, all_trades, all_eq, {}, [])
    agg.metrics = compute(agg) if all_eq else {"trades": 0}
    return {"strategy": name, "metric": metric, "windows": per, "combined_out_of_sample": agg.metrics,
            "warnings": ["Every trade in the combined result was taken on data the parameters had not seen."]}


def monte_carlo(trades, risk_pct: float, runs: int = 1000, seed: int = 7) -> dict:
    """Reshuffle the R-multiples (with replacement) under fixed-fractional risk to see the spread of outcomes."""
    rs = [t.r for t in trades]
    if len(rs) < 20:
        return {"runs": 0, "warning": f"only {len(rs)} trades: too few for Monte Carlo to say anything"}
    rnd = random.Random(seed)
    rets, dds = [], []
    for _ in range(runs):
        eq, peak, mdd = 1.0, 1.0, 0.0
        for r in rnd.choices(rs, k=len(rs)):
            eq *= max(0.0, 1 + risk_pct / 100 * r)
            peak = max(peak, eq)
            mdd = max(mdd, (peak - eq) / peak)
        rets.append((eq - 1) * 100)
        dds.append(mdd * 100)
    rets.sort(), dds.sort()
    q = lambda xs, p: round(xs[min(len(xs) - 1, int(p * len(xs)))], 2)
    return {"runs": runs, "trades_per_run": len(rs),
            "return_pct": {"p5": q(rets, .05), "p50": q(rets, .5), "p95": q(rets, .95)},
            "max_drawdown_pct": {"p50": q(dds, .5), "p95": q(dds, .95), "p99": q(dds, .99)},
            "probability_of_loss_pct": round(sum(1 for r in rets if r < 0) / runs * 100, 1),
            "probability_dd_over_20_pct": round(sum(1 for d in dds if d > 20) / runs * 100, 1)}
