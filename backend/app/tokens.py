"""Single-use email tokens (verify / reset). Only the SHA-256 of a token is stored; the raw value exists in the email."""
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import EmailToken, utcnow
from .security import hash_token


async def issue(session: AsyncSession, user_id: str, purpose: str, ttl: timedelta) -> str:
    """Mint a token and retire any earlier unused ones of the same purpose (only the newest link works)."""
    await session.execute(update(EmailToken).where(
        EmailToken.user_id == user_id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None)).values(used_at=utcnow()))
    raw = secrets.token_urlsafe(32)
    session.add(EmailToken(user_id=user_id, purpose=purpose, token_hash=hash_token(raw), expires_at=utcnow() + ttl))
    return raw


async def recent_count(session: AsyncSession, user_id: str, purpose: str, within: timedelta) -> int:
    rows = await session.scalars(select(EmailToken.id).where(
        EmailToken.user_id == user_id, EmailToken.purpose == purpose, EmailToken.created_at > utcnow() - within))
    return len(rows.all())


async def consume(session: AsyncSession, raw: str, purpose: str) -> EmailToken | None:
    """Atomically mark a token used. Two simultaneous clicks: exactly one wins."""
    tok = await session.scalar(select(EmailToken).where(EmailToken.token_hash == hash_token(raw), EmailToken.purpose == purpose))
    if not tok or tok.used_at is not None or tok.expires_at < utcnow():
        return None
    res = await session.execute(update(EmailToken).where(EmailToken.id == tok.id, EmailToken.used_at.is_(None)).values(used_at=utcnow()))
    return tok if res.rowcount == 1 else None


async def retire_all(session: AsyncSession, user_id: str, purpose: str) -> None:
    await session.execute(update(EmailToken).where(
        EmailToken.user_id == user_id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None)).values(used_at=utcnow()))
