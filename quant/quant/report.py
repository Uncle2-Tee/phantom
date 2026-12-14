from __future__ import annotations

import csv
import html
import json
import os

from .metrics import monthly_returns

CAVEATS = [
    "A backtest describes the past. It does not predict the future, and every strategy looks better in hindsight.",
    "Results depend heavily on costs. If you didn't enter your broker's real spread, commission and slippage, "
    "treat the numbers as optimistic.",
    "A good result from few trades is mostly luck. Look at the trade count, the out-of-sample test and the Monte Carlo range.",
    "Run a strategy on a demo account for weeks before risking real money, and never risk more than you can afford to lose.",
]


def _downsample(pts, k=600):
    if len(pts) <= k:
        return pts
    step = len(pts) / k
    return [pts[int(i * step)] for i in range(k)] + [pts[-1]]


def _svg(pts, w=900, h=220, color="#1f45d6", fill=True, invert=False):
    if len(pts) < 2:
        return ""
    ys = [p[1] for p in pts]
    lo, hi = min(ys), max(ys)
    span = (hi - lo) or 1
    x0, x1 = pts[0][0], pts[-1][0]
    X = lambda t: 8 + (t - x0) / ((x1 - x0) or 1) * (w - 16)
    Y = lambda v: 10 + (1 - (v - lo) / span) * (h - 20) if not invert else 10 + (v - lo) / span * (h - 20)
    d = " ".join(f"{'M' if i == 0 else 'L'}{X(t):.1f} {Y(v):.1f}" for i, (t, v) in enumerate(pts))
    area = f'<path d="{d} L{X(x1):.1f} {h - 10} L{X(x0):.1f} {h - 10} Z" fill="{color}" opacity="0.10"/>' if fill else ""
    return f'<svg viewBox="0 0 {w} {h}" width="100%" role="img">{area}<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"/></svg>'


def write_report(res, outdir: str, title: str, strategy: str, params: dict, notes: list[str] | None = None,
                 mc: dict | None = None) -> str:
    os.makedirs(outdir, exist_ok=True)
    m = res.metrics
    with open(os.path.join(outdir, "trades.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["open_t", "close_t", "side", "entry", "exit", "sl", "tp", "volume", "pnl", "r", "reason", "bars"])
        for t in res.trades:
            w.writerow([t.open_t, t.close_t, t.side, t.entry, t.exit, t.sl, t.tp, t.volume, round(t.pnl, 2), round(t.r, 3), t.reason, t.bars])
    with open(os.path.join(outdir, "equity.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "equity"])
        w.writerows((t, round(v, 2)) for t, v in res.equity)
    payload = {"strategy": strategy, "params": params, "config": {k: (v if k != "instrument" else v.symbol) for k, v in vars(res.cfg).items()},
               "metrics": m, "monthly_returns_pct": monthly_returns(res), "monte_carlo": mc,
               "warnings": res.warnings + (notes or []), "caveats": CAVEATS}
    with open(os.path.join(outdir, "report.json"), "w") as f:
        json.dump(payload, f, indent=2)

    eq = _downsample(res.equity)
    peak, dd = eq[0][1] if eq else 0, []
    for t, v in eq:
        peak = max(peak, v)
        dd.append((t, (peak - v) / peak * 100 if peak else 0))
    e = html.escape
    cells = "".join(f"<div><dt>{e(k)}</dt><dd>{'–' if v is None else e(str(v))}</dd></div>" for k, v in m.items()
                    if k not in ("skipped", "start", "end"))
    months = "".join(f"<tr><td>{e(k)}</td><td class='{'g' if v >= 0 else 'r'}'>{v:+.2f}%</td></tr>" for k, v in monthly_returns(res).items())
    warn = "".join(f"<li>{e(x)}</li>" for x in res.warnings + (notes or []))
    skipped = "".join(f"<li>{e(k)}: {v}</li>" for k, v in (m.get("skipped") or {}).items())
    mc_html = ""
    if mc and mc.get("runs"):
        mc_html = (f"<h2>Monte Carlo ({mc['runs']} reshuffles of {mc['trades_per_run']} trades)</h2><p>Return: 5th pct "
                   f"{mc['return_pct']['p5']}%, median {mc['return_pct']['p50']}%, 95th {mc['return_pct']['p95']}%. Max drawdown: median "
                   f"{mc['max_drawdown_pct']['p50']}%, 95th {mc['max_drawdown_pct']['p95']}%. Chance of ending in loss "
                   f"{mc['probability_of_loss_pct']}%.</p>")
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#15202a;background:#f7f9fa}}
dl{{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px}}dt{{color:#54646f;font-size:12px}}dd{{margin:0;font-weight:650}}
table{{border-collapse:collapse}}td{{padding:2px 14px 2px 0}}.g{{color:#0b7a53}}.r{{color:#bf3a2c}}
.box{{border-left:4px solid #8f6310;background:#fff;padding:8px 14px;margin:16px 0}}code{{background:#e8edf0;padding:1px 5px;border-radius:4px}}
@media (prefers-color-scheme:dark){{body{{background:#0e151b;color:#e6edf1}}.box{{background:#16202a}}code{{background:#16202a}}}}
</style><h1>{e(title)}</h1><p><code>{e(strategy)}</code> <code>{e(json.dumps(params))}</code></p>
<div class="box"><strong>Read this first.</strong><ul>{''.join(f'<li>{e(c)}</li>' for c in CAVEATS)}</ul></div>
{('<div class="box"><ul>' + warn + '</ul></div>') if warn else ''}
<h2>Equity</h2>{_svg(eq)}<h2>Drawdown (%)</h2>{_svg(dd, color='#bf3a2c', invert=True)}
<h2>Statistics</h2><dl>{cells}</dl>{('<h3>Trades not taken</h3><ul>' + skipped + '</ul>') if skipped else ''}
{mc_html}<h2>Monthly returns</h2><table>{months}</table>
<p>Per-trade detail is in <code>trades.csv</code> and <code>equity.csv</code>.</p>"""
    path = os.path.join(outdir, "report.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path
