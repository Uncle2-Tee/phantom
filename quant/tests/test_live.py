from types import SimpleNamespace as NS

import pytest
from helpers import Scripted, bar, buy, sell

from quant import registry
from quant.data import synth_bars
from quant.live import LiveStrategy, MAX_RISK_PCT
from quant.models import CloseIntent, Entry, Exit, OrderIntent
from quant.sizing import lots_for_risk


class FakeMT5:
    TIMEFRAME_M15 = 15
    POSITION_TYPE_BUY, POSITION_TYPE_SELL, COPY_TICKS_ALL = 0, 1, -1

    def __init__(self, bars, cursor, spread=0.00012, stops_level=0):
        self.bars, self.cursor, self.spread, self.stops = bars, cursor, spread, stops_level
        self.positions, self.ticks = [], []

    def symbol_info(self, s):
        return NS(point=1e-5, digits=5, trade_tick_size=1e-5, trade_tick_value=1.0, volume_min=0.01, volume_step=0.01,
                  volume_max=100.0, trade_stops_level=self.stops)

    def symbol_select(self, s, on): return True

    def symbol_info_tick(self, s):
        b = self.bars[self.cursor]
        return NS(bid=b.o, ask=b.o + self.spread, time=b.t)

    def copy_rates_from_pos(self, s, tf, start, count):
        end = self.cursor - start
        lo = max(0, end - count + 1)
        return [NS(time=b.t, open=b.o, high=b.h, low=b.l, close=b.c, tick_volume=b.v, spread=round(b.spread / 1e-5))
                for b in self.bars[lo:end + 1]]

    def positions_get(self, symbol=None): return tuple(self.positions)
    def copy_ticks_range(self, s, a, b, flags): return self.ticks


CTX = NS(account=NS(balance=10_000.0))
CFG = {"name": "ema_cross", "symbol": "EURUSD", "timeframe": "M15", "params": {}, "risk_pct": 1.0, "max_spread_points": 0}


def ctx(fake): return NS(mt5=fake, account=CTX.account)


def mk_live(fake, cfg=None, strategy=None):
    live = LiveStrategy({**CFG, **(cfg or {})})
    if strategy is not None:
        live.strategy = strategy
    return live


def test_live_signals_land_on_exactly_the_same_bars_as_the_backtest_logic():
    bars = synth_bars(2500, seed=14)
    start = 1200
    fake = FakeMT5(bars, start)
    live = mk_live(fake)
    emitted = []
    for cur in range(start, len(bars) - 1):
        fake.cursor = cur
        for intent in live.on_tick(ctx(fake)):
            if isinstance(intent, OrderIntent):
                emitted.append(bars[cur - 1].t)          # the order goes out right after bar cur-1 closes

    warm = max(registry.create("ema_cross").warmup + 50, 300)
    direct = registry.create("ema_cross")
    for b in bars[start - warm:start]:
        direct.update(b)
    expected = []
    for i in range(start, len(bars) - 1):
        direct.update(bars[i])
        s = direct.signal(None)
        if isinstance(s, Entry):
            expected.append(bars[i].t)
    assert emitted == expected and len(expected) >= 3


def test_one_decision_per_bar_and_catching_up_after_a_gap():
    bars = synth_bars(1000, seed=3)
    fake = FakeMT5(bars, 600)
    live = mk_live(fake, strategy=Scripted({}))
    seen = []
    live.strategy.update = lambda b: seen.append(b.t)
    live.on_tick(ctx(fake))                                  # init + warm-up
    n_warm = len(seen)
    assert live.on_tick(ctx(fake)) == [] and len(seen) == n_warm        # same forming bar again: nothing new
    fake.cursor = 601
    live.on_tick(ctx(fake))
    assert seen[n_warm:] == [bars[600].t - 0] or seen[n_warm:] == [bars[600].t]   # exactly the newly completed bar
    fake.cursor = 605                                        # the terminal was offline for 4 bars
    live.on_tick(ctx(fake))
    assert seen[-4:] == [b.t for b in bars[601:605]]         # all fed to the strategy, in order, none skipped


def test_entry_is_sized_from_risk_and_stops_are_placed_at_the_right_prices():
    bars = synth_bars(800, seed=5)
    fake = FakeMT5(bars, 500)
    sc = Scripted({})
    live = mk_live(fake, {"risk_pct": 1.0}, sc)
    live.on_tick(ctx(fake))
    sc.script = {sc.i + 1: buy(sl=0.0020, tp=0.0040)}
    fake.cursor = 501
    [o] = live.on_tick(ctx(fake))
    ask = bars[501].o + fake.spread
    assert isinstance(o, OrderIntent) and o.side == "buy"
    assert o.volume == 0.5                                   # 1% of 10,000 = 100 risk; 0.0020 stop = 200 per lot
    assert o.sl == pytest.approx(ask - 0.0020, abs=1e-5) and o.tp == pytest.approx(ask + 0.0040, abs=1e-5)
    sc.script = {sc.i + 1: sell(sl=0.0020, tp=None)}
    fake.cursor = 502
    [s] = live.on_tick(ctx(fake))
    assert s.side == "sell" and s.sl == pytest.approx(bars[502].o + 0.0020, abs=1e-5) and s.tp is None


def test_risk_is_capped_at_two_percent_whatever_the_config_says():
    assert LiveStrategy({**CFG, "risk_pct": 25}).risk_pct == MAX_RISK_PCT


def test_entries_are_skipped_for_wide_spread_tight_stops_broker_minimums_and_tiny_accounts():
    bars = synth_bars(800, seed=5)
    def run(fake, cfg=None, sl=0.0020, balance=10_000.0):
        sc = Scripted({})
        live = mk_live(fake, cfg, sc)
        live.on_tick(ctx(fake))
        sc.script = {sc.i + 1: buy(sl=sl)}
        fake.cursor += 1
        return live.on_tick(NS(mt5=fake, account=NS(balance=balance)))
    assert run(FakeMT5(bars, 500, spread=0.0005), {"max_spread_points": 20}) == []       # 50 pts > 20
    assert len(run(FakeMT5(bars, 500), {"max_spread_points": 20})) == 1                   # 12 pts is fine
    assert run(FakeMT5(bars, 500), sl=0.00015) == []                                      # tighter than 2x spread
    assert run(FakeMT5(bars, 500, stops_level=300), sl=0.0020) == []                      # broker needs >= 300 pts + spread
    assert run(FakeMT5(bars, 500), sl=0.0100, balance=100.0) == []                        # min lot would over-risk


def test_exit_signal_closes_only_this_bots_position_and_reverse_closes_then_opens():
    bars = synth_bars(800, seed=5)
    fake = FakeMT5(bars, 500)
    fake.positions = [NS(magic=1234, type=0, price_open=1.1, sl=1.0, tp=0.0, time=bars[490].t, volume=1.0)]   # someone else's
    sc = Scripted({})
    live = mk_live(fake, None, sc)
    live.on_tick(ctx(fake))
    sc.script = {sc.i + 1: lambda pos: Exit("x") if pos else None}
    fake.cursor = 501
    assert live.on_tick(ctx(fake)) == []                      # foreign position is invisible to us

    fake.positions = [NS(magic=770077, type=0, price_open=1.1, sl=1.0, tp=0.0, time=bars[495].t, volume=1.0)]
    sc.script = {sc.i + 1: lambda pos: Exit("opposite") if pos else None}
    fake.cursor = 502
    [c] = live.on_tick(ctx(fake))
    assert isinstance(c, CloseIntent) and c.symbol == "EURUSD"

    sc.script = {sc.i + 1: lambda pos: Entry("sell", 0.002, 0.004, reverse=True)}
    fake.cursor = 503
    out = live.on_tick(ctx(fake))
    assert [type(x).__name__ for x in out] == ["CloseIntent", "OrderIntent"] and out[1].side == "sell"

    sc.script = {sc.i + 1: lambda pos: Entry("buy", 0.002, 0.004)}          # same direction, no reverse flag: already in
    fake.cursor = 504
    assert live.on_tick(ctx(fake)) == []


def test_position_is_read_from_mt5_with_bars_held():
    bars = synth_bars(800, seed=5)
    fake = FakeMT5(bars, 500)
    seen = {}
    sc = Scripted({})
    live = mk_live(fake, None, sc)
    live.on_tick(ctx(fake))
    fake.positions = [NS(magic=770077, type=1, price_open=1.2345, sl=1.25, tp=1.2, time=bars[495].t, volume=0.3)]
    sc.script = {sc.i + 1: lambda pos: seen.setdefault("p", pos) and None}
    fake.cursor = 501
    live.on_tick(ctx(fake))
    p = seen["p"]
    assert (p.side, p.entry, p.sl, p.tp, p.volume) == ("sell", 1.2345, 1.25, 1.2, 0.3) and p.bars_held == 5


def test_not_enough_history_or_unknown_symbol_means_wait_not_crash():
    bars = synth_bars(800, seed=5)
    assert mk_live(FakeMT5(bars, 5)).on_tick(ctx(FakeMT5(bars, 5))) == []        # only 5 bars of history

    class NoSymbol(FakeMT5):
        def symbol_info(self, s): return None
    f = NoSymbol(bars, 500)
    assert mk_live(f).on_tick(ctx(f)) == []


def test_auto_mode_runs_the_engines_pick_and_stays_out_when_nothing_qualifies(monkeypatch):
    import quant.live as live_mod
    bars = synth_bars(4000, seed=5)
    pick = lambda best: (lambda b, cfg, *a, **k: {"best": best, "ranked": [], "market": {}, "warnings": []})
    auto = {"mode": "auto", "name": "auto"}

    monkeypatch.setattr(live_mod, "recommend", pick("ema_ma_cross"))
    fake = FakeMT5(bars, 3500)
    live = mk_live(fake, auto)
    assert live.strategy is None and live.auto                      # nothing is chosen until the engine has looked at the data
    live.on_tick(ctx(fake))
    assert live.ready and live.name == "ema_ma_cross" and live.strategy.name == "ema_ma_cross"
    assert live.strategy.chart_s == 900                             # the live runner tells the strategy the timeframe

    monkeypatch.setattr(live_mod, "recommend", pick(None))
    fake2 = FakeMT5(bars, 3500)
    live2 = mk_live(fake2, auto)
    for cur in range(3500, 3560):
        fake2.cursor = cur
        assert live2.on_tick(ctx(fake2)) == []                      # no qualifying strategy: it never trades
    assert not live2.ready and live2.strategy is None and live2._auto_done


def test_auto_mode_waits_for_enough_history_then_judges_once(monkeypatch):
    import quant.live as live_mod
    calls = []
    monkeypatch.setattr(live_mod, "recommend", lambda *a, **k: calls.append(1) or {"best": None, "ranked": [], "market": {}, "warnings": []})
    bars = synth_bars(4000, seed=6)
    fake = FakeMT5(bars, 500)                                       # only 500 bars of history
    live = mk_live(fake, {"mode": "auto", "name": "auto"})
    assert live.on_tick(ctx(fake)) == [] and calls == [] and not live._auto_done
    live._retry_at = 0.0
    fake.cursor = 3000
    live.on_tick(ctx(fake))
    for _ in range(3):
        live.on_tick(ctx(fake))
    assert len(calls) == 1                                          # judged once per session, not every loop


def test_auto_mode_with_the_real_recommender_is_consistent():
    bars = synth_bars(4000, seed=7)
    fake = FakeMT5(bars, 3500)
    live = mk_live(fake, {"mode": "auto", "name": "auto"})
    live.on_tick(ctx(fake))
    rec = live.recommendation
    assert rec is not None and live.ready == (rec["best"] is not None)
    if rec["best"]:
        assert next(r for r in rec["ranked"] if r["name"] == rec["best"])["recommended"]
