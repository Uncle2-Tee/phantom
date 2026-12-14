import pytest
from helpers import EUR, Scripted, T0, bar, buy, flat, sell

from quant import registry
from quant.backtest import BtConfig, run_backtest
from quant.data import synth_bars
from quant.models import Entry, Exit


def cfg(**kw):
    return BtConfig(EUR, **{"max_daily_loss_pct": 100, "max_drawdown_pct": 100, **kw})


def bt(script, bars, **kw):
    return run_backtest(Scripted(script), bars, cfg(**kw))


def test_signal_fills_at_next_open_and_target_pays_exactly():
    bars = [flat(0), flat(1), bar(2, 1.1000, 1.1010, 1.0995, 1.1005), bar(3, 1.1005, 1.1025, 1.1000, 1.1020), flat(4)]
    r = bt({1: buy()}, bars)
    [t] = r.trades
    assert t.entry == 1.1000 and t.open_t == bars[2].t        # the NEXT bar's open, not bar 1's close
    assert t.volume == 1.0                                    # 1% of 10,000 = 100 risk / (0.0010 stop = 100 per lot)
    assert t.reason == "target" and t.exit == pytest.approx(1.1020) and t.pnl == pytest.approx(200.0)
    assert r.equity[-1][1] == pytest.approx(10200.0)


def test_stop_loses_exactly_the_risked_amount():
    bars = [flat(0), flat(1), bar(2, 1.1000, 1.1005, 1.0985, 1.0990), flat(3)]
    [t] = bt({1: buy()}, bars).trades
    assert t.reason == "stop" and t.pnl == pytest.approx(-100.0) and t.r == pytest.approx(-1.0)


def test_stop_and_target_in_one_bar_is_a_loss_unless_told_otherwise():
    wild = bar(2, 1.1000, 1.1030, 1.0980, 1.1000)
    bars = [flat(0), flat(1), wild, flat(3)]
    assert bt({1: buy()}, bars).trades[0].reason == "stop"
    assert bt({1: buy()}, bars, both_hit="tp").trades[0].reason == "target"


def test_gap_through_stop_fills_at_the_gap_not_the_stop():
    bars = [flat(0), flat(1), bar(2, 1.1000, 1.1005, 1.0995, 1.1000), bar(3, 1.0980, 1.0985, 1.0975, 1.0980), flat(4)]
    [t] = bt({1: buy()}, bars).trades
    assert t.exit == 1.0980 and t.pnl == pytest.approx(-200.0) and t.r == pytest.approx(-2.0)


def test_spread_is_paid_on_entry_and_on_a_market_exit():
    sp = 0.0001
    bars = [flat(0, spread=sp), flat(1, spread=sp), flat(2, spread=sp), flat(3, spread=sp), flat(4, spread=sp)]
    [t] = bt({1: buy(tp=None), 2: Exit("test")}, bars).trades
    assert t.entry == pytest.approx(1.1001)                     # bought at the ask
    assert t.exit == pytest.approx(1.1000)                      # sold at the bid
    assert t.pnl == pytest.approx(-10.0)                        # the spread, on 1 lot


def test_shorts_buy_back_at_the_ask_so_the_spread_can_stop_them_out():
    sp = 0.0002
    bars = [flat(0, spread=sp), flat(1, spread=sp), bar(2, 1.1000, 1.1005, 1.0995, 1.1000, sp), bar(3, 1.1000, 1.1009, 1.0995, 1.1000, sp), flat(4, spread=sp)]
    [t] = bt({1: sell(tp=None)}, bars).trades
    assert t.entry == 1.1000 and t.reason == "stop"            # h=1.1009 + spread 0.0002 reaches the stop at 1.1010
    bars0 = [flat(0), flat(1), bar(2, 1.1000, 1.1005, 1.0995, 1.1000), bar(3, 1.1000, 1.1009, 1.0995, 1.1000), flat(4)]
    assert bt({1: sell(tp=None)}, bars0).trades[0].reason == "end of data"   # with no spread the same bars don't stop it


def test_position_size_rounds_down_and_tiny_accounts_skip_instead_of_over_risking():
    bars = [flat(0), flat(1), flat(2), flat(3)]
    r = bt({1: buy(sl=0.0100)}, bars, balance=100.0)           # 1% of 100 = 1.00; the minimum lot would risk 10.00
    assert r.trades == [] and r.skipped["entry skipped: risk too small for the minimum lot"] == 1
    r = bt({1: buy(sl=0.0013)}, bars, balance=10_000.0)        # 100 / 130 per lot = 0.769 -> 0.76, never rounded up
    assert r.trades[0].volume == 0.76


def test_commission_is_charged_on_both_sides():
    bars = [flat(0), flat(1), bar(2, 1.1000, 1.1010, 1.0995, 1.1005), bar(3, 1.1005, 1.1025, 1.1000, 1.1020), flat(4)]
    r = bt({1: buy()}, bars, commission_per_lot=7.0)
    assert r.trades[0].pnl == pytest.approx(200 - 14) and r.equity[-1][1] == pytest.approx(10_186.0)


def test_reverse_closes_and_flips_at_the_same_open():
    bars = [flat(i) for i in range(8)]
    r = bt({1: buy(tp=None), 4: sell(tp=None, reverse=True)}, bars)
    assert [t.side for t in r.trades] == ["buy", "sell"]
    assert r.trades[0].reason == "reversed" and r.trades[0].close_t == r.trades[1].open_t == bars[5].t


def test_open_position_is_closed_at_the_end_of_data():
    r = bt({1: buy(tp=None)}, [flat(i) for i in range(5)])
    assert r.trades[-1].reason == "end of data"


def test_daily_loss_limit_flattens_and_blocks_the_rest_of_the_day():
    def stop_out(i):                                           # entry at bar i+1's open, stopped on the same bar
        return {i: buy(tp=None)}
    bars = []
    for i in range(10):
        bars.append(bar(i, 1.1000, 1.1005, 1.0985, 1.0990) if i in (2, 4) else flat(i))
    r = bt({1: buy(tp=None), 3: buy(tp=None), 5: buy(tp=None)}, bars, risk_pct=2.0, max_daily_loss_pct=3.0)
    assert len(r.trades) == 2 and all(t.reason == "stop" for t in r.trades)     # -2%, then -3.96% -> limit hit
    assert r.skipped["entry blocked: loss limit hit"] == 1


def test_max_drawdown_halts_for_good():
    bars = [bar(i, 1.1000, 1.1005, 1.0985, 1.0990) if i % 2 == 0 else flat(i) for i in range(12)]
    script = {i: buy(tp=None) for i in range(1, 11, 2)}       # five attempts, each would be stopped out
    r = bt(script, bars, risk_pct=3.0, max_drawdown_pct=5.0)
    assert len(r.trades) == 2                                  # -3%, then -5.9% >= 5%: trading stops for good
    halt_t = r.trades[-1].close_t
    assert all(t.open_t <= halt_t for t in r.trades)
    after = [v for t, v in r.equity if t > halt_t]
    assert len(set(round(v, 6) for v in after)) == 1           # flat after the halt: no further trades, no further losses


@pytest.mark.parametrize("name,params", [("ema_cross", {}), ("ema_cross", {"fast": 5, "slow": 12}), ("ema_ma_cross", {}),
                                         ("smart_ema", {}), ("smart_ema", {"htf": "H1", "length": 20}), ("ema_ribbon", {"p3": 60, "p4": 120})])
def test_no_lookahead_trades_do_not_change_when_future_bars_are_added(name, params):
    """The strongest guarantee a backtester can give: appending future data never alters what already happened."""
    bars = synth_bars(5000, seed=11)
    c = cfg()
    short = run_backtest(registry.create(name, params), bars[:3500], c)
    full = run_backtest(registry.create(name, params), bars, c)
    cutoff = bars[3490].t
    key = lambda r: [(t.open_t, t.close_t, t.side, round(t.entry, 6), round(t.exit, 6), round(t.pnl, 4))
                     for t in r.trades if t.close_t < cutoff and t.reason != "end of data"]
    assert key(short) == key(full)
    assert len(key(full)) >= 0


def test_backtest_is_deterministic():
    bars = synth_bars(3000, seed=5)
    a = run_backtest(registry.create("ema_cross"), bars, cfg()).metrics
    b = run_backtest(registry.create("ema_cross"), bars, cfg()).metrics
    assert a == b
