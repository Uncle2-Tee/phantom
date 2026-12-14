from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from .. import history
from ..db import get_session
from ..deps import current_user
from ..models import User
from ..schemas import TradesPage
from .accounts import _own

router = APIRouter(prefix="/accounts", tags=["history"])
Range = Literal["1d", "7d", "30d", "90d", "all"]


@router.get("/{account_id}/equity")
async def equity(account_id: str, range: Range = "7d", user: User = Depends(current_user),
                 session: AsyncSession = Depends(get_session)):
    await _own(session, user, account_id)
    return await history.equity_series(session, account_id, range)


@router.get("/{account_id}/stats")
async def stats(account_id: str, range: Range = "30d", user: User = Depends(current_user),
                session: AsyncSession = Depends(get_session)):
    await _own(session, user, account_id)
    return await history.trade_stats(session, account_id, range)


@router.get("/{account_id}/trades", response_model=TradesPage)
async def trades(account_id: str, status: Literal["open", "closed"] = "closed",
                 limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0, le=100_000),
                 user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    await _own(session, user, account_id)
    return await history.list_trades(session, account_id, status, limit, offset)
