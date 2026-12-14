"""Incremental indicators: feed one value/bar at a time, read `.value`. No look-ahead by construction, and the same
object works for a 100k-bar backtest and for live trading."""
from __future__ import annotations

from collections import deque

from .models import Bar


class EMA:
    """EMA. seed="sma" (default) starts from the SMA of the first `period` values, like most platforms.
    seed="first" starts from the first value, which is how Pine Script's ta.ema() is defined: use it when porting
    TradingView scripts so the first bars match."""

    def __init__(self, period: int, seed: str = "sma"):
        if period < 1:
            raise ValueError("period must be >= 1")
        self.n, self.k, self.seed = period, 2.0 / (period + 1), seed
        self.value: float | None = None
        self._seed: list[float] = []

    def update(self, x: float) -> float | None:
        if self.value is None:
            if self.seed == "first":
                self.value = x
            else:
                self._seed.append(x)
                if len(self._seed) == self.n:
                    self.value = sum(self._seed) / self.n
                    self._seed = []
        else:
            self.value += self.k * (x - self.value)
        return self.value

    @property
    def ready(self) -> bool:
        return self.value is not None


class SMA:
    def __init__(self, period: int):
        self.n, self._q, self._sum = period, deque(), 0.0

    def update(self, x: float) -> float | None:
        self._q.append(x)
        self._sum += x
        if len(self._q) > self.n:
            self._sum -= self._q.popleft()
        return self.value

    @property
    def value(self) -> float | None:
        return self._sum / self.n if len(self._q) == self.n else None


class ATR:
    """Wilder's Average True Range."""

    def __init__(self, period: int = 14):
        self.n = period
        self.value: float | None = None
        self._prev_close: float | None = None
        self._seed: list[float] = []

    def update(self, bar: Bar) -> float | None:
        pc = self._prev_close
        tr = bar.h - bar.l if pc is None else max(bar.h - bar.l, abs(bar.h - pc), abs(bar.l - pc))
        self._prev_close = bar.c
        if self.value is None:
            self._seed.append(tr)
            if len(self._seed) == self.n:
                self.value = sum(self._seed) / self.n
                self._seed = []
        else:
            self.value = (self.value * (self.n - 1) + tr) / self.n
        return self.value

    @property
    def ready(self) -> bool:
        return self.value is not None


class RSI:
    """Wilder's Relative Strength Index (the standard RSI): the first average gain/loss is
    the plain mean of the first `period` changes, then Wilder smoothing."""

    def __init__(self, period: int = 14):
        if period < 1:
            raise ValueError("period must be >= 1")
        self.n = period
        self.value: float | None = None
        self._prev: float | None = None
        self._gains: list[float] = []
        self._losses: list[float] = []
        self._ag = self._al = 0.0

    def update(self, x: float) -> float | None:
        prev, self._prev = self._prev, x
        if prev is None:
            return None
        gain, loss = max(x - prev, 0.0), max(prev - x, 0.0)
        if self.value is None and len(self._gains) < self.n:
            self._gains.append(gain)
            self._losses.append(loss)
            if len(self._gains) < self.n:
                return None
            self._ag, self._al = sum(self._gains) / self.n, sum(self._losses) / self.n
            self._gains = self._losses = []
        else:
            self._ag = (self._ag * (self.n - 1) + gain) / self.n
            self._al = (self._al * (self.n - 1) + loss) / self.n
        self.value = 100.0 if self._al == 0 else 100.0 - 100.0 / (1.0 + self._ag / self._al)
        return self.value

    @property
    def ready(self) -> bool:
        return self.value is not None


class Window:
    """Last `n` values, oldest first."""

    def __init__(self, n: int):
        self.q: deque[float] = deque(maxlen=n)

    def push(self, x: float) -> None:
        self.q.append(x)

    def full(self) -> bool:
        return len(self.q) == self.q.maxlen

    def before_last(self) -> list[float]:
        """Everything except the newest value (the 'previous N bars' excluding the current one)."""
        return list(self.q)[:-1]

    def __getitem__(self, i: int) -> float:
        return self.q[i]

    def __len__(self) -> int:
        return len(self.q)
