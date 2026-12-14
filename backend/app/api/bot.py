from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from .. import orchestrator as orch
from ..audit import audit
from ..db import get_session
from ..deps import current_user, require_subscription, require_verified
from ..models import MT5Account, User
from ..ratelimit import rate_limit
from ..schemas import BotStatusOut
from .accounts import _own

router = APIRouter(prefix="/bot", tags=["bot"])


@router.post("/{account_id}/start", status_code=202, response_model=BotStatusOut,
             dependencies=[Depends(rate_limit("bot_ctl", 20, 60))])
async def start(account_id: str, request: Request, user: User = Depends(current_user),
                session: AsyncSession = Depends(get_session)):
    require_verified(user)
    require_subscription(user)
    acct: MT5Account = await _own(session, user, account_id)
    if acct.status != "active":
        raise HTTPException(409, "Account is not validated yet")
    if acct.provider != "local":
        raise HTTPException(501, "The local strategy runner is not implemented yet")
    try:
        inst = await orch.request_start(session, acct)
    except orch.NoCapacity as e:
        raise HTTPException(503, str(e) or "No trading capacity available right now")
    await audit(session, "bot.start", user.id, request, {"account_id": acct.id})
    await session.commit()
    return inst


@router.post("/{account_id}/stop", status_code=202, response_model=BotStatusOut,
             dependencies=[Depends(rate_limit("bot_ctl", 20, 60))])
async def stop(account_id: str, request: Request, close_all: bool = False,
               user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    inst = await orch.request_stop(session, acct.id, close_all=close_all)
    if not inst:
        inst = await orch.ensure_instance(session, acct.id)
    await audit(session, "bot.stop", user.id, request, {"account_id": acct.id, "close_all": close_all})
    await session.commit()
    return inst


@router.post("/{account_id}/close-all", status_code=202,
             dependencies=[Depends(rate_limit("bot_ctl", 20, 60))])
async def close_all(account_id: str, request: Request, user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    if not await orch.request_close_all(session, acct.id):
        raise HTTPException(409, "Bot is not running")
    await audit(session, "bot.close_all", user.id, request, {"account_id": acct.id})
    await session.commit()
    return {"queued": True}


@router.get("/{account_id}/status", response_model=BotStatusOut)
async def status(account_id: str, user: User = Depends(current_user),
                 session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    return await orch.ensure_instance(session, acct.id)
