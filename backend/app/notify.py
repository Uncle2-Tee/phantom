"""Notifications: message templates, preference-aware queuing, and outbox delivery with retries.

Design
- Events call `alert()` / `system_email()` INSIDE their own transaction (outbox pattern).
- Payloads are sealed at rest and wiped after sending, so verification/reset links don't sit in the database.
- Alerts are rate-limited per (user, dedupe key): a bot flapping in and out of error can't flood anyone.
- A user who blocks the Telegram bot is detected from the 403 and switched off instead of retried forever.
"""
import html
import json
import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import mail, telegram
from .config import get_settings
from .crypto import open_app, seal_app
from .models import Notification, NotificationPref, TelegramAccount, User, uid, utcnow

log = logging.getLogger("notify")

# kind -> preference group (None = security mail / system message, not user-configurable)
GROUP = {"risk_pause": "risk_pause", "bot_error": "bot_error", "payment_failed": "billing", "plan_lapsed": "billing",
         "test": None, "verify_email": None, "password_reset": None, "password_changed": None, "telegram_linked": None,
         "telegram_help": None, "telegram_unlinked": None, "telegram_error": None}
GROUPS = ("risk_pause", "bot_error", "billing")
BACKOFF = (30, 120, 600, 3600)
MAX_ATTEMPTS = 5


# ------------------------------------------------------------------ templates
@dataclass
class Msg:
    subject: str
    paragraphs: list[str]
    cta: tuple[str, str] | None = None  # (label, url)


def _until(ctx) -> str:
    return ctx.get("until") or "the end of your paid period"


def build(kind: str, ctx: dict) -> Msg:
    app = get_settings().app_name
    acct = ctx.get("account", "your account")
    dash = get_settings().frontend_url.rstrip("/")
    if kind == "verify_email":
        return Msg(f"Confirm your email for {app}", [
            "Confirm this address to connect a trading account and receive alerts.",
            f"The link works once and expires in {ctx['hours']} hours. If you didn't sign up, ignore this email."],
            ("Confirm email", ctx["link"]))
    if kind == "password_reset":
        return Msg(f"Reset your {app} password", [
            f"Someone asked to reset the password for this account. The link works once and expires in {ctx['minutes']} minutes.",
            "If that wasn't you, ignore this email. Your password has not changed."], ("Choose a new password", ctx["link"]))
    if kind == "password_changed":
        return Msg(f"Your {app} password was changed", [
            "Your password was just changed and you were signed out everywhere.",
            "If this wasn't you, reset your password now and contact support."], ("Reset password", f"{dash}/forgot-password"))
    if kind == "risk_pause":
        reason = ctx.get("reason") or "a risk limit was hit"
        resume = ("It resumes automatically after 00:00 UTC." if "daily loss" in reason.lower()
                  else "It stays paused until you restart the bot.")
        return Msg(f"Bot paused on {acct}", [
            f"A risk limit stopped trading: {reason}.",
            f"Open positions were closed and new trades are blocked. {resume}"], ("Open dashboard", dash))
    if kind == "bot_error":
        reason = ctx.get("reason") or "unknown error"
        if ctx.get("will_retry"):
            tail = f"We're restarting it automatically (attempt {ctx['attempt']} of {ctx['max']})."
            subject = f"Bot problem on {acct}"
        else:
            tail = ("We've stopped retrying. Check the account and restart it from the dashboard. "
                    "Any positions it opened are still open at your broker.")
            subject = f"Bot stopped on {acct}"
        return Msg(subject, [f"The bot hit a problem: {reason}.", tail], ("Open dashboard", dash))
    if kind == "payment_failed":
        return Msg("Your payment didn't go through", [
            f"We couldn't take your latest {app} payment. Your plan stays active until {_until(ctx)} and we'll keep retrying.",
            "If it keeps failing, your bots will stop when that date passes."], ("Check billing", f"{dash}/billing"))
    if kind == "plan_lapsed":
        return Msg(f"Bot stopped on {acct}: plan ended", [
            "Your plan ended, so the bot was stopped.",
            "Open positions were not closed and are still open at your broker. Renew to run the bot again."],
            ("Renew plan", f"{dash}/billing"))
    if kind == "telegram_linked":
        return Msg("Telegram connected", [f"Alerts for {ctx.get('who', 'your account')} will arrive in this chat. Send /stop to turn them off."])
    if kind == "telegram_unlinked":
        return Msg("Telegram alerts turned off", ["You won't get alerts in this chat any more."])
    if kind == "telegram_error":
        return Msg("That didn't work", [ctx.get("text", "Something went wrong.")])
    if kind == "telegram_help":
        return Msg(f"{app} alerts", ["To connect this chat, open the dashboard, go to Security, then Alerts, and choose Connect Telegram.",
                                      "Send /stop here at any time to turn alerts off."])
    return Msg(f"{app} test alert", ["This is a test. If you can read it, alerts are working on this channel."])


def to_text(m: Msg) -> str:
    out = [m.subject, "", *[p + "\n" for p in m.paragraphs]]
    if m.cta:
        out.append(f"{m.cta[0]}: {m.cta[1]}")
    return "\n".join(out).strip() + "\n"


def to_html(m: Msg) -> str:
    e = html.escape
    paras = "".join(f'<p style="margin:0 0 14px;line-height:1.5">{e(p)}</p>' for p in m.paragraphs)
    btn = (f'<p><a href="{e(m.cta[1], quote=True)}" style="display:inline-block;background:#1f45d6;color:#fff;'
           f'padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:600">{e(m.cta[0])}</a></p>'
           f'<p style="color:#54646f;font-size:13px">Button not working? Paste this into your browser:<br>{e(m.cta[1])}</p>') if m.cta else ""
    return (f'<div style="font-family:system-ui,Segoe UI,Arial,sans-serif;max-width:520px;margin:auto;color:#15202a">'
            f'<h2 style="margin:0 0 16px">{e(m.subject)}</h2>{paras}{btn}</div>')


def _tg(s: str) -> str:
    """Telegram HTML mode needs only & < > escaped (html.escape would also rewrite apostrophes as &#x27;)."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_telegram(m: Msg) -> str:
    out = [f"<b>{_tg(m.subject)}</b>", "", *[_tg(p) for p in m.paragraphs]]
    if m.cta and m.cta[1].startswith("https://"):  # Telegram links should be https
        out += ["", f'<a href="{_tg(m.cta[1]).replace(chr(34), "&quot;")}">{_tg(m.cta[0])}</a>']
    return "\n".join(out)


# ------------------------------------------------------------------ preferences
def default_prefs() -> dict:
    return {g: {"email": True, "telegram": True} for g in GROUPS}


async def get_prefs(session: AsyncSession, user_id: str) -> dict:
    row = await session.get(NotificationPref, user_id)
    prefs = default_prefs()
    for g, v in (row.prefs if row else {}).items():
        if g in prefs and isinstance(v, dict):
            prefs[g].update({k: bool(v[k]) for k in ("email", "telegram") if k in v})
    return prefs


async def set_prefs(session: AsyncSession, user_id: str, prefs: dict) -> dict:
    clean = {g: {"email": bool(prefs[g]["email"]), "telegram": bool(prefs[g]["telegram"])} for g in GROUPS}
    row = await session.get(NotificationPref, user_id)
    if row:
        row.prefs = clean
    else:
        session.add(NotificationPref(user_id=user_id, prefs=clean))
    return clean


# ------------------------------------------------------------------ queuing
def _enqueue(session: AsyncSession, kind: str, ctx: dict, channel: str, *, user_id: str | None = None,
             address: str | None = None, dedupe_key: str | None = None) -> Notification:
    nid = uid()
    n = Notification(id=nid, user_id=user_id, channel=channel, kind=kind, address=address, dedupe_key=dedupe_key,
                     payload=seal_app(json.dumps({"kind": kind, "ctx": ctx}), f"notif:{nid}"))
    session.add(n)
    return n


async def alert(session: AsyncSession, user_id: str, kind: str, ctx: dict, *, dedupe_key: str | None = None,
                cooldown_s: int = 1800) -> list[str]:
    """Queue an alert on every channel the user has enabled. Returns the channels used."""
    if dedupe_key and await session.scalar(select(Notification.id).where(
            Notification.user_id == user_id, Notification.dedupe_key == dedupe_key,
            Notification.created_at > utcnow() - timedelta(seconds=cooldown_s)).limit(1)):
        return []
    user = await session.get(User, user_id)
    if not user or not user.is_active:
        return []
    group = GROUP.get(kind)
    prefs = await get_prefs(session, user_id)
    used: list[str] = []
    verified = user.email_verified or not get_settings().require_email_verification
    if verified and (group is None or prefs[group]["email"]):
        _enqueue(session, kind, ctx, "email", user_id=user_id, dedupe_key=dedupe_key)
        used.append("email")
    tg = await session.scalar(select(TelegramAccount).where(TelegramAccount.user_id == user_id, TelegramAccount.enabled.is_(True)))
    if tg and (group is None or prefs[group]["telegram"]):
        _enqueue(session, kind, ctx, "telegram", user_id=user_id, dedupe_key=dedupe_key)
        used.append("telegram")
    return used


def system_email(session: AsyncSession, user: User, kind: str, ctx: dict) -> None:
    """Security mail (verify, reset, password changed): always sent, to the address on file, ignoring preferences."""
    _enqueue(session, kind, ctx, "email", user_id=user.id, address=user.email)


def telegram_reply(session: AsyncSession, chat_id: str, kind: str, ctx: dict | None = None) -> None:
    _enqueue(session, kind, ctx or {}, "telegram", address=chat_id)


# ------------------------------------------------------------------ delivery
def _fail(n: Notification, err: str, *, permanent: bool = False, retry_after: int | None = None):
    n.last_error = err[:200]
    if permanent or n.attempts >= MAX_ATTEMPTS:
        n.status, n.payload = "dead", ""
    else:
        n.status = "pending"
        n.next_attempt_at = utcnow() + timedelta(seconds=retry_after or BACKOFF[min(n.attempts - 1, len(BACKOFF) - 1)])


async def _send_one(session: AsyncSession, n: Notification):
    try:
        data = json.loads(open_app(n.payload, f"notif:{n.id}"))
        msg = build(data["kind"], data["ctx"])
        user = await session.get(User, n.user_id) if n.user_id else None
        if n.channel == "email":
            to = n.address or (user.email if user else None)
            if not to:
                return _fail(n, "no address", permanent=True)
            await mail.send_email(to, msg.subject, to_text(msg), to_html(msg))
        else:
            chat = n.address
            if not chat and user:
                tg = await session.scalar(select(TelegramAccount).where(
                    TelegramAccount.user_id == user.id, TelegramAccount.enabled.is_(True)))
                chat = tg.chat_id if tg else None
            if not chat:
                return _fail(n, "telegram not linked", permanent=True)
            await telegram.send_message(chat, to_telegram(msg))
        n.status, n.sent_at, n.payload, n.last_error = "sent", utcnow(), "", None
    except mail.MailError as e:
        _fail(n, str(e), permanent=e.permanent)
    except telegram.TelegramError as e:
        if e.blocked and (n.address or n.user_id):  # user blocked the bot or deleted the chat: stop trying
            q = update(TelegramAccount)
            q = q.where(TelegramAccount.chat_id == n.address) if n.address else q.where(TelegramAccount.user_id == n.user_id)
            await session.execute(q.values(enabled=False))
        _fail(n, str(e), permanent=e.permanent, retry_after=e.retry_after)
    except Exception as e:  # noqa: BLE001  (class name only: messages may carry addresses or URLs)
        log.exception("notification %s failed", n.id)
        _fail(n, type(e).__name__)


async def deliver_due(session: AsyncSession, limit: int = 20) -> int:
    now = utcnow()
    # a worker that died mid-send leaves rows in 'sending'; put them back (at-least-once delivery)
    await session.execute(update(Notification).where(
        Notification.status == "sending", Notification.next_attempt_at < now - timedelta(minutes=5)).values(status="pending"))
    rows = (await session.scalars(select(Notification).where(
        Notification.status == "pending", Notification.next_attempt_at <= now)
        .order_by(Notification.created_at).limit(limit))).all()
    for n in rows:
        n.status, n.next_attempt_at, n.attempts = "sending", now, n.attempts + 1
    await session.commit()
    for n in rows:
        await _send_one(session, n)
        await session.commit()
    return len(rows)


_last_prune = 0.0


async def prune(session: AsyncSession, every_s: int = 3600):
    import time
    global _last_prune
    if time.monotonic() - _last_prune < every_s:
        return
    _last_prune = time.monotonic()
    await session.execute(delete(Notification).where(
        Notification.status.in_(("sent", "dead")), Notification.created_at < utcnow() - timedelta(days=30)))
    await session.commit()
