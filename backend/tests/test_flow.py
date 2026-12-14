import base64, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

_tmp = tempfile.mkdtemp()
os.environ.update({
    "APP_ROLE": "all", "ENV": "dev",
    "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/t.db",
    "JWT_SECRET": "x" * 40,
    "DATA_ENC_KEY": base64.b64encode(os.urandom(32)).decode(),
    "LOCAL_KMS_MASTER_KEY": base64.b64encode(os.urandom(32)).decode(),
    "ADMIN_API_KEY": "admin-key-for-tests",
    "REQUIRE_2FA_FOR_ACCOUNTS": "false", "ENFORCE_SUBSCRIPTION": "false",
    "RATE_LIMIT_ENABLED": "false",
})

import pyotp
from fastapi.testclient import TestClient
from app.main import app

ADMIN = {"X-Admin-Key": "admin-key-for-tests"}
PW = "Sup3r-secret-broker-pw"


def agent_sync(c, token, states=None, results=None):
    r = c.post("/internal/agent/sync", headers={"Authorization": f"Bearer {token}"},
               json={"capacity": 8, "states": states or [], "results": results or []})
    assert r.status_code == 200, r.text
    return r.json()


def claim(c, token, cmd_id):
    return c.post(f"/internal/agent/commands/{cmd_id}/credentials",
                  headers={"Authorization": f"Bearer {token}"})


def retire_other_workers(c, keep: list[str]):
    """Workers created by other tests may still look online; they must not receive this test's commands."""
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import Worker

    async def go():
        async with SessionLocal() as s:
            for w in (await s.scalars(select(Worker).where(Worker.name.notin_(keep)))).all():
                w.enabled = False
            await s.commit()
    c.portal.call(go)


def test_full_flow():
    with TestClient(app) as c:
        # --- worker + user
        wk = c.post("/internal/admin/workers", headers=ADMIN, json={"name": "vps-1", "capacity": 8}).json()
        retire_other_workers(c, ["vps-1"])
        tok = wk["token"]
        assert c.post("/internal/agent/sync", json={"capacity": 8}).status_code == 401
        assert c.post("/internal/agent/sync", headers={"Authorization": "Bearer bad.token"},
                      json={"capacity": 8}).status_code == 401
        agent_sync(c, tok)  # come online

        assert c.post("/auth/register", json={"email": "A@Example.com", "password": "short"}).status_code == 422
        r = c.post("/auth/register", json={"email": "A@Example.com", "password": "correct-horse-battery"})
        assert r.status_code == 201
        r = c.post("/auth/login", json={"email": "a@example.com", "password": "correct-horse-battery"})
        assert r.status_code == 200
        H = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # --- validation errors must not echo the password
        r = c.post("/accounts", headers=H, json={"login": "abc", "server": "X", "password": "pw-LEAKCHECK"})
        assert r.status_code == 422 and "pw-LEAKCHECK" not in r.text

        # --- create local account: pending, no password in response
        r = c.post("/accounts", headers=H, json={"provider": "local", "login": "12345678",
                                                 "server": "Exness-MT5Real19", "password": PW})
        assert r.status_code == 201, r.text
        assert PW not in r.text and "password" not in r.json()
        acct = r.json()
        assert acct["status"] == "pending"

        # --- another user can't see it
        c.post("/auth/register", json={"email": "b@example.com", "password": "correct-horse-battery"})
        tb = c.post("/auth/login", json={"email": "b@example.com", "password": "correct-horse-battery"}).json()["access_token"]
        assert c.get(f"/accounts/{acct['id']}", headers={"Authorization": f"Bearer {tb}"}).status_code == 404

        # --- agent: validate command, single-use credential claim
        cmds = agent_sync(c, tok)["commands"]
        assert [x["type"] for x in cmds] == ["validate"]
        cred = claim(c, tok, cmds[0]["id"])
        assert cred.status_code == 200 and cred.json()["password"] == PW
        assert cred.headers["cache-control"] == "no-store"
        assert claim(c, tok, cmds[0]["id"]).status_code == 409           # single use
        agent_sync(c, tok, results=[{"command_id": cmds[0]["id"], "ok": True, "info": {"trade_mode": 0}}])
        a = c.get(f"/accounts/{acct['id']}", headers=H).json()
        assert a["status"] == "active" and a["is_demo"] is True

        # --- start -> agent starts -> running
        assert c.post(f"/bot/{acct['id']}/start", headers=H).status_code == 202
        cmds = agent_sync(c, tok)["commands"]
        assert [x["type"] for x in cmds] == ["start"]
        assert claim(c, tok, cmds[0]["id"]).status_code == 200
        agent_sync(c, tok, results=[{"command_id": cmds[0]["id"], "ok": True}],
                   states=[{"account_id": acct["id"], "state": "running", "balance": 1000, "equity": 1004.5, "open_positions": 1}])
        st = c.get(f"/bot/{acct['id']}/status", headers=H).json()
        assert st["status"] == "running" and st["equity"] == 1004.5

        # --- stop -> agent confirms -> stopped
        assert c.post(f"/bot/{acct['id']}/stop", headers=H, params={"close_all": "true"}).status_code == 202
        cmds = agent_sync(c, tok, states=[{"account_id": acct["id"], "state": "running"}])["commands"]
        assert [x["type"] for x in cmds] == ["close_all", "stop"]
        agent_sync(c, tok, states=[{"account_id": acct["id"], "state": "stopped"}])
        assert c.get(f"/bot/{acct['id']}/status", headers=H).json()["status"] == "stopped"

        # --- global kill switch blocks starts
        c.post("/internal/admin/global-pause", headers=ADMIN, json={"enabled": True})
        assert c.post(f"/bot/{acct['id']}/start", headers=H).status_code == 503
        assert agent_sync(c, tok)["global_pause"] is True
        c.post("/internal/admin/global-pause", headers=ADMIN, json={"enabled": False})

        # --- delete wipes
        assert c.delete(f"/accounts/{acct['id']}", headers=H).status_code == 204
        assert c.get("/accounts", headers=H).json() == []


def test_refresh_rotation_and_2fa():
    with TestClient(app) as c:
        c.post("/auth/register", json={"email": "r@example.com", "password": "correct-horse-battery"})
        c.post("/auth/login", json={"email": "r@example.com", "password": "correct-horse-battery"})
        old = c.cookies.get("refresh_token")
        assert c.post("/auth/refresh").status_code == 200
        new = c.cookies.get("refresh_token")
        assert new != old
        c.cookies.set("refresh_token", old, path="/auth")        # replay the rotated token
        assert c.post("/auth/refresh").status_code == 401
        c.cookies.set("refresh_token", new, path="/auth")        # reuse detection killed the family
        assert c.post("/auth/refresh").status_code == 401

        # 2FA
        tok = c.post("/auth/login", json={"email": "r@example.com", "password": "correct-horse-battery"}).json()["access_token"]
        H = {"Authorization": f"Bearer {tok}"}
        secret = c.post("/auth/2fa/setup", headers=H).json()["secret"]
        assert c.post("/auth/2fa/enable", headers=H, json={"code": "000000"}).status_code == 400
        assert c.post("/auth/2fa/enable", headers=H, json={"code": pyotp.TOTP(secret).now()}).status_code == 204
        r = c.post("/auth/login", json={"email": "r@example.com", "password": "correct-horse-battery"})
        assert r.status_code == 401 and r.json()["detail"] == "totp_required"
        r = c.post("/auth/login", json={"email": "r@example.com", "password": "correct-horse-battery",
                                        "totp_code": pyotp.TOTP(secret).now()})
        assert r.status_code == 200


def test_failover_reassigns_to_healthy_worker():
    from datetime import timedelta
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import BotInstance, Worker, utcnow
    from app.orchestrator import monitor_once

    with TestClient(app) as c:
        w1 = c.post("/internal/admin/workers", headers=ADMIN, json={"name": "fo-1"}).json()
        w2 = c.post("/internal/admin/workers", headers=ADMIN, json={"name": "fo-2"}).json()
        agent_sync(c, w1["token"]); agent_sync(c, w2["token"])

        async def retire_others():  # workers left over from other tests must not receive our commands
            async with SessionLocal() as s:
                for w in (await s.scalars(select(Worker).where(Worker.name.notin_(["fo-1", "fo-2"])))).all():
                    w.enabled = False
                await s.commit()
        c.portal.call(retire_others)
        c.post("/auth/register", json={"email": "f@example.com", "password": "correct-horse-battery"})
        H = {"Authorization": "Bearer " + c.post("/auth/login", json={"email": "f@example.com", "password": "correct-horse-battery"}).json()["access_token"]}
        acct = c.post("/accounts", headers=H, json={"login": "87654321", "server": "Exness-MT5Real19", "password": PW}).json()

        # whichever worker got the validate command completes it
        for tk in (w1["token"], w2["token"]):
            for cmd in agent_sync(c, tk)["commands"]:
                claim(c, tk, cmd["id"])
                agent_sync(c, tk, results=[{"command_id": cmd["id"], "ok": True, "info": {"trade_mode": 0}}])
        r = c.post(f"/bot/{acct['id']}/start", headers=H)
        assert r.status_code == 202, (r.status_code, r.text, c.get(f"/accounts/{acct['id']}", headers=H).json())

        async def kill_owner_and_monitor():
            async with SessionLocal() as s:
                inst = await s.scalar(select(BotInstance).where(BotInstance.account_id == acct["id"]))
                owner = await s.get(Worker, inst.worker_id)
                owner.last_seen = utcnow() - timedelta(minutes=5)   # owner stops heartbeating
                await s.commit()
                old = owner.id
            async with SessionLocal() as s:
                await monitor_once(s)
            async with SessionLocal() as s:
                inst = await s.scalar(select(BotInstance).where(BotInstance.account_id == acct["id"]))
                return old, inst.worker_id, inst.status, inst.restart_count

        old, new, status, restarts = c.portal.call(kill_owner_and_monitor)
        assert new != old and status == "starting" and restarts == 1
