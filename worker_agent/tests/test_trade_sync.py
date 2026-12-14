"""Unit tests for trade_sync against a fake MT5. Run: python -m pytest worker_agent/tests/test_trade_sync.py"""
import os, sys
from datetime import datetime, timezone
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from trade_sync import MAGIC, TradeSync, ServerClock

UTC0 = 1_762_250_000  # an arbitrary "now" (epoch seconds)
OFFSET = 3 * 3600     # broker runs on UTC+3


class FakeMT5:
    DEAL_ENTRY_IN, DEAL_ENTRY_OUT, DEAL_ENTRY_INOUT, DEAL_ENTRY_OUT_BY = 0, 1, 2, 3
    DEAL_TYPE_BUY, DEAL_TYPE_SELL, DEAL_TYPE_BALANCE = 0, 1, 2
    POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1

    def __init__(self):
        self.deals, self.positions, self.wall = [], [], UTC0
        self.tick_server_time = UTC0 + OFFSET

    def symbol_select(self, s, on): return True
    def symbol_info_tick(self, s): return NS(time=self.tick_server_time)
    def positions_get(self): return tuple(self.positions)
    def history_deals_get(self, a=None, b=None, position=None):
        return tuple(d for d in self.deals if d.position_id == position) if position else tuple(self.deals)


def deal(ticket, pid, entry, typ, vol, price, t, profit=0.0, comm=0.0, swap=0.0, magic=MAGIC):
    return NS(ticket=ticket, position_id=pid, entry=entry, type=typ, volume=vol, price=price, time=t + OFFSET,
              profit=profit, commission=comm, swap=swap, fee=0.0, magic=magic, symbol="EURUSD")


def make():
    m = FakeMT5()
    ts = TradeSync(m, interval=0)
    ts.clock.sample(m, ["EURUSD"], UTC0 - 30)      # first look: remembered, not trusted
    m.tick_server_time += 30                       # quote advanced: market is live
    return m, ts


def poll(ts, m):
    return ts.poll(wall=m.wall, now=datetime.fromtimestamp(m.wall, timezone.utc).replace(tzinfo=None))


def test_server_clock_needs_a_live_quote_and_rounds_to_15_minutes():
    m = FakeMT5(); c = ServerClock()
    c.sample(m, ["EURUSD"], UTC0)                  # first sample: nothing yet
    assert c.offset is None
    c.sample(m, ["EURUSD"], UTC0)                  # tick did not advance: stale/market closed
    assert c.offset is None
    m.tick_server_time += 20
    c.sample(m, ["EURUSD"], UTC0 + 20 + 7)         # 7s of network/clock skew still rounds to +3h
    assert c.offset == OFFSET
    m2 = FakeMT5(); c2 = ServerClock()
    c2.sample(m2, ["EURUSD"], UTC0); m2.tick_server_time += 20
    c2.sample(m2, ["EURUSD"], UTC0 + 20 - 400)     # skew of ~6 min can't be a real timezone: rejected
    assert c2.offset is None


def test_nothing_is_reported_until_the_clock_is_known():
    m = FakeMT5(); ts = TradeSync(m, interval=0)
    assert poll(ts, m) is None


def test_closed_trade_times_pnl_and_open_snapshot():
    m, ts = make()
    m.deals = [deal(1, 100, 0, 0, 0.10, 1.0800, UTC0 - 7200, comm=-0.7),
               deal(2, 100, 1, 1, 0.10, 1.0850, UTC0 - 3600, profit=50.0, swap=-0.2)]
    m.positions = [NS(ticket=200, symbol="XAUUSD", type=1, volume=0.02, time=UTC0 - 600 + OFFSET, price_open=2400.0,
                      sl=2410.0, tp=0.0, profit=-3.0, swap=-0.1, magic=MAGIC),
                   NS(ticket=300, symbol="EURUSD", type=0, volume=1.0, time=UTC0 + OFFSET, price_open=1.0, sl=0, tp=0,
                      profit=999, swap=0, magic=12345)]    # someone else's position: excluded
    rep = poll(ts, m)
    assert rep["reconcile"] is True
    t = rep["closed"][0]
    assert t["position_id"] == "100" and t["side"] == "buy" and t["volume"] == 0.10
    assert abs(t["profit"] - (50.0 - 0.7 - 0.2)) < 1e-9                       # profit + commission + swap
    assert t["open_time"].startswith(datetime.fromtimestamp(UTC0 - 7200, timezone.utc).isoformat()[:19])  # broker offset removed
    assert [o["position_id"] for o in rep["open"]] == ["200"]
    assert rep["open"][0]["side"] == "sell" and rep["open"][0]["sl"] == 2410.0 and rep["open"][0]["tp"] is None
    assert poll(ts, m)["closed"] == [] and poll(ts, m)["reconcile"] is False  # already emitted; only the first is a full picture


def test_partial_close_stays_open_until_the_rest_closes():
    m, ts = make()
    m.deals = [deal(1, 7, 0, 0, 0.20, 1.0800, UTC0 - 5000),
               deal(2, 7, 1, 1, 0.10, 1.0820, UTC0 - 4000, profit=20.0)]
    assert poll(ts, m)["closed"] == []                                         # half closed: not a closed trade
    m.deals.append(deal(3, 7, 1, 1, 0.10, 1.0840, UTC0 - 100, profit=40.0))
    rep = poll(ts, m)
    assert len(rep["closed"]) == 1 and rep["closed"][0]["volume"] == 0.20 and rep["closed"][0]["profit"] == 60.0
    assert abs(rep["closed"][0]["close_price"] - 1.0830) < 1e-9                # volume-weighted exit


def test_manual_and_other_ea_trades_are_ignored_but_deposits_are_kept():
    m, ts = make()
    m.deals = [deal(1, 50, 0, 0, 0.1, 1.0, UTC0 - 900, magic=0), deal(2, 50, 1, 1, 0.1, 1.1, UTC0 - 800, profit=10, magic=0),
               deal(3, 0, 0, 2, 0, 0, UTC0 - 700, profit=500.0)]               # type 2 = balance operation
    rep = poll(ts, m)
    assert rep["closed"] == []
    assert rep["cashflows"] == [{"ticket": "3", "time": datetime.fromtimestamp(UTC0 - 700, timezone.utc).isoformat(), "amount": 500.0}]
    assert poll(ts, m)["cashflows"] == []                                      # not repeated


def test_flush_forces_an_immediate_final_report():
    m, ts = make()
    ts._interval = 9999
    ts.interval = 9999
    poll(ts, m)
    m.deals = [deal(1, 9, 0, 0, 0.1, 1.0, UTC0 - 30), deal(2, 9, 1, 1, 0.1, 1.01, UTC0 - 5, profit=10)]
    assert ts.poll(wall=m.wall) is None                                        # throttled
    rep = ts.flush()
    assert rep and len(rep["closed"]) == 1


def test_agent_trade_buffer_redelivers_until_acknowledged():
    from agent import TradeBuffer
    b = TradeBuffer("a" * 32)
    assert b.report() is None
    b.merge({"open": [], "closed": [{"position_id": "1"}, {"position_id": "2"}], "cashflows": [{"ticket": "9"}], "reconcile": True})
    rep = b.report()
    assert rep["reconcile"] is True and len(rep["closed"]) == 2
    assert len(b.report()["closed"]) == 2                                      # not acked yet (sync failed): still there
    b.ack(rep)
    assert b.report()["closed"] == [] and b.report()["reconcile"] is False
    b.merge({"open": [], "closed": [{"position_id": str(i)} for i in range(600)]})
    big = b.report()
    assert len(big["closed"]) == 500 and big["reconcile"] is False             # backlog: never claim a full picture
