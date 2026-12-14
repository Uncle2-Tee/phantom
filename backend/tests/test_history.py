import os, sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import history
from app.db import SessionLocal
from app.main import app
from app.models import BotInstance, CashFlow, EquityPoint, MT5Account, Trade, User, utcnow

ADMIN = {"X-Admin-Key": "admin-key-for-tests"}
PW = "correct-horse-battery"
T0 = "2026-11-01T10:00:00+00:00"


def trade(pid, side="buy", profit=None, closed=False, **kw):
    t = {"position_id": str(pid), "symbol": "EURUSD", "side": side, "volume": 0.1, "open_time": T0, "open_price": 1.08}
    if closed:
        t.update(close_time="2026-11-01T12:00:00+00:00", close_price=1.09, profit=profit)
    t.update(kw)
    return t


class Env:
    """A user, an active account with a running bot, and the worker that runs it."""
    def __init__(self, c, email):
        c.post("/auth/register", json={"email": email, "password": PW})
        tok = c.post("/auth/login", json={"email": email, "password": PW}).json()["access_token"]
        self.H = {"Authorization": f"Bearer {tok}"}
        self.c = c
        w = c.post("/internal/admin/workers", headers=ADMIN, json={"name": "h-" + email.split("@")[0]}).json()
        self.W = {"Authorization": f"Bearer {w['token']}"}
        self.worker_id = w["worker_id"]
        self.c.post("/internal/agent/sync", headers=self.W, json={"capacity": 8})

        async def mk():
            async with SessionLocal() as s:
                u = await s.scalar(select(User).where(User.email == email))
                a = MT5Account(user_id=u.id, provider="local", login="5555", server="S", status="active")
                s.add(a); await s.flush()
                s.add(BotInstance(account_id=a.id, status="running", worker_id=self.worker_id))
                await s.commit(); return a.id
        self.acct = c.portal.call(mk)

    def report(self, **rep):
        body = {"capacity": 8, "trades": [{"account_id": self.acct, **rep}]}
        return self.c.post("/internal/agent/sync", headers=self.W, json=body)

    def get(self, path, **params):
        return self.c.get(f"/accounts/{self.acct}{path}", headers=self.H, params=params)


def test_dietz_and_drawdown_maths():
    t0, t1 = datetime(2026, 1, 1), datetime(2026, 1, 3)
    mid = datetime(2026, 1, 2)
    # 1000 -> 1600 with a 500 deposit halfway: profit is 100, not 600
    assert abs(history.dietz_return(1000, 1600, [(mid, 500)], t0, t1) - 8.0) < 1e-9
    assert history.dietz_return(1000, 1100, [], t0, t1) == 10.0
    assert history.dietz_return(0, 0, [], t0, t1) is None
    assert history.max_drawdown_pct([100, 120, 90, 130]) == 25.0
    assert history.max_drawdown_pct([100, 101, 102]) == 0.0


def test_equity_throttle():
    with TestClient(app) as c:
        env = Env(c, "h1@example.com")
        async def run():
            async def rec(eq):
                async with SessionLocal() as s:
                    await history.maybe_record_equity(s, env.acct, eq, eq); await s.commit()
            async def count():
                async with SessionLocal() as s:
                    return len((await s.scalars(select(EquityPoint).where(EquityPoint.account_id == env.acct))).all())
            async def age(sec):
                async with SessionLocal() as s:
                    p = await s.scalar(select(EquityPoint).where(EquityPoint.account_id == env.acct).order_by(EquityPoint.ts.desc()))
                    p.ts = utcnow() - timedelta(seconds=sec); await s.commit()
            await rec(1000.0); await rec(1000.0); await rec(1010.0)
            a = await count()                                    # all inside 30s: one point
            await age(40); await rec(1000.1)
            b = await count()                                    # 40s old but tiny move: still skipped
            await rec(1010.0)
            c_ = await count()                                   # 40s old and 1% move: recorded
            await age(310); await rec(1010.0)
            d = await count()                                    # 5 min old, flat: heartbeat point
            await rec(float("nan"))
            e = await count()                                    # junk never stored
            return a, b, c_, d, e
        assert c.portal.call(run) == (1, 1, 2, 3, 3)


def test_trade_lifecycle_idempotency_and_authority():
    with TestClient(app) as c:
        env = Env(c, "h2@example.com")
        other = Env(c, "h2b@example.com")

        assert env.report(open=[trade(1, sl=1.07, tp=1.10, profit=3.5)], closed=[]).status_code == 200
        items = env.get("/trades", status="open").json()["items"]
        assert len(items) == 1 and items[0]["sl"] == 1.07 and items[0]["status"] == "open"

        # closes: closed report has no sl/tp, which must not erase what we knew
        env.report(open=[], closed=[trade(1, closed=True, profit=12.4, commission=-0.7)])
        assert env.get("/trades", status="open").json()["items"] == []
        closed = env.get("/trades", status="closed").json()["items"]
        assert len(closed) == 1 and closed[0]["profit"] == 12.4 and closed[0]["sl"] == 1.07 and closed[0]["tp"] == 1.10

        # re-delivery and a stale open-snapshot can neither duplicate nor reopen
        env.report(open=[], closed=[trade(1, closed=True, profit=12.4)])
        env.report(open=[trade(1)], closed=[])
        assert len(env.get("/trades", status="closed").json()["items"]) == 1
        assert env.get("/trades", status="open").json()["items"] == []

        # a different worker cannot write history for an account it doesn't run
        r = c.post("/internal/agent/sync", headers=other.W,
                   json={"capacity": 8, "trades": [{"account_id": env.acct, "open": [], "closed": [trade(99, closed=True, profit=1000)]}]})
        assert r.status_code == 200
        assert len(env.get("/trades", status="closed").json()["items"]) == 1

        # ...and owners only see their own
        assert c.get(f"/accounts/{env.acct}/trades", headers=other.H).status_code == 404
        assert c.get(f"/accounts/{env.acct}/equity", headers=other.H).status_code == 404

        # malformed worker input is rejected, not stored
        assert env.report(open=[trade(5, side="sideways")], closed=[]).status_code == 422
        assert env.report(open=[trade("abc")], closed=[]).status_code == 422


def test_reconcile_closes_positions_that_vanished():
    with TestClient(app) as c:
        env = Env(c, "h3@example.com")
        env.report(open=[trade(1), trade(2)], closed=[])
        env.report(open=[trade(2)], closed=[], reconcile=False)             # not a full window: leave 1 alone
        assert {t["position_id"] for t in env.get("/trades", status="open").json()["items"]} == {"1", "2"}
        env.report(open=[trade(2)], closed=[], reconcile=True)              # full window: 1 must have closed
        assert [t["position_id"] for t in env.get("/trades", status="open").json()["items"]] == ["2"]


def test_stats_and_pagination():
    with TestClient(app) as c:
        env = Env(c, "h4@example.com")
        now_dt = utcnow()
        now = now_dt.isoformat() + "+00:00"
        opened = (now_dt - timedelta(hours=2)).isoformat() + "+00:00"
        mk = lambda i, p: trade(i, closed=True, profit=p, close_time=now, open_time=opened)
        env.report(open=[], closed=[mk(1, 10.0), mk(2, 20.0), mk(3, -5.0)])
        s = env.get("/stats", range="30d").json()
        assert s["trades"] == 3 and s["wins"] == 2 and s["win_rate_pct"] == 66.7
        assert s["net_profit"] == 25.0 and s["profit_factor"] == 6.0
        assert s["best"] == 20.0 and s["worst"] == -5.0 and s["avg_hold_seconds"] == 7200
        assert env.get("/stats", range="1d").json()["trades"] == 3

        env.report(open=[], closed=[mk(i, 1.0) for i in range(10, 17)])
        p1 = env.get("/trades", status="closed", limit=4).json()
        p2 = env.get("/trades", status="closed", limit=4, offset=4).json()
        assert len(p1["items"]) == 4 and p1["has_more"] and len(p2["items"]) == 4 and p2["has_more"] is True
        assert env.get("/trades", status="closed", limit=4, offset=8).json()["has_more"] is False
        assert env.get("/stats", range="bogus").status_code == 422

        # no losing trades yet: profit factor is "undefined", not infinity or zero
        env2 = Env(c, "h4b@example.com")
        env2.report(open=[], closed=[mk(1, 5.0)])
        assert env2.get("/stats").json()["profit_factor"] is None


def test_equity_curve_deposit_is_not_profit_and_withdrawal_is_not_drawdown():
    with TestClient(app) as c:
        env = Env(c, "h5@example.com")
        base = utcnow() - timedelta(hours=10)

        async def seed():
            async with SessionLocal() as s:
                # +10 from trading, a 500 deposit, +10 more from trading, then a 200 withdrawal
                for h, eq in [(0, 1000), (2, 1010), (4, 1510), (6, 1520), (8, 1320), (9, 1330)]:
                    s.add(EquityPoint(account_id=env.acct, ts=base + timedelta(hours=h), equity=eq, balance=eq))
                s.add(CashFlow(account_id=env.acct, ticket="1", time=base + timedelta(hours=3), amount=500))
                s.add(CashFlow(account_id=env.acct, ticket="2", time=base + timedelta(hours=7), amount=-200))
                await s.commit()
        c.portal.call(seed)

        r = env.get("/equity", range="1d").json()
        sm = r["summary"]
        assert sm["start_equity"] == 1000 and sm["end_equity"] == 1330
        assert sm["net_cashflow"] == 300 and sm["profit"] == 30.0          # 330 raw change, 300 of it was cash in/out
        assert sm["max_drawdown_pct"] == 0.0                               # the 200 drop was a withdrawal, not a loss
        assert 2.0 < sm["return_pct"] < 3.5
        assert [p["equity"] for p in r["points"]][0] == 1000 and len(r["points"]) == 6
        assert len(sm["cashflows"]) == 2

        # a real loss is still a drawdown
        async def loss():
            async with SessionLocal() as s:
                s.add(EquityPoint(account_id=env.acct, ts=base + timedelta(hours=9, minutes=30), equity=1130, balance=1130))
                await s.commit()
        c.portal.call(loss)
        assert env.get("/equity", range="1d").json()["summary"]["max_drawdown_pct"] > 10

        # cash-flow reports are de-duplicated by ticket
        env.report(open=[], closed=[], cashflows=[{"ticket": "1", "time": T0, "amount": 500}, {"ticket": "9", "time": T0, "amount": 5}])
        async def n():
            async with SessionLocal() as s:
                return len((await s.scalars(select(CashFlow).where(CashFlow.account_id == env.acct))).all())
        assert c.portal.call(n) == 3


def test_downsample_keeps_shape_and_endpoints():
    class P:
        def __init__(self, i): self.ts = datetime(2026, 1, 1) + timedelta(minutes=5 * i); self.equity = i
    rows = [P(i) for i in range(3000)]
    out = history.downsample(rows)
    assert len(out) <= history.TARGET_POINTS + 2
    assert out[0] is rows[0] and out[-1] is rows[-1]
    assert [p.equity for p in out] == sorted(p.equity for p in out)
    short = rows[:50]
    assert history.downsample(short) is short


def test_empty_history_and_account_deletion_cleans_up():
    with TestClient(app) as c:
        env = Env(c, "h6@example.com")
        assert env.get("/equity").json() == {"range": "7d", "points": [], "summary": None}
        assert env.get("/stats").json()["trades"] == 0
        env.report(open=[trade(1)], closed=[], cashflows=[{"ticket": "1", "time": T0, "amount": 5}])

        async def pts():
            async with SessionLocal() as s:
                s.add(EquityPoint(account_id=env.acct, ts=utcnow(), equity=1.0)); await s.commit()
        c.portal.call(pts)
        assert c.delete(f"/accounts/{env.acct}", headers=env.H).status_code == 204

        async def left():
            async with SessionLocal() as s:
                return [len((await s.scalars(select(m).where(m.account_id == env.acct))).all()) for m in (Trade, EquityPoint, CashFlow)]
        assert c.portal.call(left) == [0, 0, 0]
