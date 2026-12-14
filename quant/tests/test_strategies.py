import pytest
from helpers import bar

from quant import registry
from quant.backtest import BtConfig, run_backtest
from quant.data import synth_bars
from quant.models import Entry, Exit, Position, preset
from quant.recommend import MIN_BARS, _verdict, market_read, recommend
from quant.strategies.base import infer_timeframe

LONG = Position("buy", 1.0, 0.9, None, 0)
SHORT = Position("sell", 1.0, 1.1, None, 0)
NEW = {"ema_cross", "ema_ma_cross", "smart_ema", "ema_ribbon", "calebs_analysis"}
REMOVED = {"orderflow", "apa", "ema9", "ema20", "ema50", "ema200", "vmc_swing", "atr_signals", "indibot", "bbm", "sniper"}


def feed(s, bars):
    for b in bars:
        s.update(b)
    return s


def from_closes(closes, step=900, wick=0.0001):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        out.append(bar(i, prev, max(prev, c) + wick, min(prev, c) - wick, c))
        prev = c
    return out


def ref_ema(xs, n):
    """Independent EMA (SMA seed), written here on purpose so the test doesn't share code with the strategy."""
    out, v, k = [], None, 2 / (n + 1)
    for i, x in enumerate(xs):
        if i + 1 < n:
            out.append(None)
            continue
        v = sum(xs[:n]) / n if v is None else v + k * (x - v)
        out.append(v)
    return out


# ------------------------------------------------------------------ registry
def test_registry_holds_exactly_the_new_strategies_and_none_of_the_old():
    assert set(registry.names()) == NEW
    assert not (REMOVED & set(registry.names()))
    for c in registry.catalog():
        assert c["title"] and c["description"] and c["provenance"] and c["fidelity"] in ("original", "port", "interpreted")
        assert c["params"] and all("key" in p and "kind" in p for p in c["params"])
    cat = {c["name"]: c for c in registry.catalog()}
    assert cat["ema_ribbon"]["fidelity"] == "interpreted"        # the Pine script has no signals: the rule is ours, and it says so
    assert cat["ema_cross"]["fidelity"] == cat["smart_ema"]["fidelity"] == cat["ema_ma_cross"]["fidelity"] == "port"


def test_parameter_validation_rejects_bad_input_with_readable_messages():
    assert registry.validate("ema_cross", {"fast": 12})["fast"] == 12
    for name, bad, msg in [("ema_cross", {"nope": 1}, "unknown parameter"), ("ema_cross", {"fast": 1}, "between"),
                           ("ema_cross", {"fast": 10.5}, "whole number"), ("ema_cross", {"reverse": 1}, "true or false"),
                           ("smart_ema", {"htf": "W1"}, "one of"), ("ema_cross", {"fast": 20, "slow": 20}, "differ"),
                           ("ema_ribbon", {"p1": 60}, "EMA 1 < EMA 2")]:
        with pytest.raises(ValueError, match=msg):
            registry.validate(name, bad)
    with pytest.raises(ValueError, match="unknown strategy"):
        registry.get("martingale")


# ------------------------------------------------------------------ 4. single EMA cross
def test_ema_cross_signals_on_exactly_the_bar_where_fast_crosses_slow():
    closes = [1.10] * 40 + [1.10 + 0.002 * i for i in range(1, 30)] + [1.158 - 0.003 * i for i in range(1, 40)]
    bars = from_closes(closes)
    fast, slow = ref_ema(closes, 10), ref_ema(closes, 20)
    expect = {}
    for i in range(1, len(closes)):
        if None in (fast[i], slow[i], fast[i - 1], slow[i - 1]):
            continue
        if fast[i] > slow[i] and fast[i - 1] <= slow[i - 1]:
            expect[i] = "buy"
        elif fast[i] < slow[i] and fast[i - 1] >= slow[i - 1]:
            expect[i] = "sell"
    s, got = registry.create("ema_cross"), {}
    for i, b in enumerate(bars):
        s.update(b)
        sig = s.signal(None)
        if isinstance(sig, Entry):
            got[i] = sig.side
    assert got == expect and set(expect.values()) == {"buy", "sell"}


def test_signal_strategies_reverse_or_exit_on_the_opposite_signal_and_ignore_the_same_side():
    down = from_closes([1.10] * 40 + [1.10 - 0.002 * i for i in range(1, 25)])
    for reverse in (True, False):
        s = feed(registry.create("ema_cross", {"reverse": reverse}), down)
        s.sig = -1
        r = s.signal(LONG)
        assert (isinstance(r, Entry) and r.reverse and r.side == "sell") if reverse else isinstance(r, Exit)
        assert s.signal(SHORT) is None                                   # already short: nothing to do
        assert s.signal(None).side == "sell" and s.signal(None).sl_dist > 0


# ------------------------------------------------------------------ 5/7. EMA & MA crossover
def test_ema_ma_cross_follows_the_original_pos_state_and_ignores_the_first_reading():
    closes = [1.10 + 0.001 * i for i in range(40)] + [1.14 - 0.001 * i for i in range(1, 50)] + [1.09 + 0.002 * i for i in range(1, 40)]
    sma = [None if i < 9 else sum(closes[i - 9:i + 1]) / 10 for i in range(len(closes))]
    xs = [x for x in sma if x is not None]
    ema = [None] * 9 + ref_ema(xs, 10)
    pos, expect = 0, {}
    for i in range(len(closes)):
        if ema[i] is None:
            continue
        new = 1 if ema[i] < sma[i] else -1 if ema[i] > sma[i] else pos
        if new != pos and pos != 0:
            expect[i] = new
        pos = new
    s, got = registry.create("ema_ma_cross"), {}
    for i, b in enumerate(from_closes(closes)):
        s.update(b)
        if s.sig:
            got[i] = s.sig
    assert got == expect and set(expect.values()) == {1, -1}


# ------------------------------------------------------------------ 6. Smart EMA
def day_bars(days, per_day=96):
    """`days` days of M15 bars at a flat 100, as a list of mutable closes (bar index i is UTC day i // per_day)."""
    return [100.0] * (days * per_day)


def test_smart_ema_uses_the_forming_daily_ema_and_signals_on_the_cross_bar():
    per = 96
    closes = day_bars(30)
    jump = 20 * per + 10                                   # on day 20, price pops 5 points above the flat 100
    for i in range(jump, 21 * per):
        closes[i] = 105.0
    bars = [bar(i, c, c + 0.01, c - 0.01, c) for i, c in enumerate(closes)]
    s, sigs = registry.create("smart_ema"), {}
    s.bind_timeframe(900)
    for i, b in enumerate(bars):
        s.update(b)
        if s.sig:
            sigs[i] = s.sig
    # a buy on the first bar whose close is above the live daily EMA; the sell is price falling back through it next day
    assert sigs == {jump: 1, 21 * per: -1}
    daily = [100.0] * 20                                   # 20 completed flat days, then day 20 is forming
    base = ref_ema(daily, 10)[-1]
    k = 2 / 11
    assert s.prev_e is not None
    # the live EMA on the last bar of day 20 = completed-days EMA + k * (price - it)
    s2 = registry.create("smart_ema")
    s2.bind_timeframe(900)
    for b in bars[:21 * per]:
        s2.update(b)
    assert s2.prev_e == pytest.approx(base + k * (105.0 - base))


def test_smart_ema_warmup_scales_with_the_chart_timeframe():
    s = registry.create("smart_ema")
    s.bind_timeframe(3600)
    h1 = s.warmup
    s.bind_timeframe(300)
    assert s.warmup > h1 and registry.create("smart_ema", {"htf": "chart"}).warmup < h1
    assert infer_timeframe(from_closes([1.0] * 10)) == 900


# ------------------------------------------------------------------ 8. EMA stack
def test_ema_ribbon_enters_once_when_the_stack_forms_and_exits_when_it_breaks():
    closes = [1.00] * 250 + [1.00 + 0.001 * i for i in range(1, 200)] + [1.20 - 0.004 * i for i in range(1, 80)]
    s, events = registry.create("ema_ribbon"), []
    pos = None
    for i, b in enumerate(from_closes(closes)):
        s.update(b)
        sig = s.signal(pos)
        if isinstance(sig, Entry):
            events.append((i, "buy" if sig.side == "buy" else "sell"))
            pos = Position(sig.side, b.c, b.c - sig.sl_dist, None, 0)
        elif isinstance(sig, Exit):
            events.append((i, "exit"))
            pos = None
    kinds = [k for _, k in events]
    assert kinds[:2] == ["buy", "exit"]                    # one entry as the stack formed (not one per bar), then it exits
    assert kinds.count("buy") == 1 and events[1][0] > events[0][0]


def test_ema_ribbon_never_enters_while_the_emas_are_tangled():
    s = registry.create("ema_ribbon")
    for b in from_closes([1.0 + (0.001 if i % 2 else -0.001) for i in range(600)]):
        s.update(b)
        assert s.signal(None) is None


# ------------------------------------------------------------------ every strategy
def test_every_strategy_runs_clean_on_noisy_data_and_never_proposes_a_stopless_trade():
    bars = synth_bars(6000, seed=21)
    cfg = BtConfig(preset("EURUSD"), max_daily_loss_pct=100, max_drawdown_pct=100)
    for name in registry.names():
        res = run_backtest(registry.create(name), bars, cfg)
        assert res.metrics["trades"] >= 0 and res.equity
        for t in res.trades:
            assert t.sl != t.entry and t.volume > 0


# ------------------------------------------------------------------ the recommender ("auto" mode)
CFG = BtConfig(preset("EURUSD"), max_daily_loss_pct=100, max_drawdown_pct=100)


def test_verdict_demands_profit_in_both_halves_enough_trades_and_a_real_profit_factor():
    good_is, good_oos = {"expectancy_r": 0.2}, {"trades": 30, "expectancy_r": 0.3, "profit_factor": 1.6}
    assert _verdict(good_is, good_oos, 10, 1.2) == (True, [])
    ok, why = _verdict({"expectancy_r": -0.1}, good_oos, 10, 1.2)
    assert not ok and "first 70%" in why[0]
    ok, why = _verdict(good_is, {**good_oos, "expectancy_r": -0.1, "profit_factor": 0.8}, 10, 1.2)
    assert not ok and any("unseen" in w for w in why) and any("profit factor" in w for w in why)
    ok, why = _verdict(good_is, {**good_oos, "trades": 4}, 10, 1.2)
    assert not ok and "only 4" in why[0]                   # a lucky handful of trades is not evidence


def test_recommender_ranks_everything_and_only_picks_what_held_up_out_of_sample():
    out = recommend(synth_bars(8000, seed=3), CFG)
    assert {r["name"] for r in out["ranked"]} == set(registry.names())
    assert out["bars_in_sample"] + out["bars_out_of_sample"] == out["bars"] == 8000 and out["warnings"]
    if out["best"]:
        top = out["ranked"][0]
        assert top["name"] == out["best"] and top["recommended"] and not top["reasons_against"]
        assert top["out_of_sample"]["expectancy_r"] > 0 and top["in_sample"]["expectancy_r"] > 0
    for r in out["ranked"]:
        assert r["recommended"] == (not r["reasons_against"])


def test_recommender_says_stay_out_when_nothing_clears_the_bar():
    out = recommend(synth_bars(6000, seed=3), CFG, min_pf=1e9)
    assert out["best"] is None and "staying out" in out["warnings"][0].replace("stay out", "staying out") or "stay out" in out["warnings"][0]
    assert not any(r["recommended"] for r in out["ranked"])


def test_recommender_refuses_to_judge_on_too_little_data_and_can_be_limited_to_candidates():
    with pytest.raises(ValueError, match="at least"):
        recommend(synth_bars(MIN_BARS - 1), CFG)
    out = recommend(synth_bars(4000, seed=2), CFG, candidates=["ema_cross"])
    assert [r["name"] for r in out["ranked"]] == ["ema_cross"]


def test_the_judgement_never_uses_data_after_the_split_to_decide_the_in_sample_numbers():
    bars = synth_bars(6000, seed=9)
    a = recommend(bars, CFG)
    split = int(len(bars) * 0.7)
    other = synth_bars(len(bars), seed=77)
    tail = [type(b)(bars[split - 1].t + (i + 1) * 900, b.o, b.h, b.l, b.c, b.v, b.spread) for i, b in enumerate(other[split:])]
    b = recommend(bars[:split] + tail, CFG)
    for ra in a["ranked"]:
        rb = next(r for r in b["ranked"] if r["name"] == ra["name"])
        assert ra["in_sample"] == rb["in_sample"]


def test_market_read_is_context_only_trending_versus_choppy():
    up = from_closes([1.0 + 0.001 * i for i in range(300)])
    chop = from_closes([1.0 + (0.001 if i % 2 else -0.001) for i in range(300)])
    assert market_read(up)["state"] == "trending" and market_read(chop)["state"] == "choppy"
    assert market_read(up[:50])["state"] == "unknown"
