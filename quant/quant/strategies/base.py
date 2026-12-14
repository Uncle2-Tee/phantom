"""Strategy plugin interface.

A strategy is fed completed bars one at a time:   strategy.update(bar)  then  strategy.signal(position)
`signal` returns an Entry, an Exit, or None. It never sees future bars, and the engines (backtest and live) act on a
signal at the NEXT bar's open, so there is no way for a strategy to trade on a price it couldn't have known.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, ClassVar

from ..models import Bar, Entry, Exit, Position


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    kind: str                      # int | float | bool | choice
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    choices: tuple | None = None
    help: str = ""


def coerce_params(defs: tuple[Param, ...], given: dict) -> dict:
    """Validate and normalise user-supplied parameters. Raises ValueError with a message safe to show to users."""
    known = {p.key: p for p in defs}
    for k in given:
        if k not in known:
            raise ValueError(f"unknown parameter '{k}'")
    out = {}
    for p in defs:
        v = given.get(p.key, p.default)
        if p.kind == "bool":
            if not isinstance(v, bool):
                raise ValueError(f"{p.key} must be true or false")
        elif p.kind in ("int", "float"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{p.key} must be a number")
            if p.kind == "int":
                if int(v) != v:
                    raise ValueError(f"{p.key} must be a whole number")
                v = int(v)
            else:
                v = float(v)
            if p.min is not None and v < p.min or p.max is not None and v > p.max:
                raise ValueError(f"{p.key} must be between {p.min} and {p.max}")
        elif p.kind == "choice":
            if v not in (p.choices or ()):
                raise ValueError(f"{p.key} must be one of {', '.join(map(str, p.choices or ()))}")
        out[p.key] = v
    return out


class Strategy:
    name: ClassVar[str] = ""
    title: ClassVar[str] = ""
    description: ClassVar[str] = ""
    provenance: ClassVar[str] = ""       # where the logic comes from
    fidelity: ClassVar[str] = "original"  # original | port | interpreted
    needs_ticks: ClassVar[bool] = False
    params: ClassVar[tuple[Param, ...]] = ()

    def __init__(self, **kw):
        self.p = SimpleNamespace(**coerce_params(type(self).params, kw))
        self.warnings: list[str] = []
        self.chart_s: int | None = None    # chart timeframe in seconds, once known (multi-timeframe strategies need it)
        self._init()

    def bind_timeframe(self, seconds: int | None) -> None:
        """Tell the strategy the chart timeframe. The live runner knows it; the backtester infers it from the bars."""
        if seconds and seconds > 0:
            self.chart_s = int(seconds)

    def _init(self) -> None:  # subclasses build their indicators here
        pass

    def update(self, bar: Bar) -> None:
        raise NotImplementedError

    def signal(self, pos: Position | None) -> Entry | Exit | None:
        raise NotImplementedError

    @property
    def warmup(self) -> int:
        """Bars needed before signals are meaningful (the engine and live runner use it to avoid trading blind)."""
        return 300


def atr_levels(atr: float, sl_atr: float, rr: float) -> tuple[float, float | None]:
    sl = sl_atr * atr
    return sl, (rr * sl if rr > 0 else None)


def infer_timeframe(bars) -> int | None:
    """Chart timeframe in seconds from the bar spacing (smallest gap, so weekends and holidays don't matter)."""
    gaps = [bars[i].t - bars[i - 1].t for i in range(1, min(len(bars), 60))]
    gaps = [g for g in gaps if g > 0]
    return min(gaps) if gaps else None
