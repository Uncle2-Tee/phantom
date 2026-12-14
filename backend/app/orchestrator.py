"""Orchestrator: schedules bots onto Windows workers and keeps them healthy.

Design: workers are PULL-based. Each agent calls /internal/agent/sync every few seconds
(outbound HTTPS only, so VPS needs no inbound ports). The public API only writes `Command`
rows; it never talks to workers or decrypts credentials.
"""
import logging
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from . import history, notify
from .models import AuditLog, BotInstance, Command, MT5Account, SystemFlag, User, Worker, utcnow
from .schemas import CommandResult, SyncIn, TerminalState

log = logging.getLogger("orchestrator")
ACTIVE = ("starting", "running", "paused_risk", "stopping")
OPEN_CMD = ("pending", "delivered", "claimed")


# ------------------------------------------------------------------ helpers
async def get_flag(session: AsyncSession, key: str) -> str | None:
    f = await session.get(SystemFlag, key)
    return f.value if f else None


async def set_flag(session: AsyncSession, key: str, value: str):
    f = await session.get(SystemFlag, key)
    if f:
        f.value = value
    else:
        session.add(SystemFlag(key=key, value=value))


async def get_instance(session: AsyncSession, account_id: str) -> BotInstance | None:
    return await session.scalar(select(BotInstance).where(BotInstance.account_id == account_id))


async def ensure_instance(session: AsyncSession, account_id: str) -> BotInstance:
    inst = await get_instance(session, account_id)
    if not inst:
        inst = BotInstance(account_id=account_id)
        session.add(inst)
        await session.flush()
    return inst


async def has_open_command(session, worker_id: str, account_id: str, type_: str) -> bool:
    return (await session.scalar(
        select(func.count()).select_from(Command).where(
            Command.worker_id == worker_id, Command.account_id == account_id,
            Command.type == type_, Command.status.in_(OPEN_CMD)))) > 0


async def enqueue(session, worker_id: str, account_id: str, type_: str) -> Command:
    cmd = Command(worker_id=worker_id, account_id=account_id, type=type_)
    session.add(cmd)
    return cmd


async def pick_worker(session: AsyncSession, exclude: str | None = None) -> Worker | None:
    s = get_settings()
    cutoff = utcnow() - timedelta(seconds=s.worker_stale_seconds)
    workers = (await session.scalars(select(Worker).where(
        Worker.enabled.is_(True), Worker.status == "online", Worker.last_seen >= cutoff))).all()
    rows = (await session.execute(
        select(BotInstance.worker_id, func.count()).where(
            BotInstance.status.in_(ACTIVE), BotInstance.worker_id.isnot(None))
        .group_by(BotInstance.worker_id))).all()
    load = dict(rows)
    best, best_free = None, 0
    for w in workers:
        if exclude and w.id == exclude:
            continue
        usable = int(w.capacity * (1 - s.capacity_headroom)) or 1
        free = usable - load.get(w.id, 0)
        if free > best_free:
            best, best_free = w, free
    return best


# ------------------------------------------------------------------ alerts
async def _owner(session: AsyncSession, account_id: str) -> tuple[str | None, str]:
    a = await session.get(MT5Account, account_id)
    return (a.user_id, a.label or f"{a.login} on {a.server}") if a else (None, "")


def _short(s: str | None, n: int = 160) -> str:
    return " ".join((s or "").split())[:n]


async def notify_bot_error(session: AsyncSession, inst: BotInstance, reason: str | None, final: bool = False):
    """Called on the transition INTO the error state (not every cycle), so it can't nag.
    Non-final errors are rate-limited to one per 30 min; the 'gave up' message is separate and always gets through."""
    user_id, name = await _owner(session, inst.account_id)
    if not user_id:
        return
    mx = get_settings().max_restarts
    retry = (not final) and inst.restart_count < mx
    await notify.alert(
        session, user_id, "bot_error",
        {"account": name, "reason": _short(reason) or "unknown error", "will_retry": retry,
         "attempt": inst.restart_count + 1, "max": mx},
        dedupe_key=f"{'err' if retry else 'errfinal'}:{inst.account_id}", cooldown_s=1800 if retry else 6 * 3600)


async def notify_risk_pause(session: AsyncSession, inst: BotInstance, reason: str | None):
    user_id, name = await _owner(session, inst.account_id)
    if user_id:
        await notify.alert(session, user_id, "risk_pause", {"account": name, "reason": _short(reason)},
                           dedupe_key=f"risk:{inst.account_id}", cooldown_s=6 * 3600)


# ------------------------------------------------------------------ requests from the public API
class NoCapacity(Exception):
    pass


async def request_validate(session, account: MT5Account):
    w = await pick_worker(session)
    if not w:
        raise NoCapacity()
    account.status = "pending"
    await enqueue(session, w.id, account.id, "validate")


async def request_start(session, account: MT5Account) -> BotInstance:
    if await get_flag(session, "global_pause") == "1":
        raise NoCapacity("Trading is temporarily paused platform-wide")
    inst = await ensure_instance(session, account.id)
    if inst.status in ("starting", "running", "paused_risk"):
        return inst
    w = await pick_worker(session)
    if not w:
        raise NoCapacity()
    inst.status, inst.worker_id, inst.restart_count, inst.last_error = "starting", w.id, 0, None
    await enqueue(session, w.id, account.id, "start")
    return inst


async def request_stop(session, account_id: str, close_all: bool = False):
    inst = await get_instance(session, account_id)
    if not inst or not inst.worker_id or inst.status == "stopped":
        return inst
    w = await session.get(Worker, inst.worker_id)
    online = w and w.status == "online" and w.last_seen and \
        w.last_seen >= utcnow() - timedelta(seconds=get_settings().worker_stale_seconds)
    if not online:
        inst.status, inst.worker_id = "stopped", None
        return inst
    if close_all:
        await enqueue(session, w.id, account_id, "close_all")
    await enqueue(session, w.id, account_id, "stop")
    inst.status = "stopping"
    return inst


async def request_close_all(session, account_id: str) -> bool:
    inst = await get_instance(session, account_id)
    if not inst or not inst.worker_id:
        return False
    await enqueue(session, inst.worker_id, account_id, "close_all")
    return True


# ------------------------------------------------------------------ agent sync
async def process_sync(session: AsyncSession, worker: Worker, payload: SyncIn) -> dict:
    worker.last_seen, worker.status, worker.capacity = utcnow(), "online", payload.capacity

    for r in payload.results:
        cmd = await session.get(Command, r.command_id)
        if cmd and cmd.worker_id == worker.id and cmd.status in OPEN_CMD:
            cmd.status = "done" if r.ok else "failed"
            cmd.result = (r.detail or "")[:300]
            await _apply_result(session, cmd, r)

    for rep in payload.trades:
        inst = await get_instance(session, rep.account_id)  # only the worker that runs the bot may report for it
        if inst and inst.worker_id == worker.id and inst.status != "stopped":
            await history.ingest_report(session, rep)
    for st in payload.states:
        await _apply_state(session, worker, st)
    await session.flush()

    pending = (await session.scalars(select(Command).where(
        Command.worker_id == worker.id, Command.status == "pending")
        .order_by(Command.created_at).limit(20))).all()
    out = []
    for c in pending:
        c.status = "delivered"
        out.append({"id": c.id, "type": c.type, "account_id": c.account_id})
    paused = (await get_flag(session, "global_pause")) == "1"
    await session.commit()
    return {"commands": out, "global_pause": paused}


async def _apply_result(session, cmd: Command, r: CommandResult):
    if cmd.type == "validate":
        acct = await session.get(MT5Account, cmd.account_id)
        if not acct:
            return
        if r.ok:
            acct.status, acct.last_error, acct.connected_at = "active", None, utcnow()
            if r.info and "trade_mode" in r.info:
                acct.is_demo = r.info["trade_mode"] == 0
        else:
            acct.status, acct.last_error = "failed", (r.detail or "validation failed")[:300]
    elif cmd.type == "start" and not r.ok:
        inst = await get_instance(session, cmd.account_id)
        if inst and inst.status == "starting":
            inst.status, inst.last_error = "error", (r.detail or "start failed")[:300]
            await notify_bot_error(session, inst, r.detail or "start failed")


async def _apply_state(session, worker: Worker, st: TerminalState):
    inst = await get_instance(session, st.account_id)
    mine = inst is not None and inst.worker_id == worker.id

    if st.state in ("running", "paused", "paused_risk"):
        if not mine or inst.status == "stopped":
            # orphan terminal the platform doesn't expect -> tell the agent to kill it
            if not await has_open_command(session, worker.id, st.account_id, "stop"):
                await enqueue(session, worker.id, st.account_id, "stop")
            return
        if inst.status == "stopping":
            return
        was = inst.status
        inst.status = "paused_risk" if st.state == "paused_risk" else "running"
        if inst.status == "paused_risk" and was != "paused_risk":
            await notify_risk_pause(session, inst, st.error)
        inst.balance, inst.equity, inst.open_positions = st.balance, st.equity, st.open_positions
        inst.last_heartbeat, inst.last_error = utcnow(), (st.error if st.state == "paused_risk" else None)
        await history.maybe_record_equity(session, st.account_id, st.equity, st.balance)
    elif st.state == "stopped":
        if mine:
            if inst.status == "stopping":
                inst.status, inst.worker_id = "stopped", None
            else:
                inst.status, inst.last_error = "error", st.error or "terminal exited unexpectedly"
                await notify_bot_error(session, inst, inst.last_error)
    elif st.state == "error":
        if mine and inst.status in ("starting", "running", "paused_risk"):
            inst.status, inst.last_error = "error", (st.error or "terminal error")[:300]
            await notify_bot_error(session, inst, inst.last_error)


# ------------------------------------------------------------------ monitor loop
async def monitor_once(session: AsyncSession):
    s = get_settings()
    now = utcnow()

    # 1. stale workers -> offline
    await session.execute(update(Worker).where(
        Worker.status == "online", Worker.last_seen < now - timedelta(seconds=s.worker_stale_seconds))
        .values(status="offline"))

    # 2. expire commands nobody picked up / finished
    old = (await session.scalars(select(Command).where(
        Command.status.in_(OPEN_CMD), Command.created_at < now - timedelta(seconds=s.command_ttl_seconds)))).all()
    for c in old:
        c.status, c.result = "failed", "expired"
        if c.type == "validate":
            a = await session.get(MT5Account, c.account_id)
            if a and a.status == "pending":
                a.status, a.last_error = "failed", "validation timed out"
        elif c.type == "start":
            inst = await get_instance(session, c.account_id)
            if inst and inst.status == "starting":
                inst.status, inst.last_error = "error", "start command expired"
                await notify_bot_error(session, inst, "the trading server didn't respond in time")
    await session.flush()

    await enforce_entitlements(session)
    await history.prune(session)

    paused = (await get_flag(session, "global_pause")) == "1"
    online_ids = set((await session.scalars(select(Worker.id).where(Worker.status == "online"))).all())

    # 3. recover instances: dead worker, or crashed (bounded retries)
    insts = (await session.scalars(select(BotInstance).where(
        BotInstance.status.in_(("starting", "running", "paused_risk", "error"))))).all()
    for inst in insts:
        lost = inst.status != "error" and inst.worker_id not in online_ids
        crashed = inst.status == "error"
        if not (lost or crashed) or paused:
            continue
        if inst.restart_count >= s.max_restarts:
            if inst.status != "error":
                inst.status, inst.last_error = "error", "worker lost; restart limit reached"
                await notify_bot_error(session, inst, "the trading server went offline", final=True)
            continue
        w = await pick_worker(session, exclude=inst.worker_id if lost else None)
        if not w:
            continue
        log.warning("recovering account %s (%s)", inst.account_id, "lost" if lost else "crashed")
        inst.worker_id, inst.status = w.id, "starting"
        inst.restart_count += 1
        await enqueue(session, w.id, inst.account_id, "start")
    await session.commit()


async def enforce_entitlements(session: AsyncSession):
    """Billing gate for bots that are ALREADY running (the API only gates new starts).
    Lapsed/disputed users get their bots stopped. Open positions are left alone: force-closing someone's
    trades because a card failed would realise losses they didn't choose. They manage them in MT5."""
    if not get_settings().enforce_subscription:
        return
    now = utcnow()
    await session.execute(update(User).where(
        User.subscription_status == "active", User.subscription_ends_at.isnot(None),
        User.subscription_ends_at < now).values(subscription_status="none"))
    lapsed = or_(User.subscription_status != "active",
                 and_(User.subscription_ends_at.isnot(None), User.subscription_ends_at < now))
    rows = (await session.execute(
        select(BotInstance, MT5Account.user_id)
        .join(MT5Account, MT5Account.id == BotInstance.account_id)
        .join(User, User.id == MT5Account.user_id)
        .where(BotInstance.status.in_(("starting", "running", "paused_risk", "error")), lapsed))).all()
    for inst, user_id in rows:
        if inst.status == "error":
            inst.status, inst.worker_id = "stopped", None
        else:
            await request_stop(session, inst.account_id)
            _, name = await _owner(session, inst.account_id)
            await notify.alert(session, user_id, "plan_lapsed", {"account": name},
                               dedupe_key=f"lapsed:{inst.account_id}", cooldown_s=24 * 3600)
        session.add(AuditLog(user_id=user_id, action="billing.bot_stopped", detail={"account_id": inst.account_id}))
    await session.flush()
