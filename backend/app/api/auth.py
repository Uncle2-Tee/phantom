from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from datetime import timedelta as _td
from sqlalchemy.ext.asyncio import AsyncSession

from .. import notify, tokens
from ..audit import audit
from ..config import get_settings
from ..crypto import open_app, seal_app
from ..db import get_session
from ..deps import current_user
from ..models import RefreshToken, User, utcnow
from ..ratelimit import rate_limit
from ..schemas import (ForgotIn, LoginIn, RegisterIn, ResetIn, TokenIn, TokenOut, TotpEnableIn, TotpSetupOut, UserOut)
from ..security import (create_access_token, hash_password, hash_token, new_refresh_token,
                        new_totp_secret, totp_uri, verify_password, verify_totp)

from ..netutil import client_ip

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE = "refresh_token"
MAX_FAILS, LOCK_MIN = 5, 15
_DUMMY_HASH = hash_password("dummy-password-for-timing-equalisation")


async def _issue(session: AsyncSession, user: User, request: Request, response: Response) -> str:
    s = get_settings()
    raw, hashed = new_refresh_token()
    session.add(RefreshToken(user_id=user.id, token_hash=hashed, ip=client_ip(request),
                             expires_at=utcnow() + timedelta(days=s.refresh_ttl_days)))
    response.set_cookie(COOKIE, raw, max_age=s.refresh_ttl_days * 86400, httponly=True,
                        secure=s.cookie_secure, samesite="strict", path=s.cookie_path)
    return create_access_token(user.id)


def _link(path: str, token: str) -> str:
    return f"{get_settings().frontend_url.rstrip('/')}{path}?token={token}"


async def _send_verification(session: AsyncSession, user: User) -> None:
    ttl = get_settings().email_verify_ttl_hours
    raw = await tokens.issue(session, user.id, "verify", _td(hours=ttl))
    notify.system_email(session, user, "verify_email", {"link": _link("/verify-email", raw), "hours": ttl})


@router.post("/register", status_code=201, response_model=UserOut,
             dependencies=[Depends(rate_limit("register", 5, 3600))])
async def register(body: RegisterIn, request: Request, session: AsyncSession = Depends(get_session)):
    email = body.email.lower()
    if await session.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Email already registered")
    user = User(email=email, password_hash=hash_password(body.password))
    session.add(user)
    await session.flush()
    await audit(session, "auth.register", user.id, request)
    await _send_verification(session, user)
    await session.commit()
    return user


@router.post("/login", response_model=TokenOut, dependencies=[Depends(rate_limit("login", 10, 60))])
async def login(body: LoginIn, request: Request, response: Response,
                session: AsyncSession = Depends(get_session)):
    bad = HTTPException(401, "Invalid credentials")
    user = await session.scalar(select(User).where(User.email == body.email.lower()))
    if not user:
        verify_password(_DUMMY_HASH, body.password)  # equalise timing
        raise bad
    if user.locked_until and user.locked_until > utcnow():
        raise HTTPException(429, "Account temporarily locked. Try again later.")

    async def fail(detail: str = "Invalid credentials"):
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILS:
            user.locked_until, user.failed_logins = utcnow() + timedelta(minutes=LOCK_MIN), 0
            await audit(session, "auth.locked", user.id, request)
        await audit(session, "auth.login_failed", user.id, request)
        await session.commit()
        raise HTTPException(401, detail)

    if not user.is_active or not verify_password(user.password_hash, body.password):
        await fail()
    if user.totp_enabled:
        if not body.totp_code:
            raise HTTPException(401, "totp_required")
        if not verify_totp(open_app(user.totp_secret_enc, f"totp:{user.id}"), body.totp_code):
            await fail("invalid_totp")

    user.failed_logins, user.locked_until = 0, None
    token = await _issue(session, user, request, response)
    await audit(session, "auth.login", user.id, request)
    await session.commit()
    return TokenOut(access_token=token)


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(rate_limit("refresh", 30, 60))])
async def refresh(request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    raw = request.cookies.get(COOKIE)
    if not raw:
        raise HTTPException(401, "No refresh token")
    rt = await session.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)))
    if not rt:
        raise HTTPException(401, "Invalid refresh token")
    if rt.revoked:
        # Reuse of a rotated token => likely theft. Kill every session for this user.
        await session.execute(update(RefreshToken).where(RefreshToken.user_id == rt.user_id).values(revoked=True))
        await audit(session, "auth.refresh_reuse_detected", rt.user_id, request)
        await session.commit()
        raise HTTPException(401, "Invalid refresh token")
    user = await session.get(User, rt.user_id)
    if rt.expires_at < utcnow() or not user or not user.is_active:
        raise HTTPException(401, "Expired refresh token")
    rt.revoked = True  # rotation
    token = await _issue(session, user, request, response)
    await session.commit()
    return TokenOut(access_token=token)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, session: AsyncSession = Depends(get_session)):
    raw = request.cookies.get(COOKIE)
    if raw:
        await session.execute(update(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)).values(revoked=True))
        await session.commit()
    response.delete_cookie(COOKIE, path=get_settings().cookie_path)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(current_user)):
    return user


@router.post("/2fa/setup", response_model=TotpSetupOut)
async def totp_setup(request: Request, user: User = Depends(current_user),
                     session: AsyncSession = Depends(get_session)):
    if user.totp_enabled:
        raise HTTPException(409, "2FA already enabled")
    secret = new_totp_secret()
    user.totp_secret_enc = seal_app(secret, f"totp:{user.id}")
    await audit(session, "auth.2fa_setup", user.id, request)
    await session.commit()
    return TotpSetupOut(secret=secret, otpauth_uri=totp_uri(secret, user.email))


@router.post("/2fa/enable", status_code=204)
async def totp_enable(body: TotpEnableIn, request: Request, user: User = Depends(current_user),
                      session: AsyncSession = Depends(get_session)):
    if not user.totp_secret_enc:
        raise HTTPException(400, "Run 2FA setup first")
    if not verify_totp(open_app(user.totp_secret_enc, f"totp:{user.id}"), body.code):
        raise HTTPException(400, "Invalid code")
    user.totp_enabled = True
    await audit(session, "auth.2fa_enabled", user.id, request)
    await session.commit()


# ---------------------------------------------------------------- email verification
@router.post("/verify-email", dependencies=[Depends(rate_limit("verify_email", 20, 3600))])
async def verify_email(body: TokenIn, request: Request, session: AsyncSession = Depends(get_session)):
    """No login needed: people often open the link on a different device than they signed up on."""
    tok = await tokens.consume(session, body.token, "verify")
    if not tok:
        raise HTTPException(400, "This link is invalid or has expired.")
    user = await session.get(User, tok.user_id)
    user.email_verified = True
    await audit(session, "auth.email_verified", user.id, request)
    await session.commit()
    return {"ok": True}


@router.post("/resend-verification", dependencies=[Depends(rate_limit("resend_verify", 10, 3600))])
async def resend_verification(request: Request, user: User = Depends(current_user),
                              session: AsyncSession = Depends(get_session)):
    if user.email_verified:
        return {"ok": True, "already_verified": True}
    if await tokens.recent_count(session, user.id, "verify", _td(hours=1)) >= 3:
        raise HTTPException(429, "You've asked for several emails. Check your inbox and spam folder, or try again in an hour.")
    await _send_verification(session, user)
    await audit(session, "auth.verification_resent", user.id, request)
    await session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- password reset
@router.post("/forgot-password", dependencies=[Depends(rate_limit("forgot", 5, 3600))])
async def forgot_password(body: ForgotIn, request: Request, session: AsyncSession = Depends(get_session)):
    """Always answers the same way, so it can't be used to discover which emails have accounts."""
    user = await session.scalar(select(User).where(User.email == body.email.lower()))
    if user and user.is_active and await tokens.recent_count(session, user.id, "reset", _td(hours=1)) < 3:
        ttl = get_settings().password_reset_ttl_minutes
        raw = await tokens.issue(session, user.id, "reset", _td(minutes=ttl))
        notify.system_email(session, user, "password_reset", {"link": _link("/reset-password", raw), "minutes": ttl})
        await audit(session, "auth.reset_requested", user.id, request)
        await session.commit()
    return {"ok": True}


@router.post("/reset-password", dependencies=[Depends(rate_limit("reset", 10, 3600))])
async def reset_password(body: ResetIn, request: Request, session: AsyncSession = Depends(get_session)):
    tok = await tokens.consume(session, body.token, "reset")
    if not tok:
        raise HTTPException(400, "This link is invalid or has expired. Ask for a new one.")
    user = await session.get(User, tok.user_id)
    if not user or not user.is_active:
        raise HTTPException(400, "This link is invalid or has expired. Ask for a new one.")
    user.password_hash = hash_password(body.password)
    user.failed_logins, user.locked_until = 0, None
    user.email_verified = True  # they just proved they control the inbox
    # everything signed in with the old password is signed out; 2FA (if on) still applies at next login
    await session.execute(update(RefreshToken).where(RefreshToken.user_id == user.id).values(revoked=True))
    await tokens.retire_all(session, user.id, "reset")
    notify.system_email(session, user, "password_changed", {})
    await audit(session, "auth.password_reset", user.id, request)
    await session.commit()
    return {"ok": True}
