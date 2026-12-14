"""'Recommend for me' mode: pick a strategy from the catalog using evidence, and say so plainly when none qualifies.

How it decides (and why it can answer "none")
- Every catalog strategy (default settings) is backtested on the SAME bars, split in two: the first 70% (in-sample) and the
  untouched last 30% (out-of-sample). Costs (spread, slippage, commission) come from the BtConfig, so they are included.
- A strategy is RECOMMENDED only if it made money in BOTH halves, had enough trades in the out-of-sample half to mean something,
  and its out-of-sample profit factor clears a bar. Among those, the best out-of-sample expectancy (R per trade) wins.
- If nothing passes, `best` is None and the live runner stays out of the market. Standing aside is a legitimate answer.

What it cannot do: predict. It ranks how strategies behaved on recent history of THIS symbol and timeframe. Trying several
strategies and keeping the best is itself a source of luck; the out-of-sample half is the only part that counts as evidence.
"""
from __future__ import annotations

from . import registry
from .backtest import BtConfig, run_backtest

MIN_OOS_TRADES = 10
MIN_OOS_PF = 1.2
MIN_BARS = 1500


def market_read(bars, lookback: int = 100) -> dict:
    """Context only (never used to choose): how directional the last `lookback` bars were, as an efficiency ratio."""
    if len(bars) <= lookback:
        return {"state": "unknown", "efficiency": None}
    w = bars[-lookback - 1:]
    path = sum(abs(w[i].c - w[i - 1].c) for i in range(1, len(w)))
    er = abs(w[-1].c - w[0].c) / path if path > 0 else 0.0
    state = "trending" if er >= 0.30 else "choppy" if er < 0.15 else "mixed"
    return {"state": state, "efficiency": round(er, 3)}


def _verdict(m_is: dict, m_oos: dict, min_oos_trades: int, min_pf: float) -> tuple[bool, list[str]]:
    why: list[str] = []
    n = m_oos.get("trades", 0)
    if n < min_oos_trades:
        why.append(f"only {n} out-of-sample trades (need {min_oos_trades})")
    if (m_is.get("expectancy_r") or 0) <= 0:
        why.append("lost money in the first 70% of the data")
    if (m_oos.get("expectancy_r") or 0) <= 0:
        why.append("lost money on the unseen last 30%")
    pf = m_oos.get("profit_factor")
    if n >= min_oos_trades and pf is not None and pf < min_pf:
        why.append(f"out-of-sample profit factor {pf:.2f} is below {min_pf}")
    return not why, why


def recommend(bars, cfg: BtConfig, is_frac: float = 0.7, candidates: list[str] | None = None,
              min_oos_trades: int = MIN_OOS_TRADES, min_pf: float = MIN_OOS_PF) -> dict:
    if len(bars) < MIN_BARS:
        raise ValueError(f"need at least {MIN_BARS} bars to judge anything, got {len(bars)}")
    names = candidates or registry.names()
    split = int(len(bars) * is_frac)
    ranked = []
    for n in names:
        warm = min(split, registry.create(n).warmup + 10)
        m_is = run_backtest(registry.create(n), bars[:split], cfg).metrics
        m_oos = run_backtest(registry.create(n), bars[split - warm:], cfg, trade_from=warm).metrics
        ok, why = _verdict(m_is, m_oos, min_oos_trades, min_pf)
        cls = registry.get(n)
        ranked.append({"name": n, "title": cls.title, "recommended": ok, "reasons_against": why,
                       "in_sample": m_is, "out_of_sample": m_oos})
    ranked.sort(key=lambda r: (r["recommended"], r["out_of_sample"].get("expectancy_r") or -9.0), reverse=True)
    best = ranked[0]["name"] if ranked and ranked[0]["recommended"] else None
    warnings = [f"{len(names)} strategies were tried; the best of several is partly luck. Only the out-of-sample column is evidence.",
                "This describes the past on this symbol and timeframe. It does not predict the future."]
    if best is None:
        warnings.insert(0, "No strategy qualified on this data: the engine recommends staying out.")
    return {"best": best, "ranked": ranked, "market": market_read(bars), "bars": len(bars),
            "bars_in_sample": split, "bars_out_of_sample": len(bars) - split, "warnings": warnings}
