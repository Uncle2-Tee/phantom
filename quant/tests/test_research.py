import csv
import json
import os

import pytest
from helpers import EUR, T0

from quant import registry
from quant.backtest import BtConfig, Result, run_backtest
from quant.cli import main as cli
from quant.data import load_bars_csv, load_ticks_csv, parse_time, synth_bars
from quant.metrics import compute, monthly_returns
from quant.models import preset
from quant.optimize import expand_grid, monte_carlo, sweep, walk_forward
from quant.report import write_report
from quant.study import signal_study

CFG = BtConfig(EUR, max_daily_loss_pct=100, max_drawdown_pct=100)


def res_from(equity, balance=10_000.0):
    return Result(BtConfig(EUR, balance=balance), [], equity, {}, [])


def test_metrics_drawdown_and_monthly_returns_on_a_known_curve():
    day = 86400
    r = res_from([(T0, 10_000), (T0 + day, 10_100), (T0 + 2 * day, 9_900), (T0 + 3 * day, 10_300)])
    m = compute(r)
    assert m["max_drawdown_pct"] == pytest.approx((10_100 - 9_900) / 10_100 * 100, abs=0.01)
    assert m["net_profit"] == 300 and m["return_pct"] == 3.0 and m["max_drawdown_abs"] == 200
    assert monthly_returns(r) == {"2023-11": 3.0}


def test_grid_expansion_and_its_overfitting_guard():
    assert len(expand_grid({"a": [1, 2, 3], "b": [4, 5]})) == 6
    with pytest.raises(ValueError, match="too many"):
        expand_grid({"a": list(range(30)), "b": list(range(30))})


def test_sweep_never_lets_the_out_of_sample_data_influence_the_choice():
    bars = synth_bars(9000, seed=4)
    grid = {"fast": [4, 6, 8, 10], "sl_atr": [1.0, 1.5, 2.0]}
    a = sweep("ema_cross", {}, grid, bars, CFG, 0.7, "profit_factor", min_trades=10)
    split = int(len(bars) * 0.7)
    other = synth_bars(len(bars), seed=99)
    scrambled = bars[:split] + [type(b)(bars[split - 1].t + (i + 1) * 900, b.o, b.h, b.l, b.c, b.v, b.spread) for i, b in enumerate(other[split:])]
    b = sweep("ema_cross", {}, grid, scrambled, CFG, 0.7, "profit_factor", min_trades=10)
    assert [r["params"] for r in a["ranked"]] == [r["params"] for r in b["ranked"]]       # same in-sample data -> same picks
    assert [r["is_score"] for r in a["ranked"]] == [r["is_score"] for r in b["ranked"]]
    assert a["ranked"] and a["ranked"][0]["out_of_sample"] != b["ranked"][0]["out_of_sample"]   # only the OOS column moved
    assert any("combinations were tried" in w for w in a["warnings"])


def test_sweep_flags_picks_that_do_not_hold_up_and_rejects_bad_metrics():
    out = sweep("ema_cross", {}, {"fast": [5, 10]}, synth_bars(6000, seed=8), CFG, metric="net_profit", min_trades=1)
    assert all(isinstance(r["held_up"], bool) for r in out["ranked"])
    with pytest.raises(ValueError, match="metric must be"):
        sweep("ema_cross", {}, {"fast": [10]}, synth_bars(1000), CFG, metric="vibes")
    none = sweep("ema_cross", {}, {"fast": [10]}, synth_bars(3000, seed=1), CFG, min_trades=10_000)
    assert none["ranked"] == [] and any("nothing was ranked" in w for w in none["warnings"])


def test_walk_forward_trades_only_unseen_data_and_chains_the_balance():
    bars = synth_bars(12_000, seed=6)
    out = walk_forward("ema_cross", {}, {"fast": [8, 12], "sl_atr": [1.5, 2.0]}, bars, CFG, windows=3, is_frac=0.6, min_trades=5)
    assert len(out["windows"]) == 3
    first_test_start = bars[int(len(bars) * 0.6)].t
    comb = out["combined_out_of_sample"]
    assert comb["start"] >= first_test_start                    # nothing before the first test window is in the result
    assert comb["trades"] == sum(w["test"]["trades"] for w in out["windows"] if w.get("test"))


def test_monte_carlo_is_reproducible_and_honest_about_thin_data():
    from quant.backtest import Trade
    mk = lambda r: Trade("buy", 0, 1, 1, 1, 1, None, 1, r * 100, r, "x", 1, 100)
    wins = [mk(2.0)] * 15 + [mk(-1.0)] * 15
    a, b = monte_carlo(wins, 1.0, 500, seed=3), monte_carlo(wins, 1.0, 500, seed=3)
    assert a == b and a["return_pct"]["p5"] < a["return_pct"]["p50"] < a["return_pct"]["p95"]
    assert a["max_drawdown_pct"]["p95"] >= a["max_drawdown_pct"]["p50"]
    assert monte_carlo([mk(2.0)] * 30, 1.0, 200)["probability_of_loss_pct"] == 0.0
    assert "too few" in monte_carlo(wins[:5], 1.0)["warning"]


def test_signal_study_is_labelled_as_hindsight_and_counts_hits():
    bars = synth_bars(4000, seed=2)
    out = signal_study("smart_ema", {"length": 20}, bars, tp_pct=0.2, max_wait=15)
    assert out["signals"] == out["buy"]["n"] + out["sell"]["n"] > 0
    assert 0 <= out["hit_rate_pct"] <= 100 and "does NOT mean" in out["note"]


# ------------------------------------------------------------------ data + report + cli
MT5_EXPORT = ("<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
              "2024.01.02\t10:00:00\t1.10000\t1.10100\t1.09900\t1.10050\t120\t0\t12\n"
              "2024.01.02\t10:15:00\t1.10050\t1.10200\t1.10000\t1.10150\t95\t0\t10\n")


def test_loads_the_mt5_bar_export_converting_spread_points_and_timezone(tmp_path):
    p = tmp_path / "EURUSD15.csv"
    p.write_text(MT5_EXPORT)
    bars = load_bars_csv(str(p), EUR, tz_offset_h=3)             # data clock is UTC+3
    assert len(bars) == 2 and bars[0].c == 1.1005 and bars[0].v == 120
    assert bars[0].spread == pytest.approx(12 * 1e-5)            # points -> price
    assert bars[0].t == parse_time("2024.01.02 07:00:00")        # 10:00 UTC+3 = 07:00 UTC
    assert bars[1].t - bars[0].t == 900


def test_loader_rejects_duplicate_timestamps_and_accepts_plain_csv(tmp_path):
    p = tmp_path / "dup.csv"
    p.write_text("time,open,high,low,close\n2024-01-02 10:00:00,1,2,0.5,1.5\n2024-01-02 10:00:00,1,2,0.5,1.5\n")
    with pytest.raises(ValueError, match="duplicate"):
        load_bars_csv(str(p), EUR)
    q = tmp_path / "ok.csv"
    q.write_text("time,open,high,low,close,tick_volume,spread,buy_vol,sell_vol\n1704189600,1,2,0.5,1.5,10,5,7,3\n")
    [b] = load_bars_csv(str(q), EUR)
    assert b.buy_vol == 7 and b.sell_vol == 3 and b.v == 10
    t = tmp_path / "ticks.csv"
    t.write_text("time_msc,bid,ask,last,volume,flags\n1704189600500,1.1,1.1002,0,0,6\n")
    [k] = load_ticks_csv(str(t))
    assert k.t_ms == 1704189600500 and k.ask == 1.1002


def test_synthetic_data_is_reproducible_and_skips_weekends():
    a, b = synth_bars(600, seed=9), synth_bars(600, seed=9)
    assert [x.c for x in a] == [x.c for x in b]
    assert all(((x.t // 86400) + 3) % 7 < 5 for x in a)
    assert all(x.l <= min(x.o, x.c) and x.h >= max(x.o, x.c) for x in a)


def test_report_writes_json_csv_and_an_html_page_that_leads_with_the_caveats(tmp_path):
    bars = synth_bars(3000, seed=7)
    res = run_backtest(registry.create("ema_cross"), bars, CFG)
    path = write_report(res, str(tmp_path), "t <script>", "ema_cross", {}, notes=["note <b>x</b>"], mc=monte_carlo(res.trades, 1.0, 200))
    html = open(path, encoding="utf-8").read()
    assert html.index("Read this first") < html.index("Equity")
    assert "<script>" not in html and "&lt;script&gt;" in html            # titles/notes are escaped
    j = json.load(open(tmp_path / "report.json"))
    assert j["metrics"]["trades"] == len(res.trades) and j["caveats"]
    assert len(list(csv.reader(open(tmp_path / "trades.csv")))) == len(res.trades) + 1


def test_cli_run_sweep_study_signals_end_to_end(tmp_path, capsys):
    data = tmp_path / "bars.csv"
    bars = synth_bars(5000, seed=12)
    with open(data, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["time", "open", "high", "low", "close", "tick_volume", "spread"])
        w.writerows([(b.t, b.o, b.h, b.l, b.c, b.v, round(b.spread / 1e-5)) for b in bars])
    out = str(tmp_path / "out")
    base = ["--data", str(data), "--symbol", "EURUSD", "--out", out]
    assert cli(["run", "--strategy", "ema_cross", "--params", "fast=8,reverse=false", *base]) == 0
    assert os.path.exists(os.path.join(out, "report.html"))
    assert cli(["sweep", "--strategy", "ema_cross", "--grid", "fast=8,10;sl_atr=1.5,2.0", "--min-trades", "3", *base]) == 0
    assert os.path.exists(os.path.join(out, "sweep.json"))
    assert cli(["study", "--strategy", "smart_ema", "--params", "length=20", *base]) == 0
    assert cli(["signals", "--strategy", "ema_ma_cross", "--params", "ma_len=8", *base]) == 0
    assert open(os.path.join(out, "signals.csv")).readline().startswith("bar_open_time_utc")
    assert cli(["recommend", *base]) == 0
    rec = json.load(open(os.path.join(out, "recommendation.json")))
    assert {r["name"] for r in rec["ranked"]} == set(registry.names()) and rec["warnings"]
    assert cli(["list"]) == 0 and cli(["demo", "--bars", "1500"]) == 0
    text = capsys.readouterr().out
    assert "SYNTHETIC" in text and "NOTHING about profitability" in text
