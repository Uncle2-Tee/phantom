"""Thin Paystack REST client + webhook signature check. Secrets never appear in logs or errors."""
import hashlib
import hmac

import httpx

from .config import get_settings

BASE = "https://api.paystack.co"


class PaystackError(Exception):
    pass


def verify_signature(raw_body: bytes, header: str | None) -> bool:
    """x-paystack-signature = hex HMAC-SHA512 of the RAW request body, keyed with the secret key."""
    key = get_settings().paystack_secret_key
    if not key or not header:
        return False
    expected = hmac.new(key.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, header.strip().lower())


async def _call(method: str, path: str, json: dict | None = None) -> dict:
    key = get_settings().paystack_secret_key
    if not key:
        raise PaystackError("billing is not configured")
    try:
        async with httpx.AsyncClient(base_url=BASE, timeout=15,
                                     headers={"Authorization": f"Bearer {key}"}) as c:
            r = await c.request(method, path, json=json)
        body = r.json()
    except (httpx.HTTPError, ValueError):
        raise PaystackError("could not reach the payment provider")
    if r.status_code >= 400 or not body.get("status"):
        raise PaystackError(str(body.get("message", "payment provider error"))[:200])
    return body["data"]


async def initialize_transaction(email: str, plan_code: str, reference: str, callback_url: str, metadata: dict) -> dict:
    # With `plan` set, Paystack uses the plan's amount; the first successful charge creates the subscription.
    return await _call("POST", "/transaction/initialize", {
        "email": email, "plan": plan_code, "reference": reference,
        "callback_url": callback_url, "metadata": metadata})


async def verify_transaction(reference: str) -> dict:
    return await _call("GET", f"/transaction/verify/{reference}")


async def disable_subscription(code: str, email_token: str) -> None:
    await _call("POST", "/subscription/disable", {"code": code, "token": email_token})
