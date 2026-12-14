import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import get_session
from .models import User, utcnow
from .security import decode_access_token

_bearer = HTTPBearer(auto_error=False)


async def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                       session: AsyncSession = Depends(get_session)) -> User:
    if not creds:
        raise HTTPException(401, "Not authenticated")
    try:
        payload = decode_access_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token")
    user = await session.get(User, payload["sub"])
    if not user or not user.is_active:
        raise HTTPException(401, "Invalid token")
    return user


def require_2fa(user: User):
    if get_settings().require_2fa_for_accounts and not user.totp_enabled:
        raise HTTPException(403, "Enable two-factor authentication before connecting an account")


def require_subscription(user: User):
    if not get_settings().enforce_subscription:
        return
    ends = user.subscription_ends_at
    if user.subscription_status != "active" or (ends and ends < utcnow()):
        raise HTTPException(402, "An active subscription is required")


def require_verified(user: User):
    if get_settings().require_email_verification and not user.email_verified:
        raise HTTPException(403, "email_not_verified")
