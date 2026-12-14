import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.main import app
from app.models import AccountStrategy, MT5Account
from test_history import ADMIN, Env

BODY = {"strategy": "ema_cross", "symbol": "EURUSD", "timeframe": "M15", "params": {"fast": 12}, "risk_pct": 0.5}


def demo(c, env, is_demo=True):
    async def go():
        async with SessionLocal() as s:
            (await s.get(MT5Account, env.acct)).is_demo = is_demo
            await s.commit()
    c.portal.call(go)


def test_catalog_lists_every_strategy_with_provenance():
    with TestClient(app) as c:
        env = Env(c, "s1@example.com")
        r = c.get("/strategies", headers=env.H).json()
        names = {s["name"] for s in r["strategies"]}
        assert names == {"ema_cross", "ema_ma_cross", "smart_ema", "ema_ribbon", "calebs_analysis"}      # the old strategies are gone
        assert [m["key"] for m in r["modes"]] == ["manual", "auto"]
        assert r["max_risk_pct"] == 2.0 and "M15" in r["timeframes"]
        assert all(s["provenance"] and s["fidelity"] for s in r["strategies"])
        assert c.get("/strategies").status_code == 401


def test_set_get_clear_with_validation_and_a_live_account_guard():
    with TestClient(app) as c:
        env = Env(c, "s2@example.com")
        assert c.get(f"/accounts/{env.acct}/strategy", headers=env.H).json() is None

        # unknown mode of an account (not confirmed demo) must be deliberate
        r = c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json=BODY)
        assert r.status_code == 409 and r.json()["detail"] == "confirm_live_required"
        assert c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**BODY, "confirm_live": True}).status_code == 200

        demo(c, env)
        r = c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**BODY, "params": {"fast": 8, "rr": 3.0}})
        assert r.status_code == 200 and r.json()["params"]["fast"] == 8 and r.json()["params"]["sl_atr"] == 2.0   # defaults filled in
        assert r.json()["mode"] == "manual"
        assert c.get(f"/accounts/{env.acct}/strategy", headers=env.H).json()["strategy"] == "ema_cross"

        for bad, text in [({"strategy": "martingale"}, "unknown strategy"), ({"params": {"fast": 1}}, "between"),
                          ({"params": {"typo": 1}}, "unknown parameter"), ({"params": {"reverse": "yolo"}}, "true or false"), ({"strategy": None}, "strategy is required"), ({"mode": "yolo"}, "")]:
            r = c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**BODY, **bad})
            assert r.status_code == 422 and text in str(r.json()), (bad, r.text)
        for bad in ({"risk_pct": 5.0}, {"risk_pct": 0}, {"risk_pct": -1}, {"timeframe": "M2"}, {"symbol": "EUR USD;"}, {"symbol": "X"}):
            assert c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**BODY, **bad}).status_code == 422

        assert c.delete(f"/accounts/{env.acct}/strategy", headers=env.H).status_code == 204
        assert c.get(f"/accounts/{env.acct}/strategy", headers=env.H).json() is None


def test_other_users_cannot_see_or_change_a_strategy():
    with TestClient(app) as c:
        a, b = Env(c, "s3a@example.com"), Env(c, "s3b@example.com")
        demo(c, a)
        assert c.put(f"/accounts/{a.acct}/strategy", headers=a.H, json=BODY).status_code == 200
        for method in (c.get, c.delete):
            assert method(f"/accounts/{a.acct}/strategy", headers=b.H).status_code == 404
        assert c.put(f"/accounts/{a.acct}/strategy", headers=b.H, json=BODY).status_code == 404


def test_the_strategy_reaches_the_worker_with_the_start_credentials_and_only_then():
    with TestClient(app) as c:
        env = Env(c, "s4@example.com")
        demo(c, env)
        c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**BODY, "strategy": "ema_cross", "params": {"fast": 8}, "risk_pct": 1.0})

        async def setup():                                        # a real encrypted credential + a start command for this worker
            from app.crypto import encrypt_secret
            from app.models import Command, BotInstance
            async with SessionLocal() as s:
                a = await s.get(MT5Account, env.acct)
                a.enc_password = encrypt_secret("pw-123456", f"account:{a.id}")
                inst = await s.scalar(select(BotInstance).where(BotInstance.account_id == env.acct))
                inst.status = "starting"
                cmds = [Command(worker_id=env.worker_id, account_id=env.acct, type=t, status="delivered") for t in ("start", "validate")]
                s.add_all(cmds); await s.commit()
                return [x.id for x in cmds]
        start_id, validate_id = c.portal.call(setup)

        r = c.post(f"/internal/agent/commands/{start_id}/credentials", headers=env.W).json()
        assert r["password"] == "pw-123456"
        assert r["strategy"] == {"mode": "manual", "name": "ema_cross", "symbol": "EURUSD", "timeframe": "M15", "risk_pct": 1.0,
                                 "max_spread_points": 0.0, "params": {**r["strategy"]["params"], "fast": 8}}
        assert r["strategy"]["params"]["slow"] == 20
        assert c.post(f"/internal/agent/commands/{validate_id}/credentials", headers=env.W).json()["strategy"] is None   # validation never trades

        async def corrupt():                                      # a stale/invalid saved config must fail SAFE (no strategy), not trade oddly
            async with SessionLocal() as s:
                row = await s.get(AccountStrategy, env.acct)
                row.params = {"fast": 99999}
                from app.models import Command
                cmd = Command(worker_id=env.worker_id, account_id=env.acct, type="start", status="delivered")
                s.add(cmd); await s.commit(); return cmd.id
        assert c.post(f"/internal/agent/commands/{c.portal.call(corrupt)}/credentials", headers=env.W).json()["strategy"] is None


def test_deleting_an_account_removes_its_strategy():
    with TestClient(app) as c:
        env = Env(c, "s5@example.com")
        demo(c, env)
        c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json=BODY)
        assert c.delete(f"/accounts/{env.acct}", headers=env.H).status_code == 204

        async def left():
            async with SessionLocal() as s:
                return await s.get(AccountStrategy, env.acct)
        assert c.portal.call(left) is None


def test_auto_mode_needs_no_strategy_name_and_reaches_the_worker_as_auto():
    with TestClient(app) as c:
        env = Env(c, "s6@example.com")
        demo(c, env)
        auto = {"mode": "auto", "symbol": "EURUSD", "timeframe": "H1", "risk_pct": 0.5}
        r = c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json=auto)
        assert r.status_code == 200 and r.json()["mode"] == "auto" and r.json()["params"] == {}
        # any strategy/params the client sends in auto mode are ignored: the engine, not the client, chooses
        r = c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**auto, "strategy": "ema_ribbon", "params": {"nope": 1}})
        assert r.status_code == 200 and r.json()["strategy"] == "auto" and r.json()["params"] == {}

        async def setup():
            from app.crypto import encrypt_secret
            from app.models import Command
            async with SessionLocal() as s:
                a = await s.get(MT5Account, env.acct)
                a.enc_password = encrypt_secret("pw-123456", f"account:{a.id}")
                cmd = Command(worker_id=env.worker_id, account_id=env.acct, type="start", status="delivered")
                s.add(cmd); await s.commit()
                return cmd.id
        cfg = c.post(f"/internal/agent/commands/{c.portal.call(setup)}/credentials", headers=env.W).json()["strategy"]
        assert cfg["mode"] == "auto" and cfg["name"] == "auto" and cfg["params"] == {} and cfg["timeframe"] == "H1"

        # switching back to manual works and the risk ceiling still applies in auto mode
        assert c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json=BODY).json()["mode"] == "manual"
        assert c.put(f"/accounts/{env.acct}/strategy", headers=env.H, json={**auto, "risk_pct": 5.0}).status_code == 422
