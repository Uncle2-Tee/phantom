from __future__ import annotations

import math
from collections import defaultdict


def _r(x, nd=2):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(x, nd)


def compute(res) -> dict:
    cfg, trades, eq = res.cfg, res.trades, res.equity
    start = cfg.balance
    if not eq:
        return {"trades": 0}
    end = eq[-1][1]
    t0, t1 = eq[0][0], eq[-1][0]
    years = max((t1 - t0) / (365.25 * 86400), 1e-9)

    # ---- drawdown on the equity curve
    peak, mdd, mdd_abs, dd_start, longest = eq[0][1], 0.0, 0.0, eq[0][0], 0
    for t, v in eq:
        if v >= peak:
            peak, dd_start = v, t
        else:
            dd = (peak - v) / peak * 100 if peak > 0 else 0.0
            mdd, mdd_abs = max(mdd, dd), max(mdd_abs, peak - v)
            longest = max(longest, t - dd_start)

    # ---- daily returns -> Sharpe / Sortino
    last_by_day: dict[int, float] = {}
    for t, v in eq:
        last_by_day[t // 86400] = v
    vals = [v for _, v in sorted(last_by_day.items())]
    rets = [(b - a) / a for a, b in zip(vals, vals[1:]) if a > 0]
    sharpe = sortino = None
    if len(rets) > 20:
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1))
        dn = math.sqrt(sum(min(0.0, x) ** 2 for x in rets) / len(rets))
        sharpe = m / sd * math.sqrt(252) if sd > 0 else None
        sortino = m / dn * math.sqrt(252) if dn > 0 else None

    # ---- trades
    n = len(trades)
    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [t.pnl for t in trades if t.pnl < 0]
    gp, gl = sum(wins), -sum(losses)
    streak = worst = 0
    for t in trades:
        streak = streak + 1 if t.pnl < 0 else 0
        worst = max(worst, streak)
    ret = (end - start) / start * 100
    cagr = ((end / start) ** (1 / years) - 1) * 100 if end > 0 and years >= 0.25 else None
    months = max(years * 12, 1e-9)

    return {
        "trades": n,
        "net_profit": _r(end - start), "return_pct": _r(ret), "cagr_pct": _r(cagr),
        "max_drawdown_pct": _r(mdd), "max_drawdown_abs": _r(mdd_abs),
        "longest_drawdown_days": _r(longest / 86400, 1),
        "calmar": _r(cagr / mdd) if cagr is not None and mdd > 0 else None,
        "sharpe": _r(sharpe), "sortino": _r(sortino),
        "win_rate_pct": _r(len(wins) / n * 100, 1) if n else None,
        "profit_factor": _r(gp / gl) if gl > 0 else None,
        "avg_win": _r(gp / len(wins)) if wins else None, "avg_loss": _r(-gl / len(losses)) if losses else None,
        "expectancy": _r((gp - gl) / n) if n else None,
        "expectancy_r": _r(sum(t.r for t in trades) / n, 3) if n else None,
        "best_trade": _r(max((t.pnl for t in trades), default=None)), "worst_trade": _r(min((t.pnl for t in trades), default=None)),
        "max_consecutive_losses": worst,
        "avg_bars_held": _r(sum(t.bars for t in trades) / n, 1) if n else None,
        "trades_per_month": _r(n / months, 1),
        "exposure_pct": _r(sum(t.bars for t in trades) / len(eq) * 100, 1),
        "years": _r(years, 2), "start": t0, "end": t1,
        "skipped": res.skipped,
    }


def monthly_returns(res) -> dict[str, float]:
    """Month -> % change of equity (last equity of the month vs last of the previous)."""
    import datetime as dt
    last: dict[str, float] = {}
    for t, v in res.equity:
        d = dt.datetime.fromtimestamp(t, dt.timezone.utc)
        last[f"{d.year}-{d.month:02d}"] = v
    keys, out, prev = sorted(last), {}, res.cfg.balance
    for k in keys:
        out[k] = round((last[k] - prev) / prev * 100, 2) if prev > 0 else 0.0
        prev = last[k]
    return out
