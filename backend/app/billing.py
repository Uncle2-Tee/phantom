"""Billing rules. ONE place decides who has paid access.

Principles
- Webhooks (signature-verified) are the source of truth. The browser's return from checkout is never trusted;
  `POST /billing/verify` re-asks Paystack server-to-server and goes through the same idempotent code path.
- Access = status in (active, non_renewing, past_due) AND now < access_until (period end + grace).
  A failed renewal therefore degrades gracefully instead of cutting a running bot off mid-trade.
- Every handler is idempotent. Replays and out-of-order events are safe.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import notify
from .audit import audit
from .config import get_settings
from .crypto import seal_app
from .models import Payment, Subscription, User, utcnow

log = logging.getLogger("billing")

PLANS = ("monthly", "yearly")
INTERVAL_DAYS = {"monthly": 31, "yearly": 366}
ACTIVE_STATES = ("active", "non_renewing", "past_due")


# ------------------------------------------------------------------ helpers
def plan_code(key: str) -> str | None:
    return getattr(get_settings(), f"paystack_plan_{key}", "") or None


def plan_key_for_code(code: str | None) -> str | None:
    return next((k for k in PLANS if code and plan_code(k) == code), None)


def expected_amount(key: str) -> int:
    return int(getattr(get_settings(), f"paystack_amount_{key}", 0) or 0)


def parse_dt(v) -> datetime | None:
    if not v or not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def has_access(user: User) -> bool:
    """Mirror of deps.require_subscription, for the status endpoint."""
    if user.subscription_status != "active":
        return False
    return not (user.subscription_ends_at and user.subscription_ends_at < utcnow())


def apply_entitlement(user: User, sub: Subscription) -> None:
    ok = sub.status in ACTIVE_STATES and sub.access_until is not None and sub.access_until > utcnow()
    user.subscription_status = "active" if ok else "none"
    user.subscription_ends_at = sub.access_until


async def get_sub(session: AsyncSession, user_id: str) -> Subscription:
    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user_id))
    if not sub:
        sub = Subscription(user_id=user_id)
        session.add(sub)
        await session.flush()
    return sub


async def _find_user(session, data: dict, reference: str | None = None) -> User | None:
    """Resolution order: our own checkout reference > Paystack customer code > metadata > email."""
    if reference:
        p = await session.scalar(select(Payment).where(Payment.reference == reference))
        if p:
            return await session.get(User, p.user_id)
    cust = _d(data.get("customer"))
    if cust.get("customer_code"):
        s = await session.scalar(select(Subscription).where(
            Subscription.paystack_customer_code == cust["customer_code"]))
        if s:
            return await session.get(User, s.user_id)
    meta_uid = _d(data.get("metadata")).get("user_id")
    if meta_uid:
        u = await session.get(User, str(meta_uid))
        if u:
            return u
    email = (cust.get("email") or "").lower()
    return await session.scalar(select(User).where(User.email == email)) if email else None


async def _find_sub(session, data: dict) -> tuple[Subscription | None, User | None]:
    code = data.get("subscription_code") or _d(data.get("subscription")).get("subscription_code")
    sub = None
    if code:
        sub = await session.scalar(select(Subscription).where(Subscription.paystack_subscription_code == code))
    if not sub:
        u = await _find_user(session, data)
        if u:
            sub = await get_sub(session, u.id)
    user = await session.get(User, sub.user_id) if sub else None
    return sub, user


# ------------------------------------------------------------------ core: record a paid charge (idempotent)
async def record_paid(session: AsyncSession, *, user: User, plan_key: str, reference: str, amount: int | None,
                      currency: str | None, paystack_id, paid_at: datetime, customer_code: str | None) -> bool:
    """Returns True if this call granted access, False if the reference was already processed."""
    pay = await session.scalar(select(Payment).where(Payment.reference == reference))
    if pay and pay.status == "success":
        return False
    if not pay:
        pay = Payment(user_id=user.id, reference=reference, plan_key=plan_key)
        session.add(pay)
    pay.status, pay.amount, pay.currency = "success", amount, currency
    pay.paystack_id, pay.paid_at = (str(paystack_id) if paystack_id is not None else None), paid_at

    sub = await get_sub(session, user.id)
    sub.plan_key, sub.plan_code = plan_key, plan_code(plan_key)
    if customer_code:
        sub.paystack_customer_code = customer_code
    period_end = paid_at + timedelta(days=INTERVAL_DAYS[plan_key])
    if not sub.current_period_end or period_end > sub.current_period_end:
        sub.current_period_end = period_end
    grace = timedelta(days=get_settings().billing_grace_days)
    sub.access_until = max(sub.access_until or datetime.min, sub.current_period_end + grace)
    sub.status, sub.cancel_at_period_end = "active", False
    apply_entitlement(user, sub)
    await audit(session, "billing.payment_recorded", user.id, None,
                {"reference": reference, "plan": plan_key, "amount": amount})
    return True


# ------------------------------------------------------------------ event handlers
async def on_charge_success(session, data: dict) -> str:
    if data.get("status") != "success":
        return "ignored: not successful"
    ref = data.get("reference")
    pay = await session.scalar(select(Payment).where(Payment.reference == ref)) if ref else None
    plan_key = pay.plan_key if pay else plan_key_for_code(_d(data.get("plan")).get("plan_code"))
    if not plan_key or not ref:
        return "ignored: not one of our subscription charges"
    user = await _find_user(session, data, ref)
    if not user:
        return "ignored: unknown customer"

    s = get_settings()
    if s.paystack_currency and data.get("currency") != s.paystack_currency:
        await audit(session, "billing.currency_mismatch", user.id, None, {"reference": ref})
        return "rejected: currency"
    exp = expected_amount(plan_key)
    amount = int(data.get("amount") or 0)
    if exp and amount < exp:
        await audit(session, "billing.amount_mismatch", user.id, None, {"reference": ref, "got": amount, "want": exp})
        return "rejected: amount"

    granted = await record_paid(
        session, user=user, plan_key=plan_key, reference=ref, amount=amount, currency=data.get("currency"),
        paystack_id=data.get("id"), paid_at=parse_dt(data.get("paid_at") or data.get("paidAt")) or utcnow(),
        customer_code=_d(data.get("customer")).get("customer_code"))
    return "granted" if granted else "duplicate"


async def on_subscription_create(session, data: dict) -> str:
    user = await _find_user(session, data)
    if not user:
        return "ignored: unknown customer"
    key = plan_key_for_code(_d(data.get("plan")).get("plan_code"))
    if not key:
        return "ignored: not our plan"
    sub = await get_sub(session, user.id)
    sub.plan_key, sub.plan_code = key, plan_code(key)
    sub.paystack_subscription_code = data.get("subscription_code")
    sub.paystack_customer_code = _d(data.get("customer")).get("customer_code") or sub.paystack_customer_code
    if data.get("email_token"):
        sub.email_token_enc = seal_app(data["email_token"], f"paystack_sub:{user.id}")
    nxt = parse_dt(data.get("next_payment_date"))
    if nxt:  # authoritative: replaces the interval estimate made by record_paid
        sub.current_period_end = nxt
        sub.access_until = nxt + timedelta(days=get_settings().billing_grace_days)
    if sub.status in ("none", "cancelled", "disputed") and data.get("status") in (None, "active"):
        sub.status = "active"
    sub.cancel_at_period_end = False
    apply_entitlement(user, sub)
    return "subscription stored"


async def on_payment_failed(session, data: dict) -> str:
    sub, user = await _find_sub(session, data)
    if not sub or not user:
        return "ignored: unknown subscription"
    if sub.status == "active":
        sub.status = "past_due"  # access continues until access_until (grace), then lapses by itself
    apply_entitlement(user, sub)
    await audit(session, "billing.payment_failed", user.id, None, {"until": str(sub.access_until)})
    until = sub.access_until.strftime("%d %b %Y") if sub.access_until else None
    await notify.alert(session, user.id, "payment_failed", {"until": until},
                       dedupe_key=f"payfail:{user.id}", cooldown_s=12 * 3600)
    return "marked past_due"


async def on_not_renew(session, data: dict) -> str:
    sub, user = await _find_sub(session, data)
    if not sub or not user:
        return "ignored: unknown subscription"
    sub.status, sub.cancel_at_period_end = "non_renewing", True
    apply_entitlement(user, sub)
    return "will not renew"


async def on_disable(session, data: dict) -> str:
    sub, user = await _find_sub(session, data)
    if not sub or not user:
        return "ignored: unknown subscription"
    sub.status, sub.cancel_at_period_end = "cancelled", True
    sub.access_until = min(sub.access_until or utcnow(), utcnow())
    apply_entitlement(user, sub)
    await audit(session, "billing.cancelled", user.id, None)
    return "cancelled"


async def on_dispute(session, data: dict) -> str:
    ref = _d(data.get("transaction")).get("reference") or data.get("reference")
    pay = await session.scalar(select(Payment).where(Payment.reference == ref)) if ref else None
    user = await session.get(User, pay.user_id) if pay else None
    if not user:
        return "ignored: unknown transaction"
    sub = await get_sub(session, user.id)
    sub.status, sub.access_until = "disputed", utcnow()
    apply_entitlement(user, sub)  # bots are stopped by the orchestrator's entitlement sweep
    await audit(session, "billing.dispute", user.id, None, {"reference": ref})
    return "suspended: dispute"


HANDLERS = {
    "charge.success": on_charge_success,
    "subscription.create": on_subscription_create,
    "invoice.payment_failed": on_payment_failed,
    "subscription.not_renew": on_not_renew,
    "subscription.disable": on_disable,
    "charge.dispute.create": on_dispute,
}


async def process_event(session: AsyncSession, event: dict) -> str:
    handler = HANDLERS.get(event.get("event", ""))
    if not handler:
        return "ignored: unhandled event"
    return await handler(session, _d(event.get("data")))


async def admin_grant(session: AsyncSession, user: User, days: int) -> Subscription:
    """Comps / support grants / manual payments (e.g. mobile money outside Paystack)."""
    sub = await get_sub(session, user.id)
    sub.status = "active"
    sub.current_period_end = sub.access_until = utcnow() + timedelta(days=days)
    apply_entitlement(user, sub)
    await audit(session, "billing.admin_grant", user.id, None, {"days": days})
    return sub
