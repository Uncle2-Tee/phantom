import hashlib
import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal

from .. import billing, paystack
from ..audit import audit
from ..config import get_settings
from ..crypto import open_app
from ..db import get_session
from ..deps import current_user, require_verified
from ..models import Payment, Subscription, User, WebhookEvent
from ..ratelimit import rate_limit

from ..netutil import client_ip

router = APIRouter(tags=["billing"])
log = logging.getLogger("billing")
MAX_WEBHOOK_BYTES = 256 * 1024


class CheckoutIn(BaseModel):
    plan: Literal["monthly", "yearly"]


class VerifyIn(BaseModel):
    reference: str


async def _status(session: AsyncSession, user: User) -> dict:
    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user.id))
    s = get_settings()
    return {
        "has_access": billing.has_access(user),
        "enforced": s.enforce_subscription,
        "status": sub.status if sub else "none",
        "plan": sub.plan_key if sub else None,
        "current_period_end": sub.current_period_end if sub else None,
        "access_until": sub.access_until if sub else None,
        "cancel_at_period_end": bool(sub and sub.cancel_at_period_end),
        "can_cancel": bool(sub and sub.paystack_subscription_code and sub.email_token_enc
                           and sub.status in ("active", "past_due")),
    }


@router.get("/billing/plans")
async def plans(user: User = Depends(current_user)):
    s = get_settings()
    return [{"key": k, "interval": "month" if k == "monthly" else "year",
             "price": getattr(s, f"price_{k}_display") or None, "available": bool(billing.plan_code(k))}
            for k in billing.PLANS]


@router.get("/billing/status")
async def status(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return await _status(session, user)


@router.post("/billing/checkout", dependencies=[Depends(rate_limit("checkout", 10, 3600))])
async def checkout(body: CheckoutIn, request: Request, user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)):
    require_verified(user)
    code = billing.plan_code(body.plan)
    if not code or not get_settings().paystack_secret_key:
        raise HTTPException(503, "Billing isn't available yet.")
    st = await _status(session, user)
    if st["has_access"] and st["status"] == "active":
        raise HTTPException(409, "You already have an active plan.")
    ref = "pp_" + uuid.uuid4().hex
    session.add(Payment(user_id=user.id, reference=ref, plan_key=body.plan))
    await session.flush()
    try:
        data = await paystack.initialize_transaction(
            user.email, code, ref, f"{get_settings().frontend_url}/billing/return",
            {"user_id": user.id, "plan": body.plan})
    except paystack.PaystackError as e:
        log.warning("paystack initialize failed: %s", e)
        raise HTTPException(502, "Couldn't start checkout. Try again in a moment.")
    await audit(session, "billing.checkout_started", user.id, request, {"plan": body.plan, "reference": ref})
    await session.commit()
    return {"authorization_url": data["authorization_url"], "reference": ref}


@router.post("/billing/verify", dependencies=[Depends(rate_limit("verify", 30, 600))])
async def verify(body: VerifyIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """Called when the user lands back from checkout. Asks Paystack directly (never trusts the URL) and shares
    the idempotent grant path with the webhook, so whichever arrives first wins and the other is a no-op."""
    pay = await session.scalar(select(Payment).where(Payment.reference == body.reference, Payment.user_id == user.id))
    if not pay:
        raise HTTPException(404, "Payment not found")
    try:
        data = await paystack.verify_transaction(pay.reference)
    except paystack.PaystackError:
        raise HTTPException(502, "Couldn't confirm the payment yet. Try again in a moment.")
    if data.get("status") == "success":
        data["reference"] = pay.reference
        await billing.on_charge_success(session, data)
        await session.commit()
    return {"paid": data.get("status") == "success", "gateway_status": data.get("status"),
            **await _status(session, user)}


@router.post("/billing/cancel", dependencies=[Depends(rate_limit("cancel", 5, 3600))])
async def cancel(request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    sub = await session.scalar(select(Subscription).where(Subscription.user_id == user.id))
    if not sub or not sub.paystack_subscription_code or not sub.email_token_enc or sub.status not in ("active", "past_due"):
        raise HTTPException(409, "There's no renewing plan to cancel.")
    try:
        await paystack.disable_subscription(
            sub.paystack_subscription_code, open_app(sub.email_token_enc, f"paystack_sub:{user.id}"))
    except paystack.PaystackError:
        raise HTTPException(502, "Couldn't cancel right now. Try again in a moment.")
    sub.status, sub.cancel_at_period_end = "non_renewing", True
    billing.apply_entitlement(user, sub)  # access continues until the paid period ends
    await audit(session, "billing.cancel_requested", user.id, request)
    await session.commit()
    return await _status(session, user)


@router.post("/webhooks/paystack")
async def paystack_webhook(request: Request, session: AsyncSession = Depends(get_session)):
    s = get_settings()
    if s.paystack_webhook_ips and (client_ip(request) not in s.paystack_webhook_ips):
        raise HTTPException(403, "Forbidden")
    if int(request.headers.get("content-length") or 0) > MAX_WEBHOOK_BYTES:
        raise HTTPException(413, "Too large")
    raw = await request.body()                       # RAW bytes: re-serialised JSON would not match the signature
    if len(raw) > MAX_WEBHOOK_BYTES or not paystack.verify_signature(raw, request.headers.get("x-paystack-signature")):
        raise HTTPException(401, "Invalid signature")
    try:
        event = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Bad payload")

    body_hash = hashlib.sha256(raw).hexdigest()
    if await session.scalar(select(WebhookEvent.id).where(WebhookEvent.body_hash == body_hash)):
        return {"ok": True, "duplicate": True}

    try:
        outcome = await billing.process_event(session, event)
        session.add(WebhookEvent(body_hash=body_hash, event=str(event.get("event"))[:64], outcome=outcome[:120]))
        await session.commit()                       # effects + ledger row commit atomically
    except IntegrityError:                           # concurrent duplicate delivery won the race
        await session.rollback()
        return {"ok": True, "duplicate": True}
    except Exception:  # noqa: BLE001
        await session.rollback()
        log.exception("webhook processing failed")
        raise HTTPException(500, "Processing failed")  # non-2xx makes Paystack retry later
    return {"ok": True}
