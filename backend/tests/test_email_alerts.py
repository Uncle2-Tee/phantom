import os, re, sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import mail, notify, telegram
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import (BotInstance, EmailToken, MT5Account, Notification, TelegramAccount, TelegramLinkCode, User,
                        utcnow)
from test_history import Env

PW = "correct-horse-battery"
NEWPW = "an-entirely-new-passphrase"
SECRET = {"x-telegram-bot-api-secret-token": "tg_secret_for_tests"}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "notify_interval_seconds", 3600)  # background loop idle: tests drive delivery explicitly
    monkeypatch.setattr(s, "require_email_verification", True)
    mail.SENT.clear()
    sent_tg: list[tuple[str, str]] = []

    async def fake_send(chat_id, text):
        sent_tg.append((chat_id, text))
    monkeypatch.setattr(telegram, "send_message", fake_send)
    return sent_tg


@pytest.fixture
def tg(isolate):
    return isolate


def run(c, fn, *a):
    return c.portal.call(fn, *a)


async def _deliver():
    async with SessionLocal() as s:
        return await notify.deliver_due(s)


def deliver(c):
    return run(c, _deliver)


def token_from(text: str) -> str:
    return re.search(r"token=([A-Za-z0-9_\-]+)", text).group(1)


def mails(to=None, subject=None):
    return [m for m in mail.SENT if (to is None or m["to"] == to) and (subject is None or subject in m["subject"])]


def register(c, email, verified=False):
    assert c.post("/auth/register", json={"email": email, "password": PW}).status_code == 201
    tok = c.post("/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    if verified:
        async def v():
            async with SessionLocal() as s:
                (await s.scalar(select(User).where(User.email == email))).email_verified = True; await s.commit()
        run(c, v)
    return {"Authorization": f"Bearer {tok}"}


def rows(c, email):
    async def q():
        async with SessionLocal() as s:
            u = await s.scalar(select(User).where(User.email == email))
            rs = (await s.scalars(select(Notification).where(Notification.user_id == u.id).order_by(Notification.created_at))).all()
            return [(r.channel, r.kind, r.status, r.attempts) for r in rs]
    return run(c, q)


# ------------------------------------------------------------------ email verification
def test_verification_flow_and_gates():
    with TestClient(app) as c:
        H = register(c, "v1@example.com")
        deliver(c)
        [m] = mails("v1@example.com", "Confirm your email")
        assert m["text"].count("https://app.example.com/verify-email?token=") == 1
        token = token_from(m["text"])

        # at rest: the link is not left in the outbox after sending
        async def payloads():
            async with SessionLocal() as s:
                return [(n.status, n.payload) for n in (await s.scalars(select(Notification).where(Notification.kind == "verify_email"))).all()]
        assert all(st == "sent" and p == "" for st, p in run(c, payloads))

        # unverified: can't connect an account or start a bot
        body = {"login": "12345678", "server": "Exness-MT5Real19", "password": "pw-abcdef"}
        r = c.post("/accounts", headers=H, json=body)
        assert r.status_code == 403 and r.json()["detail"] == "email_not_verified"
        assert c.post("/bot/" + "0" * 32 + "/start", headers=H).status_code == 403
        assert c.get("/auth/me", headers=H).json()["email_verified"] is False

        assert c.post("/auth/verify-email", json={"token": "x" * 43}).status_code == 400
        assert c.post("/auth/verify-email", json={"token": token}).status_code == 200
        assert c.post("/auth/verify-email", json={"token": token}).status_code == 400      # single use
        assert c.get("/auth/me", headers=H).json()["email_verified"] is True
        assert c.post("/accounts", headers=H, json=body).status_code in (201, 503)         # gate passed


def test_verification_token_expiry_resend_and_only_newest_link_works():
    with TestClient(app) as c:
        H = register(c, "v2@example.com")
        deliver(c)
        old = token_from(mails("v2@example.com")[0]["text"])

        assert c.post("/auth/resend-verification", headers=H).status_code == 200
        assert c.post("/auth/resend-verification", headers=H).status_code == 200
        assert c.post("/auth/resend-verification", headers=H).status_code == 429          # 3 per hour including signup
        deliver(c)
        newest = token_from(mails("v2@example.com")[-1]["text"])
        assert c.post("/auth/verify-email", json={"token": old}).status_code == 400       # superseded

        async def expire():
            async with SessionLocal() as s:
                for t in (await s.scalars(select(EmailToken).where(EmailToken.purpose == "verify", EmailToken.used_at.is_(None)))).all():
                    t.expires_at = utcnow() - timedelta(minutes=1)
                await s.commit()
        run(c, expire)
        assert c.post("/auth/verify-email", json={"token": newest}).status_code == 400    # expired

        H2 = register(c, "v2b@example.com", verified=True)
        assert c.post("/auth/resend-verification", headers=H2).json()["already_verified"] is True


# ------------------------------------------------------------------ password reset
def test_password_reset_end_to_end():
    with TestClient(app) as c:
        register(c, "p1@example.com", verified=True)
        old_refresh = c.cookies.get("refresh_token")

        # identical answer whether or not the account exists; nothing is sent for unknown addresses
        a = c.post("/auth/forgot-password", json={"email": "nobody@example.com"})
        b = c.post("/auth/forgot-password", json={"email": "p1@example.com"})
        assert a.status_code == b.status_code == 200 and a.json() == b.json()
        deliver(c)
        assert mails("nobody@example.com") == []
        [m] = mails("p1@example.com", "Reset your")
        token = token_from(m["text"])
        assert "expires in 30 minutes" in m["text"]

        assert c.post("/auth/reset-password", json={"token": token, "password": "short"}).status_code == 422
        assert c.post("/auth/reset-password", json={"token": "z" * 43, "password": NEWPW}).status_code == 400

        # lock the account first, then reset: lockout is cleared too
        for _ in range(5):
            c.post("/auth/login", json={"email": "p1@example.com", "password": "wrong-password-here"})
        assert c.post("/auth/login", json={"email": "p1@example.com", "password": PW}).status_code == 429

        assert c.post("/auth/reset-password", json={"token": token, "password": NEWPW}).status_code == 200
        assert c.post("/auth/reset-password", json={"token": token, "password": NEWPW + "x"}).status_code == 400  # single use
        assert c.post("/auth/login", json={"email": "p1@example.com", "password": NEWPW}).status_code == 200
        assert c.post("/auth/login", json={"email": "p1@example.com", "password": PW}).status_code == 401

        # sessions that existed before the reset are dead
        c.cookies.set("refresh_token", old_refresh, path="/auth")
        assert c.post("/auth/refresh").status_code == 401

        deliver(c)
        assert len(mails("p1@example.com", "password was changed")) == 1


def test_reset_verifies_email_expires_and_keeps_2fa():
    with TestClient(app) as c:
        H = register(c, "p2@example.com", verified=True)
        secret = c.post("/auth/2fa/setup", headers=H).json()["secret"]
        assert c.post("/auth/2fa/enable", headers=H, json={"code": pyotp.TOTP(secret).now()}).status_code == 204

        c.post("/auth/forgot-password", json={"email": "p2@example.com"}); deliver(c)
        token = token_from(mails("p2@example.com", "Reset")[0]["text"])
        assert c.post("/auth/reset-password", json={"token": token, "password": NEWPW}).status_code == 200
        # a reset must not become a 2FA bypass
        r = c.post("/auth/login", json={"email": "p2@example.com", "password": NEWPW})
        assert r.status_code == 401 and r.json()["detail"] == "totp_required"
        assert c.post("/auth/login", json={"email": "p2@example.com", "password": NEWPW, "totp_code": pyotp.TOTP(secret).now()}).status_code == 200

        # unverified user: receiving the reset email proves the inbox, so they become verified
        register(c, "p3@example.com")
        c.post("/auth/forgot-password", json={"email": "p3@example.com"}); deliver(c)
        t3 = token_from(mails("p3@example.com", "Reset")[0]["text"])
        c.post("/auth/reset-password", json={"token": t3, "password": NEWPW})
        tok = c.post("/auth/login", json={"email": "p3@example.com", "password": NEWPW}).json()["access_token"]
        assert c.get("/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()["email_verified"] is True

        # expired links are refused
        c.post("/auth/forgot-password", json={"email": "p3@example.com"}); deliver(c)
        t4 = token_from(mails("p3@example.com", "Reset")[-1]["text"])
        async def expire():
            async with SessionLocal() as s:
                for t in (await s.scalars(select(EmailToken).where(EmailToken.purpose == "reset", EmailToken.used_at.is_(None)))).all():
                    t.expires_at = utcnow() - timedelta(seconds=1)
                await s.commit()
        run(c, expire)
        assert c.post("/auth/reset-password", json={"token": t4, "password": NEWPW + "!"}).status_code == 400


def test_reset_requests_are_throttled_per_account():
    with TestClient(app) as c:
        register(c, "p4@example.com", verified=True)
        for _ in range(5):
            assert c.post("/auth/forgot-password", json={"email": "p4@example.com"}).status_code == 200
        deliver(c)
        assert len(mails("p4@example.com", "Reset")) == 3          # silently capped: no mail-bombing a victim


# ------------------------------------------------------------------ outbox reliability
def _queue(c, email, kind="risk_pause", key=None, ctx=None):
    async def q():
        async with SessionLocal() as s:
            u = await s.scalar(select(User).where(User.email == email))
            used = await notify.alert(s, u.id, kind, ctx or {"account": "A", "reason": "daily loss 4.00% >= 3.0%"},
                                      dedupe_key=key, cooldown_s=1800)
            await s.commit(); return used
    return run(c, q)


def test_transient_failures_retry_with_backoff_then_succeed(monkeypatch):
    with TestClient(app) as c:
        register(c, "o1@example.com", verified=True)
        deliver(c); mail.SENT.clear()
        calls = {"n": 0}
        real = mail.send_email
        async def flaky(*a, **k):
            calls["n"] += 1
            if calls["n"] < 3:
                raise mail.MailError("smtp down")
            return await real(*a, **k)
        monkeypatch.setattr(mail, "send_email", flaky)
        assert _queue(c, "o1@example.com") == ["email"]

        deliver(c)
        assert rows(c, "o1@example.com")[-1][2:] == ("pending", 1)                         # failed once, waiting
        assert deliver(c) == 0                                                            # not due yet: backoff honoured

        async def due():
            async with SessionLocal() as s:
                for n in (await s.scalars(select(Notification).where(Notification.status == "pending"))).all():
                    n.next_attempt_at = utcnow() - timedelta(seconds=1)
                await s.commit()
        run(c, due); deliver(c); run(c, due); deliver(c)
        assert rows(c, "o1@example.com")[-1][2:] == ("sent", 3) and len(mails("o1@example.com", "Bot paused")) == 1


def test_permanent_failure_and_exhaustion_go_dead_without_leaking_payload(monkeypatch):
    with TestClient(app) as c:
        register(c, "o2@example.com", verified=True)
        deliver(c)
        async def refuse(*a, **k): raise mail.MailError("recipient refused", permanent=True)
        monkeypatch.setattr(mail, "send_email", refuse)
        _queue(c, "o2@example.com", key="k-perm")
        deliver(c)
        assert rows(c, "o2@example.com")[-1][2] == "dead"

        async def boom(*a, **k): raise mail.MailError("timeout")
        monkeypatch.setattr(mail, "send_email", boom)
        _queue(c, "o2@example.com", key="k-exh")
        async def due():
            async with SessionLocal() as s:
                for n in (await s.scalars(select(Notification).where(Notification.status == "pending"))).all():
                    n.next_attempt_at = utcnow() - timedelta(seconds=1)
                await s.commit()
        for _ in range(notify.MAX_ATTEMPTS):
            run(c, due); deliver(c)
        assert rows(c, "o2@example.com")[-1][2:] == ("dead", notify.MAX_ATTEMPTS)

        async def leftovers():
            async with SessionLocal() as s:
                return [n.payload for n in (await s.scalars(select(Notification).where(Notification.status == "dead"))).all()]
        assert all(p == "" for p in run(c, leftovers))


def test_payload_is_sealed_at_rest_and_stuck_rows_recover():
    with TestClient(app) as c:
        register(c, "o3@example.com", verified=True)
        deliver(c); mail.SENT.clear()
        _queue(c, "o3@example.com", ctx={"account": "SECRET-LABEL-123", "reason": "r"})
        async def raw():
            async with SessionLocal() as s:
                n = (await s.scalars(select(Notification).where(Notification.status == "pending"))).all()[-1]
                return n.payload
        assert "SECRET-LABEL-123" not in run(c, raw)

        async def crash_mid_send():
            async with SessionLocal() as s:
                n = (await s.scalars(select(Notification).where(Notification.status == "pending"))).all()[-1]
                n.status, n.next_attempt_at = "sending", utcnow() - timedelta(minutes=6); await s.commit()
        run(c, crash_mid_send)
        deliver(c)                                                                         # recovered and delivered
        assert len(mails("o3@example.com", "Bot paused")) == 1


def test_preferences_cooldown_and_unverified_email_rules():
    with TestClient(app) as c:
        H = register(c, "o4@example.com")                                                  # unverified
        deliver(c)
        assert _queue(c, "o4@example.com") == []                                           # no verified channel: nothing queued

        run(c, lambda: None) if False else None
        async def verify():
            async with SessionLocal() as s:
                (await s.scalar(select(User).where(User.email == "o4@example.com"))).email_verified = True; await s.commit()
        run(c, verify)
        assert _queue(c, "o4@example.com", key="same") == ["email"]
        assert _queue(c, "o4@example.com", key="same") == []                               # cooldown: no flood

        prefs = {"risk_pause": {"email": False, "telegram": True}, "bot_error": {"email": True, "telegram": True},
                 "billing": {"email": True, "telegram": True}}
        assert c.put("/notifications/prefs", headers=H, json=prefs).status_code == 200
        assert _queue(c, "o4@example.com", key="other") == []                              # email off for this group
        assert c.get("/notifications", headers=H).json()["prefs"]["risk_pause"]["email"] is False
        assert c.put("/notifications/prefs", headers=H, json={"risk_pause": {"email": True}}).status_code == 422


# ------------------------------------------------------------------ Telegram
def hook(c, update, secret=SECRET):
    return c.post("/webhooks/telegram", json=update, headers=secret)


def msg(chat_id, text, chat_type="private", user="alice"):
    return {"update_id": 1, "message": {"message_id": 1, "chat": {"id": chat_id, "type": chat_type},
                                        "from": {"id": chat_id, "username": user}, "text": text}}


def link_code(c, H):
    url = c.post("/notifications/telegram/link", headers=H).json()["url"]
    assert url.startswith("https://t.me/PhantomAlertBot?start=")
    return url.split("start=")[1]


def test_telegram_link_flow_and_security(tg):
    with TestClient(app) as c:
        H = register(c, "t1@example.com", verified=True)
        code = link_code(c, H)

        # the code is stored hashed only
        async def codes():
            async with SessionLocal() as s:
                return [r.code_hash for r in (await s.scalars(select(TelegramLinkCode))).all()]
        assert code not in run(c, codes)

        assert c.post("/webhooks/telegram", json=msg(1, f"/start {code}")).status_code == 401       # no secret
        assert hook(c, msg(1, f"/start {code}"), {"x-telegram-bot-api-secret-token": "wrong"}).status_code == 401
        assert hook(c, msg(555, f"/start {code}", chat_type="group")).status_code == 200            # groups ignored
        assert c.get("/notifications", headers=H).json()["telegram"]["linked"] is False

        assert hook(c, msg(555, f"/start {code}")).status_code == 200
        o = c.get("/notifications", headers=H).json()["telegram"]
        assert o["linked"] and o["enabled"] and o["username"] == "alice"
        deliver(c)
        [(chat, text)] = [t for t in tg if t[0] == "555"]
        assert "Telegram connected" in text and "t***@example.com" in text and "t1@example.com" not in text

        # single use: a second chat can't ride the same code
        hook(c, msg(666, f"/start {code}")); deliver(c)
        assert any(ch == "666" and "expired" in tx for ch, tx in tg)
        assert c.get("/notifications", headers=H).json()["telegram"]["username"] == "alice"

        # a chat already tied to another account can't be re-linked from here
        H2 = register(c, "t1b@example.com", verified=True)
        hook(c, msg(555, f"/start {link_code(c, H2)}")); deliver(c)
        assert any(ch == "555" and "already connected" in tx for ch, tx in tg)
        assert c.get("/notifications", headers=H2).json()["telegram"]["linked"] is False

        # expired code
        async def expire():
            async with SessionLocal() as s:
                for r in (await s.scalars(select(TelegramLinkCode).where(TelegramLinkCode.used_at.is_(None)))).all():
                    r.expires_at = utcnow() - timedelta(seconds=1)
                await s.commit()
        code3 = link_code(c, H2); run(c, expire)
        hook(c, msg(777, f"/start {code3}")); deliver(c)
        assert any(ch == "777" and "expired" in tx for ch, tx in tg)

        # /stop unlinks, and alerts stop going to Telegram
        hook(c, msg(555, "/stop")); deliver(c)
        assert c.get("/notifications", headers=H).json()["telegram"]["linked"] is False
        assert _queue(c, "t1@example.com", key="after-stop") == ["email"]


def test_telegram_alert_delivery_html_escaping_and_test_button(tg):
    with TestClient(app) as c:
        H = register(c, "t2@example.com", verified=True)
        hook(c, msg(901, f"/start {link_code(c, H)}")); deliver(c); tg.clear()

        assert _queue(c, "t2@example.com", ctx={"account": "<b>evil</b> & co", "reason": "daily loss 4.00% >= 3.0%"}) == ["email", "telegram"]
        deliver(c)
        [(chat, text)] = tg
        assert chat == "901" and "&lt;b&gt;evil&lt;/b&gt; &amp; co" in text and "<b>evil</b>" not in text
        assert "00:00 UTC" in text                                                          # daily-loss pause resumes automatically
        assert text.startswith("<b>Bot paused on")

        tg.clear()
        assert c.post("/notifications/test", headers=H, json={"channel": "telegram"}).json() == {"queued": True}
        deliver(c)
        assert tg and "test" in tg[0][1].lower()
        H0 = register(c, "t2b@example.com", verified=True)
        assert c.post("/notifications/test", headers=H0, json={"channel": "telegram"}).status_code == 409


def test_telegram_blocked_and_rate_limited(monkeypatch, tg):
    with TestClient(app) as c:
        H = register(c, "t3@example.com", verified=True)
        hook(c, msg(902, f"/start {link_code(c, H)}")); deliver(c)

        async def blocked(chat, text): raise telegram.TelegramError("telegram 403: Forbidden: bot was blocked by the user", code=403, blocked=True, permanent=True)
        monkeypatch.setattr(telegram, "send_message", blocked)
        _queue(c, "t3@example.com", key="blk"); deliver(c)
        assert ("telegram", "risk_pause", "dead", 1) in rows(c, "t3@example.com")           # no retry storm
        o = c.get("/notifications", headers=H).json()["telegram"]
        assert o["linked"] and o["enabled"] is False                                        # switched off, not deleted
        assert _queue(c, "t3@example.com", key="blk2") == ["email"]                         # and no longer queued

        # 429: honour Telegram's retry_after instead of the default backoff
        H2 = register(c, "t3b@example.com", verified=True)
        async def limited(chat, text): raise telegram.TelegramError("telegram 429", code=429, retry_after=77)
        monkeypatch.setattr(telegram, "send_message", tg.__class__ and (lambda *a: None) or None)
        async def ok(chat, text): tg.append((chat, text))
        monkeypatch.setattr(telegram, "send_message", ok)
        hook(c, msg(903, f"/start {link_code(c, H2)}")); deliver(c)
        monkeypatch.setattr(telegram, "send_message", limited)
        _queue(c, "t3b@example.com", key="lim"); deliver(c)
        async def delay():
            async with SessionLocal() as s:
                u = await s.scalar(select(User).where(User.email == "t3b@example.com"))
                n = (await s.scalars(select(Notification).where(Notification.user_id == u.id, Notification.channel == "telegram", Notification.kind == "risk_pause"))).all()[-1]
                return n.status, (n.next_attempt_at - utcnow()).total_seconds()
        status, secs = run(c, delay)
        assert status == "pending" and 70 <= secs <= 78

        # the user blocking the bot is also reported via my_chat_member
        H3 = register(c, "t3c@example.com", verified=True)
        monkeypatch.setattr(telegram, "send_message", ok)
        hook(c, msg(904, f"/start {link_code(c, H3)}"))
        hook(c, {"update_id": 5, "my_chat_member": {"chat": {"id": 904, "type": "private"}, "new_chat_member": {"status": "kicked"}}})
        assert c.get("/notifications", headers=H3).json()["telegram"]["enabled"] is False


def test_telegram_unavailable_when_not_configured(monkeypatch):
    with TestClient(app) as c:
        H = register(c, "t4@example.com", verified=True)
        monkeypatch.setattr(get_settings(), "telegram_bot_username", "")
        assert c.get("/notifications", headers=H).json()["telegram"]["available"] is False
        assert c.post("/notifications/telegram/link", headers=H).status_code == 503
        monkeypatch.setattr(get_settings(), "telegram_bot_username", "PhantomAlertBot")
        monkeypatch.setattr(get_settings(), "telegram_webhook_secret", "")
        assert hook(c, msg(1, "/help")).status_code == 401                                  # unset secret fails closed


# ------------------------------------------------------------------ alert triggers
def alert_env(c, email):
    env = Env(c, email)
    async def prep():
        async with SessionLocal() as s:
            u = await s.scalar(select(User).where(User.email == email))
            u.email_verified = True
            a = await s.get(MT5Account, env.acct); a.label = "Gold bot"
            s.add(TelegramAccount(user_id=u.id, chat_id="4242" + str(abs(hash(email)) % 1000), username="x"))
            await s.commit()
    run(c, prep)
    return env


def state(env, st, **kw):
    return env.c.post("/internal/agent/sync", headers=env.W,
                      json={"capacity": 8, "states": [{"account_id": env.acct, "state": st, **kw}]})


def test_risk_pause_alert_once_per_pause(tg):
    with TestClient(app) as c:
        env = alert_env(c, "a1@example.com")
        state(env, "running", equity=1000.0, balance=1000.0)
        deliver(c); mail.SENT.clear(); tg.clear()

        state(env, "paused_risk", equity=950.0, balance=1000.0, error="daily loss 5.00% >= 3.0%")
        state(env, "paused_risk", equity=950.0, balance=1000.0, error="daily loss 5.00% >= 3.0%")   # next heartbeat: same pause
        deliver(c)
        assert len(tg) == 1 and "daily loss 5.00%" in tg[0][1] and "Gold bot" in tg[0][1]
        assert len(mails("a1@example.com", "Bot paused on Gold bot")) == 1 and "closed" in mails("a1@example.com")[0]["text"]

        # resumes next day, trips again within the cooldown window: not re-sent
        state(env, "running", equity=1000.0, balance=1000.0)
        state(env, "paused_risk", equity=900.0, balance=1000.0, error="drawdown 10.00% >= 10.0%")
        deliver(c)
        assert len(tg) == 1


def test_bot_error_alerts_retry_then_final(tg):
    with TestClient(app) as c:
        env = alert_env(c, "a2@example.com")
        state(env, "running", equity=1000.0, balance=1000.0)
        deliver(c); mail.SENT.clear(); tg.clear()

        state(env, "error", error="lost connection to MT5 terminal")
        deliver(c)
        assert len(tg) == 1 and "attempt 1 of 3" in tg[0][1] and "restarting" in tg[0][1]

        # the crash loop is out of retries: the "gave up" message is distinct and still gets through the cooldown
        async def exhaust():
            async with SessionLocal() as s:
                i = await s.scalar(select(BotInstance).where(BotInstance.account_id == env.acct))
                i.status, i.restart_count = "running", get_settings().max_restarts; await s.commit()
        run(c, exhaust)
        state(env, "error", error="MT5 init failed (-6): Authorization failed")
        deliver(c)
        assert len(tg) == 2 and "stopped retrying" in tg[1][1] and "still open at your broker" in tg[1][1]
        assert "Bot stopped on Gold bot" in mails("a2@example.com")[-1]["subject"]


def test_payment_failed_and_plan_lapsed_alerts(tg, monkeypatch):
    import hashlib, hmac, json
    from app.orchestrator import monitor_once
    s = get_settings()
    for k, v in {"paystack_secret_key": "sk_test_alerts", "paystack_plan_monthly": "PLN_m", "enforce_subscription": True}.items():
        monkeypatch.setattr(s, k, v)
    with TestClient(app) as c:
        env = alert_env(c, "a3@example.com")
        deliver(c); mail.SENT.clear(); tg.clear()

        def post(ev):
            raw = json.dumps(ev).encode()
            return c.post("/webhooks/paystack", content=raw, headers={"x-paystack-signature": hmac.new(b"sk_test_alerts", raw, hashlib.sha512).hexdigest()})
        post({"event": "charge.success", "data": {"id": 1, "status": "success", "reference": "al-1", "amount": 100, "currency": "GHS",
              "paid_at": utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z"), "customer": {"email": "a3@example.com", "customer_code": "CUS_a3"}, "plan": {"plan_code": "PLN_m"}}})
        post({"event": "subscription.create", "data": {"subscription_code": "SUB_a3", "status": "active", "plan": {"plan_code": "PLN_m"},
              "customer": {"email": "a3@example.com", "customer_code": "CUS_a3"}, "next_payment_date": (utcnow() + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S.000Z")}})
        fail = {"event": "invoice.payment_failed", "data": {"subscription": {"subscription_code": "SUB_a3"}, "customer": {"email": "a3@example.com"}, "n": 1}}
        post(fail)
        fail["data"]["n"] = 2
        post(fail)                                                                           # Paystack retry: different bytes, same problem
        deliver(c)
        assert len(tg) == 1 and "payment didn't go through" in tg[0][1]
        assert len(mails("a3@example.com", "payment didn't go through")) == 1

        # plan runs out while the bot is running: stop + tell them, and positions are NOT closed
        async def lapse():
            async with SessionLocal() as sess:
                u = await sess.scalar(select(User).where(User.email == "a3@example.com"))
                u.subscription_ends_at = utcnow() - timedelta(minutes=1); u.subscription_status = "active"
                await sess.commit()
            for _ in range(2):
                async with SessionLocal() as sess:
                    await monitor_once(sess)
        run(c, lapse)
        deliver(c)
        lapsed = [t for t in tg if "plan ended" in t[1]]
        assert len(lapsed) == 1 and "not closed" in lapsed[0][1]
        assert len(mails("a3@example.com", "plan ended")) == 1


def test_no_alert_when_user_has_no_usable_channel():
    with TestClient(app) as c:
        env = Env(c, "a4@example.com")                                                       # unverified, no Telegram
        state(env, "running", equity=1000.0, balance=1000.0)
        state(env, "paused_risk", equity=900.0, balance=1000.0, error="drawdown 10.00% >= 10.0%")
        assert [r for r in rows(c, "a4@example.com") if r[1] == "risk_pause"] == []
