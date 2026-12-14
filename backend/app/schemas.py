import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)
    totp_code: str | None = Field(default=None, pattern=r"^\d{6}$")


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    email_verified: bool
    totp_enabled: bool
    subscription_status: str


class TotpSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class TotpEnableIn(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


def _check_secret(v: SecretStr) -> SecretStr:
    n = len(v.get_secret_value())
    if n < 4 or n > 128:
        raise ValueError("password length is invalid")
    return v


class AccountCreate(BaseModel):
    provider: Literal["metaapi", "local"] = "local"
    login: str = Field(pattern=r"^\d{4,12}$")
    server: str = Field(pattern=r"^[A-Za-z0-9 ._-]{2,64}$")
    password: SecretStr
    label: str | None = Field(default=None, max_length=64)

    _v = field_validator("password")(_check_secret)


class CredentialsReplace(BaseModel):
    login: str | None = Field(default=None, pattern=r"^\d{4,12}$")
    server: str | None = Field(default=None, pattern=r"^[A-Za-z0-9 ._-]{2,64}$")
    password: SecretStr

    _v = field_validator("password")(_check_secret)


class RiskSettings(BaseModel):
    max_lot: float = Field(gt=0, le=100)
    max_open_trades: int = Field(ge=1, le=100)
    max_daily_loss_pct: float = Field(gt=0, le=50)
    max_drawdown_pct: float = Field(gt=0, le=90)
    require_sl: bool = True


class AccountOut(BaseModel):
    """Note: there is deliberately NO password field anywhere in the responses."""
    model_config = ConfigDict(from_attributes=True)
    id: str
    provider: str
    login: str
    server: str
    label: str | None
    status: str
    is_demo: bool | None
    last_error: str | None
    connected_at: datetime | None
    created_at: datetime
    risk: dict


class BotStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    status: str
    balance: float | None
    equity: float | None
    open_positions: int | None
    last_heartbeat: datetime | None
    last_error: str | None


# ---- internal (agent) schemas ----
class TerminalState(BaseModel):
    account_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    state: Literal["starting", "running", "paused", "paused_risk", "error", "stopped"]
    balance: float | None = None
    equity: float | None = None
    open_positions: int | None = None
    error: str | None = Field(default=None, max_length=300)


class CommandResult(BaseModel):
    command_id: str
    ok: bool
    detail: str | None = Field(default=None, max_length=300)
    info: dict | None = None


class TradeIn(BaseModel):
    position_id: str = Field(pattern=r"^\d{1,20}$")
    symbol: str = Field(max_length=24)
    side: Literal["buy", "sell"]
    volume: float = Field(gt=0, lt=100000)
    open_time: datetime
    open_price: float
    close_time: datetime | None = None
    close_price: float | None = None
    sl: float | None = None
    tp: float | None = None
    profit: float | None = None
    commission: float | None = None
    swap: float | None = None


class CashflowIn(BaseModel):
    ticket: str = Field(pattern=r"^\d{1,20}$")
    time: datetime
    amount: float


class TradeReport(BaseModel):
    account_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    open: list[TradeIn] | None = Field(default=None, max_length=200)   # None = snapshot unknown
    closed: list[TradeIn] = Field(default=[], max_length=500)
    cashflows: list[CashflowIn] = Field(default=[], max_length=200)
    reconcile: bool = False  # full history window delivered: open rows missing from both lists are closed


class SyncIn(BaseModel):
    capacity: int = Field(ge=1, le=64)
    states: list[TerminalState] = []
    results: list[CommandResult] = []
    trades: list[TradeReport] = Field(default=[], max_length=64)


class WorkerCreate(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{2,64}$")
    capacity: int = Field(default=8, ge=1, le=64)


class GlobalPauseIn(BaseModel):
    enabled: bool


class GrantIn(BaseModel):
    email: EmailStr
    days: int = Field(ge=1, le=3660)


class TradeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    position_id: str
    symbol: str
    side: str
    volume: float
    open_time: datetime
    open_price: float
    close_time: datetime | None
    close_price: float | None
    sl: float | None
    tp: float | None
    profit: float | None
    commission: float | None
    swap: float | None
    status: str


class TradesPage(BaseModel):
    items: list[TradeOut]
    has_more: bool


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=12, max_length=128)


class ChannelPref(BaseModel):
    email: bool
    telegram: bool


class PrefsIn(BaseModel):
    risk_pause: ChannelPref
    bot_error: ChannelPref
    billing: ChannelPref


class TestAlertIn(BaseModel):
    channel: Literal["email", "telegram"]


class WebhookUrlIn(BaseModel):
    url: str = Field(pattern=r"^https://[^\s]+$", max_length=300)


class StrategyIn(BaseModel):
    mode: Literal["manual", "auto"] = "manual"     # manual: the user picks the strategy. auto: the engine recommends and runs one
    strategy: str | None = Field(default=None, min_length=2, max_length=32)   # required in manual mode, ignored in auto mode
    symbol: str = Field(pattern=r"^[A-Za-z0-9._#-]{3,24}$")
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1"]
    params: dict[str, Any] = {}
    risk_pct: float = Field(gt=0, le=2.0)          # hard ceiling: no strategy may risk more than 2% per trade
    max_spread_points: float = Field(default=0.0, ge=0, le=1000)
    confirm_live: bool = False


class StrategyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    mode: str
    strategy: str
    symbol: str
    timeframe: str
    params: dict
    risk_pct: float
    max_spread_points: float
