"""Equity curve + trade history: ingestion from workers, and the maths behind the dashboard's numbers.

Honesty rules
- Profit and return are NET of deposits/withdrawals (Modified Dietz for the return), otherwise a deposit looks like profit.
- Drawdown is measured on the cash-flow-adjusted curve, so a withdrawal doesn't look like a loss.
- Stats only count closed trades that have a known profit.
"""
import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CashFlow, EquityPoint, Trade, utcnow
from .schemas import TradeIn, TradeReport

RANGES = {"1d": 1, "7d": 7, "30d": 30, "90d": 90, "all": None}
TARGET_POINTS = 240
MIN_GAP_S, MAX_GAP_S, MOVE_PCT = 30, 300, 0.25
RETENTION_DAYS = 400
_last_prune = 0.0


def _naive(d: datetime | None) -> datetime | None:
    if d is None:
        return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _iso(d: datetime) -> str:
    return d.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


# ------------------------------------------------------------------ ingestion
async def maybe_record_equity(session: AsyncSession, account_id: str, equity: float | None, balance: float | None):
    """Throttled: at most one point per 5 min, or one per 30 s if equity moved >= 0.25%."""
    if equity is None or not math.isfinite(equity):
        return
    now = utcnow()
    last = (await session.execute(
        select(EquityPoint.ts, EquityPoint.equity).where(EquityPoint.account_id == account_id)
        .order_by(EquityPoint.ts.desc()).limit(1))).first()
    if last:
        gap = (now - last.ts).total_seconds()
        moved = abs(equity - last.equity) / abs(last.equity) * 100 if last.equity else 100.0
        if gap < MIN_GAP_S or (gap < MAX_GAP_S and moved < MOVE_PCT):
            return
    session.add(EquityPoint(account_id=account_id, ts=now, equity=equity, balance=balance))


def _apply(row: Trade, t: TradeIn, status: str):
    """Overwrite with incoming values, but never blank out something we already know (e.g. sl/tp)."""
    row.symbol, row.side, row.volume = t.symbol, t.side, t.volume
    row.open_time, row.open_price = _naive(t.open_time), t.open_price
    for f in ("close_time", "close_price", "sl", "tp", "profit", "commission", "swap"):
        v = getattr(t, f)
        if v is not None:
            setattr(row, f, _naive(v) if f == "close_time" else v)
    row.status = status


async def ingest_report(session: AsyncSession, rep: TradeReport):
    ids = {t.position_id for t in rep.closed} | {t.position_id for t in (rep.open or [])}
    existing: dict[str, Trade] = {}
    if ids:
        rows = (await session.scalars(select(Trade).where(Trade.account_id == rep.account_id,
                                                          Trade.position_id.in_(ids)))).all()
        existing = {r.position_id: r for r in rows}

    def upsert(t: TradeIn, status: str):
        row = existing.get(t.position_id)
        if row is None:
            row = Trade(account_id=rep.account_id, position_id=t.position_id, symbol=t.symbol, side=t.side,
                        volume=t.volume, open_time=_naive(t.open_time), open_price=t.open_price)
            session.add(row)
            existing[t.position_id] = row
        if row.status == "closed" and status == "open":
            return  # a late open-snapshot must never reopen a closed trade
        _apply(row, t, status)

    for t in rep.open or []:
        upsert(t, "open")
    for t in rep.closed:
        upsert(t, "closed")

    if rep.reconcile and rep.open is not None:
        stale = (await session.scalars(select(Trade).where(
            Trade.account_id == rep.account_id, Trade.status == "open",
            Trade.position_id.notin_(ids or {""})))).all()
        for r in stale:  # closed while we weren't watching, and outside the history window
            r.status = "closed"

    if rep.cashflows:
        have = set((await session.scalars(select(CashFlow.ticket).where(
            CashFlow.account_id == rep.account_id, CashFlow.ticket.in_([c.ticket for c in rep.cashflows])))).all())
        for c in rep.cashflows:
            if c.ticket not in have:
                session.add(CashFlow(account_id=rep.account_id, ticket=c.ticket, time=_naive(c.time), amount=c.amount))
                have.add(c.ticket)


async def delete_account_history(session: AsyncSession, account_id: str):
    for model in (EquityPoint, Trade, CashFlow):
        await session.execute(delete(model).where(model.account_id == account_id))


async def prune(session: AsyncSession, every_s: int = 6 * 3600):
    """Retention. Cheap and rate-limited, so the monitor loop can call it every cycle."""
    import time
    global _last_prune
    if time.monotonic() - _last_prune < every_s:
        return
    _last_prune = time.monotonic()
    await session.execute(delete(EquityPoint).where(EquityPoint.ts < utcnow() - timedelta(days=RETENTION_DAYS)))


# ------------------------------------------------------------------ maths
def dietz_return(start: float, end: float, flows: list[tuple[datetime, float]], t0: datetime, t1: datetime) -> float | None:
    """Modified Dietz: (End - Start - CF) / (Start + sum(weight_i * CF_i)), weight = share of the period remaining."""
    span = (t1 - t0).total_seconds()
    cf = sum(a for _, a in flows)
    weighted = sum(a * ((t1 - t).total_seconds() / span if span > 0 else 0.0) for t, a in flows)
    base = start + weighted
    if base <= 0:
        return None
    return (end - start - cf) / base * 100


def max_drawdown_pct(series: list[float]) -> float:
    peak, worst = None, 0.0
    for v in series:
        peak = v if peak is None or v > peak else peak
        if peak and peak > 0:
            worst = max(worst, (peak - v) / peak * 100)
    return worst


def downsample(rows: list, target: int = TARGET_POINTS) -> list:
    """Keep the LAST point of each time bucket, always keeping the very first and very last points."""
    if len(rows) <= target:
        return rows
    t0, t1 = rows[0].ts.timestamp(), rows[-1].ts.timestamp()
    width = max(60.0, (t1 - t0) / target)
    out, cur = [rows[0]], None
    for r in rows[1:]:
        key = int((r.ts.timestamp() - t0) // width)
        if key == cur:
            out[-1] = r
        else:
            out.append(r)
            cur = key
    if out[-1] is not rows[-1]:
        out.append(rows[-1])
    return out


async def equity_series(session: AsyncSession, account_id: str, rng: str) -> dict:
    days = RANGES[rng]
    q = select(EquityPoint).where(EquityPoint.account_id == account_id)
    if days:
        q = q.where(EquityPoint.ts >= utcnow() - timedelta(days=days))
    rows = list((await session.scalars(q.order_by(EquityPoint.ts).limit(100_000))).all())
    if not rows:
        return {"range": rng, "points": [], "summary": None}

    t0, t1 = rows[0].ts, rows[-1].ts
    flows = [(f.time, f.amount) for f in (await session.execute(
        select(CashFlow.time, CashFlow.amount).where(
            CashFlow.account_id == account_id, CashFlow.time > t0, CashFlow.time <= t1)
        .order_by(CashFlow.time))).all()]

    # cash-flow-adjusted curve for drawdown: strip deposits/withdrawals made inside the window
    adj, cum, i = [], 0.0, 0
    for r in rows:
        while i < len(flows) and flows[i][0] <= r.ts:
            cum += flows[i][1]
            i += 1
        adj.append(r.equity - cum)

    start, end = rows[0].equity, rows[-1].equity
    net_cf = sum(a for _, a in flows)
    return {
        "range": rng,
        "points": [{"t": _iso(r.ts), "equity": round(r.equity, 2), "balance": r.balance} for r in downsample(rows)],
        "summary": {
            "start_equity": round(start, 2), "end_equity": round(end, 2),
            "profit": round(end - start - net_cf, 2),
            "return_pct": (None if (rp := dietz_return(start, end, flows, t0, t1)) is None else round(rp, 2)),
            "max_drawdown_pct": round(max_drawdown_pct(adj), 2),
            "high": round(max(r.equity for r in rows), 2), "low": round(min(r.equity for r in rows), 2),
            "net_cashflow": round(net_cf, 2),
            "cashflows": [{"t": _iso(t), "amount": round(a, 2)} for t, a in flows[-20:]],
            "from": _iso(t0), "to": _iso(t1),
        },
    }


async def trade_stats(session: AsyncSession, account_id: str, rng: str) -> dict:
    days = RANGES[rng]
    q = select(Trade).where(Trade.account_id == account_id, Trade.status == "closed", Trade.profit.isnot(None))
    if days:
        q = q.where(Trade.close_time >= utcnow() - timedelta(days=days))
    trades = (await session.scalars(q)).all()
    n = len(trades)
    if n == 0:
        return {"range": rng, "trades": 0}
    wins = [t.profit for t in trades if t.profit > 0]
    losses = [t.profit for t in trades if t.profit < 0]
    gp, gl = sum(wins), -sum(losses)
    holds = [(t.close_time - t.open_time).total_seconds() for t in trades if t.close_time and t.open_time]
    return {
        "range": rng, "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(len(wins) / n * 100, 1),
        "net_profit": round(gp - gl, 2),
        "profit_factor": round(gp / gl, 2) if gl > 0 else None,  # None = no losing trades yet
        "avg_win": round(gp / len(wins), 2) if wins else None,
        "avg_loss": round(-gl / len(losses), 2) if losses else None,
        "best": round(max(t.profit for t in trades), 2), "worst": round(min(t.profit for t in trades), 2),
        "avg_hold_seconds": round(sum(holds) / len(holds)) if holds else None,
    }


async def list_trades(session: AsyncSession, account_id: str, status: str, limit: int, offset: int) -> dict:
    q = select(Trade).where(Trade.account_id == account_id, Trade.status == status)
    q = q.order_by(Trade.close_time.desc(), Trade.id) if status == "closed" else q.order_by(Trade.open_time.desc(), Trade.id)
    rows = (await session.scalars(q.offset(offset).limit(limit + 1))).all()
    return {"items": rows[:limit], "has_more": len(rows) > limit}
