import hmac
import logging
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import notify
from ..audit import audit
from ..config import get_settings
from ..db import get_session
from ..deps import current_user
from ..models import TelegramAccount, TelegramLinkCode, User, utcnow
from ..ratelimit import rate_limit
from ..schemas import PrefsIn, TestAlertIn
from ..security import hash_token

router = APIRouter(tags=["notifications"])
log = logging.getLogger("notifications")
LINK_TTL_MIN = 15
MAX_UPDATE_BYTES = 64 * 1024


def mask_email(e: str) -> str:
    name, _, dom = e.partition("@")
    return f"{name[:1]}***@{dom}"


@router.get("/notifications")
async def overview(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    s = get_settings()
    tg = await session.scalar(select(TelegramAccount).where(TelegramAccount.user_id == user.id))
    return {
        "email": {"address": user.email, "verified": user.email_verified},
        "telegram": {"available": bool(s.telegram_bot_username and s.telegram_webhook_secret),
                     "linked": tg is not None, "enabled": bool(tg and tg.enabled),
                     "username": tg.username if tg else None},
        "prefs": await notify.get_prefs(session, user.id),
    }


@router.put("/notifications/prefs")
async def save_prefs(body: PrefsIn, request: Request, user: User = Depends(current_user),
                     session: AsyncSession = Depends(get_session)):
    prefs = await notify.set_prefs(session, user.id, body.model_dump())
    await audit(session, "notifications.prefs_updated", user.id, request)
    await session.commit()
    return prefs


@router.post("/notifications/telegram/link", dependencies=[Depends(rate_limit("tg_link", 10, 3600))])
async def telegram_link(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    s = get_settings()
    if not (s.telegram_bot_username and s.telegram_webhook_secret):
        raise HTTPException(503, "Telegram alerts aren't set up on this server yet.")
    await session.execute(update(TelegramLinkCode).where(
        TelegramLinkCode.user_id == user.id, TelegramLinkCode.used_at.is_(None)).values(used_at=utcnow()))
    code = secrets.token_urlsafe(24)  # 32 chars of A-Za-z0-9_-, inside Telegram's 64-char start-parameter limit
    session.add(TelegramLinkCode(user_id=user.id, code_hash=hash_token(code),
                                 expires_at=utcnow() + timedelta(minutes=LINK_TTL_MIN)))
    await session.commit()
    return {"url": f"https://t.me/{s.telegram_bot_username}?start={code}", "expires_in": LINK_TTL_MIN * 60}


@router.delete("/notifications/telegram", status_code=204)
async def telegram_unlink(request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    await session.execute(delete(TelegramAccount).where(TelegramAccount.user_id == user.id))
    await audit(session, "notifications.telegram_unlinked", user.id, request)
    await session.commit()


@router.post("/notifications/test", dependencies=[Depends(rate_limit("tg_test", 6, 600))])
async def test_alert(body: TestAlertIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    if body.channel == "email":
        if not user.email_verified and get_settings().require_email_verification:
            raise HTTPException(409, "Verify your email address first.")
        notify._enqueue(session, "test", {}, "email", user_id=user.id, address=user.email)
    else:
        tg = await session.scalar(select(TelegramAccount).where(TelegramAccount.user_id == user.id, TelegramAccount.enabled.is_(True)))
        if not tg:
            raise HTTPException(409, "Connect Telegram first.")
        notify._enqueue(session, "test", {}, "telegram", user_id=user.id, address=tg.chat_id)
    await session.commit()
    return {"queued": True}


# ------------------------------------------------------------------ Telegram webhook
async def _link(session: AsyncSession, chat: dict, sender: dict, code: str):
    chat_id = str(chat["id"])
    row = await session.scalar(select(TelegramLinkCode).where(TelegramLinkCode.code_hash == hash_token(code)))
    if not row or row.used_at is not None or row.expires_at < utcnow():
        return notify.telegram_reply(session, chat_id, "telegram_error", {"text": "That link has expired. Make a new one in the dashboard."})
    res = await session.execute(update(TelegramLinkCode).where(
        TelegramLinkCode.id == row.id, TelegramLinkCode.used_at.is_(None)).values(used_at=utcnow()))
    if res.rowcount != 1:
        return
    other = await session.scalar(select(TelegramAccount).where(TelegramAccount.chat_id == chat_id))
    if other and other.user_id != row.user_id:
        return notify.telegram_reply(session, chat_id, "telegram_error", {
            "text": "This chat is already connected to another account. Send /stop here first, then try again."})
    mine = await session.scalar(select(TelegramAccount).where(TelegramAccount.user_id == row.user_id))
    uname = (sender.get("username") or "")[:64] or None
    if mine:
        mine.chat_id, mine.username, mine.enabled, mine.linked_at = chat_id, uname, True, utcnow()
    else:
        session.add(TelegramAccount(user_id=row.user_id, chat_id=chat_id, username=uname))
    user = await session.get(User, row.user_id)
    notify.telegram_reply(session, chat_id, "telegram_linked", {"who": mask_email(user.email)})


async def _on_message(session: AsyncSession, msg: dict):
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or "id" not in chat:
        return  # alerts only ever go to a person's private chat, never a group
    head, _, arg = (msg.get("text") or "").strip().partition(" ")
    cmd = head.split("@")[0].lower()
    if cmd == "/start" and arg.strip():
        await _link(session, chat, msg.get("from") or {}, arg.strip()[:64])
    elif cmd in ("/start", "/help"):
        notify.telegram_reply(session, str(chat["id"]), "telegram_help")
    elif cmd == "/stop":
        res = await session.execute(delete(TelegramAccount).where(TelegramAccount.chat_id == str(chat["id"])))
        if res.rowcount:
            notify.telegram_reply(session, str(chat["id"]), "telegram_unlinked")


@router.post("/webhooks/telegram")
async def telegram_webhook(request: Request, session: AsyncSession = Depends(get_session)):
    secret = get_settings().telegram_webhook_secret
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not secret or not hmac.compare_digest(secret, got):  # fail closed if unset
        raise HTTPException(401, "Unauthorized")
    raw = await request.body()
    if len(raw) > MAX_UPDATE_BYTES:
        raise HTTPException(413, "Too large")
    try:
        update_ = await request.json()
    except ValueError:
        raise HTTPException(400, "Bad payload")
    try:
        if "message" in update_:
            await _on_message(session, update_["message"] or {})
        mcm = update_.get("my_chat_member")
        if mcm and (mcm.get("new_chat_member") or {}).get("status") in ("kicked", "left"):
            await session.execute(update(TelegramAccount).where(
                TelegramAccount.chat_id == str((mcm.get("chat") or {}).get("id"))).values(enabled=False))
        await session.commit()
    except Exception:  # noqa: BLE001  never let a bad update make Telegram retry forever
        await session.rollback()
        log.exception("telegram update failed")
    return {"ok": True}
