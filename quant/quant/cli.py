"""python -m quant <command>

  list                          strategies and their parameters
  recommend   --data bars.csv --symbol EURUSD --tf M15   which strategy (if any) held up out-of-sample on YOUR data
  demo                          run every strategy on SYNTHETIC data (checks the machinery, says nothing about profit)
  run         --strategy S --data bars.csv [--ticks ticks.csv] ...     one backtest + HTML report
  sweep       --strategy S --grid "p=a,b,c;q=x,y" ...                  out-of-sample parameter study
  walkforward --strategy S --grid ... --windows 4                      rolling re-optimisation
  study       --strategy S --data ... --tp-pct 0.5 --max-wait 20       hindsight hit-rate of the signals
  signals     --strategy S --data ... --out signals.csv                signal times, to compare with TradingView
  export-mt5  --symbol EURUSD --tf M15 --from 2024-01-01 --to 2025-01-01 --out bars.csv   (Windows, MT5 running)
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import sys

from . import registry
from .backtest import BtConfig, run_backtest
from .bars import from_ticks, merge_orderflow
from .data import load_bars_csv, load_ticks_csv, synth_bars
from .models import Instrument, preset
from .optimize import METRICS, monte_carlo, sweep, walk_forward
from .recommend import recommend
from .report import CAVEATS, write_report
from .study import signal_study


def _val(s: str):
    try:
        return ast.literal_eval(s.capitalize() if s.lower() in ("true", "false") else s)
    except (ValueError, SyntaxError):
        return s


def parse_params(s: str | None) -> dict:
    return {k.strip(): _val(v.strip()) for k, v in (kv.split("=", 1) for kv in s.split(",") if kv)} if s else {}


def parse_grid(s: str) -> dict[str, list]:
    return {k.strip(): [_val(x.strip()) for x in v.split(",")] for k, v in (part.split("=", 1) for part in s.split(";") if part)}


def _inst(a) -> Instrument:
    inst = preset(a.symbol)
    if a.tick_size or a.tick_value:
        inst = Instrument(a.symbol, a.tick_size or inst.tick_size, a.tick_value or inst.tick_value, digits=inst.digits)
    return inst


def _load(a, inst):
    bars = load_bars_csv(a.data, inst, a.tz_offset)
    if getattr(a, "ticks", None):
        flow = from_ticks(load_ticks_csv(a.ticks, a.tz_offset), registry.TIMEFRAMES[a.tf], inst.tick_size)
        merge_orderflow(bars, flow)
        got = sum(1 for b in bars if b.buy_vol is not None)
        print(f"order flow attached to {got}/{len(bars)} bars from ticks")
    return bars


def _cfg(a, inst) -> BtConfig:
    return BtConfig(inst, a.balance, a.risk, a.spread, a.slippage, a.commission, a.max_spread, a.max_daily_loss, a.max_dd)


def _row(name, m):
    f = lambda x, d=2: "  –  " if x is None else f"{x:.{d}f}"
    return (f"{name:12s} trades={m.get('trades', 0):4d} return={f(m.get('return_pct'))}% maxDD={f(m.get('max_drawdown_pct'))}% "
            f"PF={f(m.get('profit_factor'))} win={f(m.get('win_rate_pct'), 1)}% exp(R)={f(m.get('expectancy_r'), 3)} sharpe={f(m.get('sharpe'))}")


def _common(p):
    p.add_argument("--data"), p.add_argument("--ticks"), p.add_argument("--symbol", default="EURUSD"), p.add_argument("--tf", default="M15", choices=list(registry.TIMEFRAMES))
    p.add_argument("--tz-offset", type=float, default=0.0, help="hours the data clock is ahead of UTC")
    p.add_argument("--tick-size", type=float), p.add_argument("--tick-value", type=float)
    p.add_argument("--balance", type=float, default=10_000), p.add_argument("--risk", type=float, default=1.0, help="risk %% per trade")
    p.add_argument("--spread", type=float, default=0.0, help="spread (points) for bars that have none")
    p.add_argument("--slippage", type=float, default=0.0), p.add_argument("--commission", type=float, default=0.0, help="per lot per side")
    p.add_argument("--max-spread", type=float, default=0.0), p.add_argument("--max-daily-loss", type=float, default=3.0), p.add_argument("--max-dd", type=float, default=10.0)
    p.add_argument("--out", default="quant-report")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="quant", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("demo"); d.add_argument("--bars", type=int, default=20000); d.add_argument("--seed", type=int, default=3)
    r = sub.add_parser("run"); _common(r); r.add_argument("--strategy", required=True); r.add_argument("--params")
    r.add_argument("--no-mc", action="store_true")
    for nm in ("sweep", "walkforward"):
        s = sub.add_parser(nm); _common(s); s.add_argument("--strategy", required=True); s.add_argument("--params"); s.add_argument("--grid", required=True)
        s.add_argument("--metric", default="calmar", choices=METRICS); s.add_argument("--min-trades", type=int, default=30)
        s.add_argument("--is-frac", type=float, default=0.7); s.add_argument("--windows", type=int, default=4)
    rc = sub.add_parser("recommend"); _common(rc); rc.add_argument("--is-frac", type=float, default=0.7)
    st = sub.add_parser("study"); _common(st); st.add_argument("--strategy", required=True); st.add_argument("--params")
    st.add_argument("--tp-pct", type=float, default=0.5); st.add_argument("--max-wait", type=int, default=20)
    sg = sub.add_parser("signals"); _common(sg); sg.add_argument("--strategy", required=True); sg.add_argument("--params")
    ex = sub.add_parser("export-mt5"); ex.add_argument("--symbol", required=True); ex.add_argument("--tf", default="M15")
    ex.add_argument("--from", dest="start", required=True); ex.add_argument("--to", dest="end", required=True)
    ex.add_argument("--out", required=True); ex.add_argument("--ticks", action="store_true"); ex.add_argument("--server-utc-offset-hours", type=float, default=0.0)
    a = ap.parse_args(argv)

    if a.cmd == "list":
        for c in registry.catalog():
            print(f"\n{c['name']}  [{c['fidelity']}]  {c['title']}\n  {c['description']}\n  source: {c['provenance']}")
            print("  params: " + ", ".join(f"{p['key']}={p['default']}" for p in c["params"]))
        return 0

    if a.cmd == "demo":
        bars = synth_bars(a.bars, seed=a.seed)
        cfg = BtConfig(preset("EURUSD"), max_daily_loss_pct=100, max_drawdown_pct=100)  # no loss limits: show every trade
        print(f"SYNTHETIC data ({len(bars)} M15 bars). This checks the machinery; it says NOTHING about profitability.\n")
        for n in registry.names():
            print(_row(n, run_backtest(registry.create(n), bars, cfg).metrics))
        return 0

    if a.cmd == "export-mt5":
        from . import mt5_export
        n = (mt5_export.export_ticks(a.symbol, a.start, a.end, a.out, a.server_utc_offset_hours) if a.ticks
             else mt5_export.export_rates(a.symbol, a.tf, a.start, a.end, a.out, a.server_utc_offset_hours))
        print(f"wrote {n} rows to {a.out}")
        return 0

    if not a.data:
        ap.error("--data is required")
    inst = _inst(a)
    bars = _load(a, inst)
    base = parse_params(getattr(a, "params", None))
    print(f"{len(bars)} bars, {a.symbol} {a.tf}")

    if a.cmd == "run":
        res = run_backtest(registry.create(a.strategy, base), bars, _cfg(a, inst))
        mc = None if a.no_mc else monte_carlo(res.trades, a.risk)
        path = write_report(res, a.out, f"{a.strategy} on {a.symbol} {a.tf}", a.strategy, base, mc=mc)
        print(_row(a.strategy, res.metrics))
        for w in res.warnings:
            print("WARNING:", w)
        print(f"report: {path}\n" + "\n".join("  - " + c for c in CAVEATS[:2]))
    elif a.cmd == "recommend":
        cfg = _cfg(a, inst)
        cfg.max_daily_loss_pct = cfg.max_drawdown_pct = 100.0      # judge the strategies, not the account limits
        out = recommend(bars, cfg, a.is_frac)
        print(f"market read: {out['market']['state']} (efficiency {out['market']['efficiency']})   "
              f"first {out['bars_in_sample']} bars = in-sample, last {out['bars_out_of_sample']} = out-of-sample\n")
        for r in out["ranked"]:
            print(f"{'RECOMMENDED' if r['recommended'] else 'not recommended':16s}{r['name']}")
            print(f"    IN-SAMPLE   {_row('', r['in_sample'])}\n    OUT-SAMPLE  {_row('', r['out_of_sample'])}")
            for why in r["reasons_against"]:
                print(f"    - {why}")
        print(f"\nENGINE PICK: {out['best'] or 'none: stay out of the market'}")
        for w in out["warnings"]:
            print("WARNING:", w)
        os.makedirs(a.out, exist_ok=True); json.dump(out, open(os.path.join(a.out, "recommendation.json"), "w"), indent=2)
    elif a.cmd == "sweep":
        out = sweep(a.strategy, base, parse_grid(a.grid), bars, _cfg(a, inst), a.is_frac, a.metric, a.min_trades)
        print(f"{out['combos_tested']} combinations; ranked on the first {out['bars_in_sample']} bars; tested on the last {out['bars_out_of_sample']}\n")
        for row in out["ranked"]:
            print(f"params {row['params']}\n  IN-SAMPLE   {_row('', row['in_sample'])}\n  OUT-SAMPLE  {_row('', row['out_of_sample'] or {})}\n  held up: {row['held_up']}")
        for w in out["warnings"]:
            print("WARNING:", w)
        os.makedirs(a.out, exist_ok=True); json.dump(out, open(os.path.join(a.out, "sweep.json"), "w"), indent=2)
    elif a.cmd == "walkforward":
        out = walk_forward(a.strategy, base, parse_grid(a.grid), bars, _cfg(a, inst), a.windows, a.is_frac, a.metric, a.min_trades)
        for w in out["windows"]:
            print(f"window {w['window']}: params={w.get('params')}  {_row('', w.get('test', {})) if w.get('test') else w.get('note')}")
        print("\nCOMBINED OUT-OF-SAMPLE:", _row(a.strategy, out["combined_out_of_sample"]))
        os.makedirs(a.out, exist_ok=True); json.dump(out, open(os.path.join(a.out, "walkforward.json"), "w"), indent=2)
    elif a.cmd == "study":
        out = signal_study(a.strategy, base, bars, a.tp_pct, a.max_wait)
        print(f"{out['signals']} signals, hit rate {out['hit_rate_pct']}%  (buy {out['buy']}, sell {out['sell']})\n{out['note']}")
    elif a.cmd == "signals":
        strat, rows = registry.create(a.strategy, base), []
        strat.bind_timeframe(registry.TIMEFRAMES[a.tf])
        for b in bars:
            strat.update(b)
            s = strat.signal(None)
            if s is not None and hasattr(s, "side"):
                rows.append((b.t, s.side))
        os.makedirs(a.out, exist_ok=True)
        path = os.path.join(a.out, "signals.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["bar_open_time_utc", "side"]); w.writerows(rows)
        print(f"{len(rows)} signals written to {path}\nCompare these with the arrows on your TradingView chart (same symbol, timeframe and settings).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
