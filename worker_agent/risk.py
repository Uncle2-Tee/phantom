"""Hard risk rules enforced INSIDE the terminal process, independent of any strategy."""
from dataclasses import dataclass


@dataclass
class RiskSettings:
    max_lot: float = 0.10
    max_open_trades: int = 3
    max_daily_loss_pct: float = 3.0
    max_drawdown_pct: float = 10.0
    require_sl: bool = True

    @classmethod
    def from_dict(cls, d: dict | None) -> "RiskSettings":
        d = d or {}
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def check_order(intent, open_positions: int, rs: RiskSettings) -> tuple[bool, str]:
    if open_positions >= rs.max_open_trades:
        return False, "max open trades"
    if intent.volume <= 0 or intent.volume > rs.max_lot:
        return False, "volume exceeds max_lot"
    if rs.require_sl and not intent.sl:
        return False, "stop loss required"
    return True, "ok"


def breach(equity: float, day_start_equity: float, peak_equity: float, rs: RiskSettings) -> tuple[str, str] | None:
    """Returns (kind, reason) when the account must be flattened and paused."""
    if day_start_equity > 0:
        day_loss = (day_start_equity - equity) / day_start_equity * 100
        if day_loss >= rs.max_daily_loss_pct:
            return "daily_loss", f"daily loss {day_loss:.2f}% >= {rs.max_daily_loss_pct}%"
    if peak_equity > 0:
        dd = (peak_equity - equity) / peak_equity * 100
        if dd >= rs.max_drawdown_pct:
            return "drawdown", f"drawdown {dd:.2f}% >= {rs.max_drawdown_pct}%"
    return None
