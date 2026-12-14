import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import history, orchestrator as orch
from ..audit import audit
from ..config import get_settings
from ..crypto import encrypt_secret
from ..db import SessionLocal, get_session
from ..deps import current_user, require_2fa, require_verified
from ..models import AccountStrategy, BotInstance, MT5Account, User, uid, utcnow
from ..ratelimit import rate_limit
from ..schemas import AccountCreate, AccountOut, CredentialsReplace, RiskSettings

router = APIRouter(prefix="/accounts", tags=["accounts"])
log = logging.getLogger("accounts")


async def _own(session: AsyncSession, user: User, account_id: str) -> MT5Account:
    acct = await session.get(MT5Account, account_id)
    if not acct or acct.user_id != user.id:  # same 404 for "not yours" and "doesn't exist"
        raise HTTPException(404, "Account not found")
    return acct


async def _verify_metaapi(account_id: str):
    """Background: connect through MetaApi to confirm the credentials work."""
    from ..brokers.metaapi_adapter import MetaApiAdapter
    async with SessionLocal() as session:
        acct = await session.get(MT5Account, account_id)
        if not acct:
            return
        ad = MetaApiAdapter(acct.metaapi_account_id)
        try:
            await ad.connect()
            info = await ad.account_info()
            acct.status, acct.last_error, acct.connected_at = "active", None, utcnow()
            acct.is_demo = (info.get("type") == "ACCOUNT_TRADE_MODE_DEMO") if isinstance(info, dict) else None
        except Exception as e:  # noqa: BLE001
            acct.status, acct.last_error = "failed", f"{type(e).__name__}"[:300]
        finally:
            try:
                await ad.disconnect()
            except Exception:  # noqa: BLE001
                pass
        await session.commit()


@router.post("", status_code=201, response_model=AccountOut,
             dependencies=[Depends(rate_limit("acct_create", 10, 3600))])
async def create_account(body: AccountCreate, request: Request, bg: BackgroundTasks,
                         user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    require_2fa(user)
    require_verified(user)
    count = await session.scalar(select(func.count()).select_from(MT5Account).where(MT5Account.user_id == user.id))
    if count >= get_settings().max_accounts_per_user:
        raise HTTPException(409, "Account limit reached")

    acct = MT5Account(id=uid(), user_id=user.id, provider=body.provider, login=body.login,
                      server=body.server, label=body.label, status="pending")
    password = body.password.get_secret_value()
    run_bg = False

    if body.provider == "metaapi":
        from ..brokers.metaapi_adapter import create_remote_account
        try:
            acct.metaapi_account_id = await create_remote_account(
                body.login, password, body.server, f"u{user.id[:8]}-{body.login}")
        except Exception:  # noqa: BLE001  (never echo vendor errors; they may contain input)
            log.exception("metaapi create failed")
            raise HTTPException(502, "Could not register the account with the broker gateway")
        run_bg = True
    else:
        acct.enc_password = encrypt_secret(password, f"account:{acct.id}")
        try:
            await orch.request_validate(session, acct)
        except orch.NoCapacity:
            raise HTTPException(503, "No trading capacity available right now. Try again shortly.")
    del password

    session.add(acct)
    await audit(session, "account.create", user.id, request, {"account_id": acct.id, "provider": acct.provider})
    await session.commit()
    if run_bg:
        bg.add_task(_verify_metaapi, acct.id)
    return acct


@router.get("", response_model=list[AccountOut])
async def list_accounts(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return (await session.scalars(select(MT5Account).where(MT5Account.user_id == user.id)
                                  .order_by(MT5Account.created_at))).all()


@router.get("/{account_id}", response_model=AccountOut)
async def get_account(account_id: str, user: User = Depends(current_user),
                      session: AsyncSession = Depends(get_session)):
    return await _own(session, user, account_id)


@router.put("/{account_id}/credentials", response_model=AccountOut)
async def replace_credentials(account_id: str, body: CredentialsReplace, request: Request,
                              user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    require_2fa(user)
    require_verified(user)
    acct = await _own(session, user, account_id)
    if acct.provider != "local":
        raise HTTPException(400, "Delete and re-add local accounts to change credentials")
    await orch.request_stop(session, acct.id)
    if body.login:
        acct.login = body.login
    if body.server:
        acct.server = body.server
    acct.enc_password = encrypt_secret(body.password.get_secret_value(), f"account:{acct.id}")
    try:
        await orch.request_validate(session, acct)
    except orch.NoCapacity:
        raise HTTPException(503, "No trading capacity available right now. Try again shortly.")
    await audit(session, "account.credentials_replaced", user.id, request, {"account_id": acct.id})
    await session.commit()
    return acct


@router.put("/{account_id}/risk", response_model=AccountOut)
async def set_risk(account_id: str, body: RiskSettings, request: Request,
                   user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    acct.risk = body.model_dump()  # takes effect the next time the bot starts
    await audit(session, "account.risk_updated", user.id, request, {"account_id": acct.id})
    await session.commit()
    return acct


@router.delete("/{account_id}", status_code=204)
async def delete_account(account_id: str, request: Request, user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)):
    acct = await _own(session, user, account_id)
    inst = await orch.get_instance(session, acct.id)
    worker_id = inst.worker_id if inst else None
    await orch.request_stop(session, acct.id)
    if worker_id:
        await orch.enqueue(session, worker_id, acct.id, "wipe")  # delete terminal dir on the VPS
    if acct.provider == "metaapi" and acct.metaapi_account_id:
        from ..brokers.metaapi_adapter import remove_remote_account
        try:
            await remove_remote_account(acct.metaapi_account_id)
        except Exception:  # noqa: BLE001
            log.exception("metaapi remove failed")
    await session.execute(delete(BotInstance).where(BotInstance.account_id == acct.id))
    await session.execute(delete(AccountStrategy).where(AccountStrategy.account_id == acct.id))
    await history.delete_account_history(session, acct.id)  # trades, equity and cash flows go with the account
    await session.delete(acct)
    await audit(session, "account.delete", user.id, request, {"account_id": account_id})
    await session.commit()
