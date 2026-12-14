import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def uid() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    """All timestamps are naive UTC (behaves identically on SQLite and Postgres)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


DEFAULT_RISK = {
    "max_lot": 0.10,
    "max_open_trades": 3,
    "max_daily_loss_pct": 3.0,
    "max_drawdown_pct": 10.0,
    "require_sl": True,
}


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    subscription_status: Mapped[str] = mapped_column(String(16), default="none")  # none|active
    subscription_ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class MT5Account(Base):
    __tablename__ = "mt5_accounts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    provider: Mapped[str] = mapped_column(String(16))  # metaapi | local
    login: Mapped[str] = mapped_column(String(16))
    server: Mapped[str] = mapped_column(String(64))
    label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|active|failed
    is_demo: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    metaapi_account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enc_password: Mapped[str | None] = mapped_column(Text, nullable=True)  #metaapi provider only
    risk: Mapped[dict] = mapped_column(JSON, default=lambda: dict(DEFAULT_RISK))
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BotInstance(Base):
    __tablename__ = "bot_instances"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    # stopped|starting|running|paused_risk|stopping|error
    status: Mapped[str] = mapped_column(String(16), default="stopped")
    worker_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    restart_count: Mapped[int] = mapped_column(Integer, default=0)
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_positions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Worker(Base):
    __tablename__ = "workers"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    capacity: Mapped[int] = mapped_column(Integer, default=8)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="offline")
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Command(Base):
    __tablename__ = "commands"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    worker_id: Mapped[str] = mapped_column(String(32), index=True)
    account_id: Mapped[str] = mapped_column(String(32), index=True)
    type: Mapped[str] = mapped_column(String(16))  # validate|start|stop|close_all|wipe
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|delivered|claimed|done|failed
    result: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ua: Mapped[str | None] = mapped_column(String(200), nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SystemFlag(Base):
    __tablename__ = "system_flags"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255))


class Subscription(Base):
    """One row per user. The webhook handlers are the ONLY writers of paid state."""
    __tablename__ = "subscriptions"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    # none|active|non_renewing|past_due|cancelled|disputed
    status: Mapped[str] = mapped_column(String(16), default="none")
    plan_key: Mapped[str | None] = mapped_column(String(16), nullable=True)
    plan_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paystack_customer_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    paystack_subscription_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    email_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # needed to cancel; sealed at rest
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    access_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # period end + grace
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    reference: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    plan_key: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|success
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)  # minor units
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    paystack_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WebhookEvent(Base):
    """Idempotency ledger. Paystack events have no id, and retries are byte-identical, so we key on the body hash."""
    __tablename__ = "webhook_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    body_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    event: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EquityPoint(Base):
    """Sampled equity curve. Timestamps are OUR receive time (UTC), so broker clock quirks can't corrupt the chart."""
    __tablename__ = "equity_points"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(32))
    ts: Mapped[datetime] = mapped_column(DateTime)
    equity: Mapped[float] = mapped_column(Float)
    balance: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (Index("ix_equity_account_ts", "account_id", "ts"),)


class Trade(Base):
    """One row per position (not per deal). Upserted by (account_id, position_id), so re-delivery is harmless."""
    __tablename__ = "trades"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(String(32))
    position_id: Mapped[str] = mapped_column(String(24))
    symbol: Mapped[str] = mapped_column(String(24))
    side: Mapped[str] = mapped_column(String(4))  # buy | sell
    volume: Mapped[float] = mapped_column(Float)
    open_time: Mapped[datetime] = mapped_column(DateTime)
    open_price: Mapped[float] = mapped_column(Float)
    close_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    close_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    sl: Mapped[float | None] = mapped_column(Float, nullable=True)
    tp: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit: Mapped[float | None] = mapped_column(Float, nullable=True)  # closed: net of commission and swap; open: floating
    commission: Mapped[float | None] = mapped_column(Float, nullable=True)
    swap: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(8), default="open")  # open | closed
    __table_args__ = (UniqueConstraint("account_id", "position_id", name="uq_trade_account_position"),
                      Index("ix_trade_account_status_close", "account_id", "status", "close_time"))


class CashFlow(Base):
    """Deposits (+) and withdrawals (-). Needed so a deposit is not mistaken for trading profit."""
    __tablename__ = "cash_flows"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    account_id: Mapped[str] = mapped_column(String(32))
    ticket: Mapped[str] = mapped_column(String(24))
    time: Mapped[datetime] = mapped_column(DateTime)
    amount: Mapped[float] = mapped_column(Float)
    __table_args__ = (UniqueConstraint("account_id", "ticket", name="uq_cashflow_account_ticket"),)


class EmailToken(Base):
    """Single-use, hashed, expiring tokens for email verification and password reset."""
    __tablename__ = "email_tokens"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(8))  # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TelegramAccount(Base):
    __tablename__ = "telegram_accounts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    chat_id: Mapped[str] = mapped_column(String(24), unique=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # False once the user blocks the bot
    linked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TelegramLinkCode(Base):
    __tablename__ = "telegram_link_codes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NotificationPref(Base):
    __tablename__ = "notification_prefs"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    prefs: Mapped[dict] = mapped_column(JSON)


class Notification(Base):
    """Transactional outbox. Rows are written in the same transaction as the event that caused them, so an alert
    is never lost if delivery fails, and never sent for a change that rolled back."""
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(8))  # email | telegram
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(8), default="pending")  # pending|sending|sent|dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    dedupe_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)  # set for replies; alerts resolve at send time
    payload: Mapped[str] = mapped_column(Text, default="")  # sealed JSON; wiped once sent (links/tokens don't linger)
    last_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (Index("ix_notif_due", "status", "next_attempt_at"),
                      Index("ix_notif_dedupe", "user_id", "dedupe_key", "created_at"))


class AccountStrategy(Base):
    """Which strategy trades an account. No row = the bot only monitors (never trades)."""
    __tablename__ = "account_strategies"
    account_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), default="manual", server_default="manual")   # manual | auto
    strategy: Mapped[str] = mapped_column(String(32))          # the user's pick; "auto" when the engine chooses
    symbol: Mapped[str] = mapped_column(String(24))
    timeframe: Mapped[str] = mapped_column(String(4))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    risk_pct: Mapped[float] = mapped_column(Float, default=0.5)
    max_spread_points: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
