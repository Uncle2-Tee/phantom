"""Internal API: served ONLY by the internal service (APP_ROLE=internal|all).
Bind it to a private network / VPN, terminate TLS (ideally mTLS) in front of it."""
import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import orchestrator as orch
from ..audit import audit
from ..config import get_settings
from ..crypto import decrypt_secret
from ..db import get_session
from quant import registry
from ..models import AccountStrategy, Command, MT5Account, User, Worker, utcnow
from .. import billing, telegram
from ..schemas import GlobalPauseIn, GrantIn, SyncIn, WebhookUrlIn, WorkerCreate

router = APIRouter(prefix="/internal", tags=["internal"])


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


async def worker_auth(authorization: str = Header(default=""),
                      session: AsyncSession = Depends(get_session)) -> Worker:
    """Header: Authorization: Bearer <worker_id>.<secret>"""
    scheme, _, token = authorization.partition(" ")
    wid, _, secret = token.partition(".")
    bad = HTTPException(401, "Unauthorized")
    if scheme.lower() != "bearer" or not wid or not secret:
        raise bad
    w = await session.get(Worker, wid)
    if not w or not w.enabled or not hmac.compare_digest(w.token_hash, _sha(secret)):
        raise bad
    return w


async def admin_auth(x_admin_key: str = Header(default="")):
    key = get_settings().admin_api_key
    if not key or not hmac.compare_digest(key, x_admin_key):
        raise HTTPException(401, "Unauthorized")


# ----------------------------------------------------------- admin
@router.post("/admin/workers", status_code=201, dependencies=[Depends(admin_auth)])
async def create_worker(body: WorkerCreate, session: AsyncSession = Depends(get_session)):
    secret = secrets.token_urlsafe(40)
    w = Worker(name=body.name, capacity=body.capacity, token_hash=_sha(secret))
    session.add(w)
    await session.commit()
    # The token is shown ONCE. Store it in the agent's environment as WORKER_TOKEN.
    return {"worker_id": w.id, "token": f"{w.id}.{secret}"}


@router.post("/admin/global-pause", dependencies=[Depends(admin_auth)])
async def global_pause(body: GlobalPauseIn, session: AsyncSession = Depends(get_session)):
    """Platform-wide kill switch: agents stop every bot on their next sync."""
    await orch.set_flag(session, "global_pause", "1" if body.enabled else "0")
    await audit(session, "admin.global_pause", None, None, {"enabled": body.enabled})
    await session.commit()
    return {"global_pause": body.enabled}


@router.post("/admin/grant", dependencies=[Depends(admin_auth)])
async def grant(body: GrantIn, session: AsyncSession = Depends(get_session)):
    """Give a user paid access by hand (comps, support, mobile-money payments outside Paystack)."""
    user = await session.scalar(select(User).where(User.email == body.email.lower()))
    if not user:
        raise HTTPException(404, "User not found")
    sub = await billing.admin_grant(session, user, body.days)
    await session.commit()
    return {"email": user.email, "access_until": sub.access_until}


@router.post("/admin/telegram/webhook", dependencies=[Depends(admin_auth)])
async def telegram_set_webhook(body: WebhookUrlIn):
    """Point Telegram at the PUBLIC API's /webhooks/telegram (with our secret token)."""
    try:
        await telegram.set_webhook(body.url)
        me = await telegram.get_me()
    except telegram.TelegramError as e:
        raise HTTPException(502, str(e))
    return {"ok": True, "bot": me.get("username")}


# ----------------------------------------------------------- agent
@router.post("/agent/sync")
async def sync(body: SyncIn, worker: Worker = Depends(worker_auth),
               session: AsyncSession = Depends(get_session)):
    return await orch.process_sync(session, worker, body)


@router.post("/agent/commands/{command_id}/credentials")
async def claim_credentials(command_id: str, request: Request, response: Response,
                            worker: Worker = Depends(worker_auth),
                            session: AsyncSession = Depends(get_session)):
    """Single-use: releases decrypted credentials to the worker the command was issued to."""
    cmd = await session.get(Command, command_id)
    if (not cmd or cmd.worker_id != worker.id or cmd.type not in ("start", "validate")
            or cmd.status != "delivered"):
        raise HTTPException(409, "Command not claimable")
    if cmd.created_at < utcnow() - timedelta(seconds=get_settings().command_ttl_seconds):
        raise HTTPException(409, "Command expired")
    acct = await session.get(MT5Account, cmd.account_id)
    if not acct or acct.provider != "local" or not acct.enc_password:
        raise HTTPException(404, "Account not found")

    cmd.status = "claimed"  # burn the ticket before decrypting
    await audit(session, "credentials.released", acct.user_id, request,
                {"account_id": acct.id, "worker": worker.id, "command": cmd.type})
    await session.commit()

    password = decrypt_secret(acct.enc_password, f"account:{acct.id}")
    response.headers["Cache-Control"] = "no-store"
    strat = None
    row = await session.get(AccountStrategy, acct.id) if cmd.type == "start" else None
    if row:
        try:  # re-validate: the catalog may have changed since it was saved. A bad config must mean "don't trade", never "trade wrongly"
            auto = row.mode == "auto"
            strat = {"mode": "auto" if auto else "manual", "name": "auto" if auto else row.strategy,
                     "symbol": row.symbol, "timeframe": row.timeframe,
                     "params": {} if auto else registry.validate(row.strategy, row.params),
                     "risk_pct": min(row.risk_pct, 2.0), "max_spread_points": row.max_spread_points}
        except ValueError:
            strat = None
    return {"account_id": acct.id, "login": acct.login, "server": acct.server,
            "password": password, "risk": acct.risk, "strategy": strat}
