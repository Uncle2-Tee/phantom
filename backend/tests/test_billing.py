import hashlib, hmac, json, os, sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import billing, paystack
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import BotInstance, MT5Account, Payment, Subscription, User, Worker, utcnow

SECRET = "sk_test_unit"
ADMIN = {"X-Admin-Key": "admin-key-for-tests"}
PW = "correct-horse-battery"


@pytest.fixture(autouse=True)
def billing_settings(monkeypatch):
    s = get_settings()
    for k, v in {"enforce_subscription": True, "paystack_secret_key": SECRET,
                 "paystack_plan_monthly": "PLN_month", "paystack_plan_yearly": "PLN_year",
                 "paystack_amount_monthly": 15000, "paystack_amount_yearly": 150000,
                 "paystack_currency": "GHS", "billing_grace_days": 3}.items():
        monkeypatch.setattr(s, k, v)


def sign(raw: bytes, key=SECRET) -> str:
    return hmac.new(key.encode(), raw, hashlib.sha512).hexdigest()


def hook(c, event: dict, key=SECRET, sig=None):
    raw = json.dumps(event).encode()
    return c.post("/webhooks/paystack", content=raw,
                  headers={"content-type": "application/json", "x-paystack-signature": sig or sign(raw, key)})


def charge(ref, email, plan="PLN_month", amount=15000, currency="GHS", cust=None, paid="2026-11-04T10:00:00.000Z"):
    return {"event": "charge.success", "data": {
        "id": 111, "status": "success", "reference": ref, "amount": amount, "currency": currency, "paid_at": paid,
        "customer": {"email": email, "customer_code": cust or f"CUS_{email}"}, "plan": {"plan_code": plan} if plan else {}}}


def new_user(c, email):
    c.post("/auth/register", json={"email": email, "password": PW})
    tok = c.post("/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def gate(c, H):  # 402 = blocked by the subscription gate; 404 = passed the gate (account id is bogus)
    return c.post("/bot/" + "0" * 32 + "/start", headers=H).status_code


def test_signature_is_enforced(monkeypatch):
    with TestClient(app) as c:
        ev = {"event": "charge.success", "data": {}}
        assert c.post("/webhooks/paystack", json=ev).status_code == 401                        # no header
        assert hook(c, ev, sig="deadbeef").status_code == 401                                  # wrong signature
        assert hook(c, ev, key="sk_test_other").status_code == 401                             # signed with another key
        raw = json.dumps(ev).encode()
        spaced = json.dumps(ev, indent=2).encode()                                             # same JSON, different bytes
        assert c.post("/webhooks/paystack", content=spaced, headers={"x-paystack-signature": sign(raw)}).status_code == 401
        assert hook(c, ev).status_code == 200
        monkeypatch.setattr(get_settings(), "paystack_secret_key", "")                         # unconfigured = reject all
        assert hook(c, ev).status_code == 401


def test_checkout_payment_grants_access_once():
    with TestClient(app) as c:
        H = new_user(c, "pay1@example.com")
        assert gate(c, H) == 402 and c.get("/billing/status", headers=H).json()["has_access"] is False

        import app.api.billing as api_billing
        calls = {}
        async def fake_init(email, plan, ref, cb, meta):
            calls.update(email=email, plan=plan, ref=ref, cb=cb, meta=meta)
            return {"authorization_url": "https://checkout.paystack.com/abc", "reference": ref}
        api_billing.paystack.initialize_transaction = fake_init
        r = c.post("/billing/checkout", headers=H, json={"plan": "monthly"})
        assert r.status_code == 200 and r.json()["authorization_url"].startswith("https://checkout.paystack.com")
        ref = r.json()["reference"]
        assert calls["plan"] == "PLN_month" and calls["email"] == "pay1@example.com" and calls["cb"].endswith("/billing/return")
        assert gate(c, H) == 402                                                               # redirect alone grants nothing

        ev = charge(ref, "pay1@example.com")
        assert hook(c, ev).json() == {"ok": True}
        assert gate(c, H) == 404                                                               # gate open
        st = c.get("/billing/status", headers=H).json()
        assert st["has_access"] and st["status"] == "active" and st["plan"] == "monthly"

        assert hook(c, ev).json().get("duplicate") is True                                     # exact replay
        ev2 = charge(ref, "pay1@example.com", paid="2026-11-04T10:00:01.000Z")                 # same reference, different bytes
        assert hook(c, ev2).status_code == 200
        async def count():
            async with SessionLocal() as s:
                return len((await s.scalars(select(Payment).where(Payment.reference == ref))).all())
        assert c.portal.call(count) == 1

        assert c.post("/billing/checkout", headers=H, json={"plan": "yearly"}).status_code == 409  # already subscribed


def test_tampered_or_foreign_charges_are_rejected():
    with TestClient(app) as c:
        H = new_user(c, "pay2@example.com")
        assert hook(c, charge("r1", "pay2@example.com", amount=100)).status_code == 200        # underpaid
        assert hook(c, charge("r2", "pay2@example.com", currency="USD")).status_code == 200    # wrong currency
        assert hook(c, charge("r3", "pay2@example.com", plan="PLN_other_product")).status_code == 200
        assert hook(c, charge("r4", "nobody@example.com")).status_code == 200                  # unknown customer
        assert gate(c, H) == 402


def test_renewal_failure_cancel_and_lapse():
    with TestClient(app) as c:
        H = new_user(c, "pay3@example.com")
        now = utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
        hook(c, charge("first", "pay3@example.com", cust="CUS_3", paid=now))
        sub_ev = {"event": "subscription.create", "data": {
            "subscription_code": "SUB_3", "email_token": "tok_secret_3", "status": "active",
            "next_payment_date": (utcnow() + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "customer": {"email": "pay3@example.com", "customer_code": "CUS_3"}, "plan": {"plan_code": "PLN_month"}}}
        assert hook(c, sub_ev).status_code == 200
        st = c.get("/billing/status", headers=H).json()
        assert st["can_cancel"] and st["status"] == "active"

        # the cancel token is sealed at rest, not stored in clear
        async def raw_token():
            async with SessionLocal() as s:
                return (await s.scalar(select(Subscription).where(Subscription.paystack_subscription_code == "SUB_3"))).email_token_enc
        assert "tok_secret_3" not in c.portal.call(raw_token)

        # renewal arrives with no reference of ours: resolved via customer_code
        renew = charge("renewal-1", "other-email@example.com", cust="CUS_3", paid=now)
        assert hook(c, renew).json() == {"ok": True}
        async def pays():
            async with SessionLocal() as s:
                return len((await s.scalars(select(Payment).where(Payment.reference == "renewal-1"))).all())
        assert c.portal.call(pays) == 1

        # failed renewal: still has access during grace
        hook(c, {"event": "invoice.payment_failed", "data": {"subscription": {"subscription_code": "SUB_3"},
                                                              "customer": {"email": "pay3@example.com"}}})
        st = c.get("/billing/status", headers=H).json()
        assert st["status"] == "past_due" and st["has_access"]

        # cancel through our API: Paystack is called with the ORIGINAL token
        import app.api.billing as api_billing
        seen = {}
        async def fake_disable(code, token): seen.update(code=code, token=token)
        api_billing.paystack.disable_subscription = fake_disable
        r = c.post("/billing/cancel", headers=H)
        assert r.status_code == 200 and seen == {"code": "SUB_3", "token": "tok_secret_3"}
        assert r.json()["status"] == "non_renewing" and r.json()["has_access"] is True        # paid period still honoured

        # Paystack later confirms the end of the term
        hook(c, {"event": "subscription.disable", "data": {"subscription_code": "SUB_3"}})
        assert c.get("/billing/status", headers=H).json()["has_access"] is False
        assert gate(c, H) == 402


def test_dispute_revokes_access():
    with TestClient(app) as c:
        H = new_user(c, "pay4@example.com")
        async def mk():
            async with SessionLocal() as s:
                u = await s.scalar(select(User).where(User.email == "pay4@example.com"))
                s.add(Payment(user_id=u.id, reference="disp-1", plan_key="monthly")); await s.commit()
        c.portal.call(mk)
        hook(c, charge("disp-1", "pay4@example.com"))
        assert gate(c, H) == 404
        hook(c, {"event": "charge.dispute.create", "data": {"transaction": {"reference": "disp-1"}}})
        assert gate(c, H) == 402


def test_verify_endpoint_is_idempotent_with_webhook_and_scoped_to_owner():
    with TestClient(app) as c:
        H, H2 = new_user(c, "pay5@example.com"), new_user(c, "pay6@example.com")
        import app.api.billing as api_billing
        async def fake_init(*a, **k): return {"authorization_url": "https://x", "reference": a[2]}
        api_billing.paystack.initialize_transaction = fake_init
        ref = c.post("/billing/checkout", headers=H, json={"plan": "yearly"}).json()["reference"]

        async def fake_verify(reference):
            return {"status": "success", "reference": reference, "amount": 150000, "currency": "GHS", "id": 9,
                    "paid_at": "2026-11-04T10:00:00.000Z", "customer": {"email": "pay5@example.com", "customer_code": "CUS_5"}}
        api_billing.paystack.verify_transaction = fake_verify
        assert c.post("/billing/verify", headers=H2, json={"reference": ref}).status_code == 404   # not their payment
        r = c.post("/billing/verify", headers=H, json={"reference": ref})
        assert r.json()["paid"] is True and r.json()["has_access"] is True and r.json()["plan"] == "yearly"
        assert hook(c, charge(ref, "pay5@example.com", plan="PLN_year", amount=150000)).status_code == 200  # webhook after: no-op
        async def count():
            async with SessionLocal() as s:
                return len((await s.scalars(select(Payment).where(Payment.reference == ref, Payment.status == "success"))).all())
        assert c.portal.call(count) == 1

        async def pending(reference): return {"status": "abandoned"}
        api_billing.paystack.verify_transaction = pending
        ref2 = c.post("/billing/checkout", headers=H2, json={"plan": "monthly"}).json()["reference"]
        assert c.post("/billing/verify", headers=H2, json={"reference": ref2}).json()["paid"] is False
        assert gate(c, H2) == 402


def test_failed_processing_returns_500_so_paystack_retries(monkeypatch):
    with TestClient(app) as c:
        H = new_user(c, "pay7@example.com")
        real, state = billing.process_event, {"n": 0}
        async def flaky(session, event):
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("db hiccup")
            return await real(session, event)
        monkeypatch.setattr(billing, "process_event", flaky)
        ev = charge("flaky-1", "pay7@example.com")
        assert hook(c, ev).status_code == 500           # nothing recorded
        assert gate(c, H) == 402
        assert hook(c, ev).status_code == 200           # Paystack's retry succeeds
        assert gate(c, H) == 404


def test_lapse_stops_running_bots_but_leaves_positions():
    from app.orchestrator import monitor_once
    with TestClient(app) as c:
        H = new_user(c, "pay8@example.com")
        hook(c, charge("life-1", "pay8@example.com"))

        async def setup():
            async with SessionLocal() as s:
                u = await s.scalar(select(User).where(User.email == "pay8@example.com"))
                w = Worker(name="bill-w", token_hash="x", status="online", last_seen=utcnow()); s.add(w)
                a = MT5Account(user_id=u.id, provider="local", login="1234", server="S", status="active"); s.add(a)
                await s.flush()
                s.add(BotInstance(account_id=a.id, status="running", worker_id=w.id, equity=1.0))
                await s.commit(); return a.id
        acct_id = c.portal.call(setup)

        async def sweep(expire: bool):
            async with SessionLocal() as s:
                if expire:
                    u = await s.scalar(select(User).where(User.email == "pay8@example.com"))
                    u.subscription_ends_at = utcnow() - timedelta(minutes=1)
                    sub = await s.scalar(select(Subscription).where(Subscription.user_id == u.id))
                    sub.access_until = u.subscription_ends_at
                    await s.commit()
            async with SessionLocal() as s:
                await monitor_once(s)
            async with SessionLocal() as s:
                inst = await s.scalar(select(BotInstance).where(BotInstance.account_id == acct_id))
                u = await s.scalar(select(User).where(User.email == "pay8@example.com"))
                return inst.status, u.subscription_status

        assert c.portal.call(sweep, False)[0] == "running"       # paid: untouched
        status, user_status = c.portal.call(sweep, True)
        assert status == "stopping" and user_status == "none"     # lapsed: stop requested, flag corrected


def test_admin_grant():
    with TestClient(app) as c:
        H = new_user(c, "pay9@example.com")
        assert c.post("/internal/admin/grant", json={"email": "pay9@example.com", "days": 30}).status_code == 401
        r = c.post("/internal/admin/grant", headers=ADMIN, json={"email": "pay9@example.com", "days": 30})
        assert r.status_code == 200 and gate(c, H) == 404
