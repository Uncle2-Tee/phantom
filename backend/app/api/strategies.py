from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from quant import registry

from ..audit import audit
from ..db import get_session
from ..deps import current_user
from ..models import AccountStrategy, User
from ..schemas import StrategyIn, StrategyOut
from .accounts import _own

router = APIRouter(tags=["strategies"])


@router.get("/strategies")
async def catalog(user: User = Depends(current_user)):
    return {"strategies": registry.catalog(), "timeframes": list(registry.TIMEFRAMES), "instruments": registry.instruments(),
            "max_risk_pct": 2.0,
            "modes": [{"key": "manual", "title": "I choose the strategy"},
                      {"key": "auto", "title": "Recommend for me"}]}


@router.get("/accounts/{account_id}/strategy", response_model=StrategyOut | None)
async def get_strategy(account_id: str, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    await _own(session, user, account_id)
    return await session.get(AccountStrategy, account_id)


@router.put("/accounts/{account_id}/strategy", response_model=StrategyOut)
async def set_strategy(account_id: str, body: StrategyIn, request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    if body.mode == "auto":
        name, clean = "auto", {}                                    # the engine picks (and tunes nothing): defaults only
    else:
        if not body.strategy:
            raise HTTPException(422, "strategy is required when you choose the strategy yourself")
        name = body.strategy
        try:
            clean = registry.validate(name, body.params)            # same validation the worker will apply
        except ValueError as e:
            raise HTTPException(422, str(e))
    if acct.is_demo is not True and not body.confirm_live:
        raise HTTPException(409, "confirm_live_required")            # real money (or unknown): make it a deliberate act
    row = await session.get(AccountStrategy, account_id)
    if row is None:
        row = AccountStrategy(account_id=account_id)
        session.add(row)
    row.mode, row.strategy, row.symbol, row.timeframe, row.params = body.mode, name, body.symbol, body.timeframe, clean
    row.risk_pct, row.max_spread_points = body.risk_pct, body.max_spread_points
    await audit(session, "strategy.set", user.id, request,
                {"account_id": account_id, "mode": body.mode, "strategy": name, "symbol": body.symbol, "risk_pct": body.risk_pct,
                 "live": acct.is_demo is not True})
    await session.commit()
    return row


@router.delete("/accounts/{account_id}/strategy", status_code=204)
async def clear_strategy(account_id: str, request: Request, user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)):
    await _own(session, user, account_id)
    await session.execute(delete(AccountStrategy).where(AccountStrategy.account_id == account_id))
    await audit(session, "strategy.cleared", user.id, request, {"account_id": account_id})
    await session.commit()
