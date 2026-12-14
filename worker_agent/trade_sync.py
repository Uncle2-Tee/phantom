"""Collects open positions, closed trades and deposits/withdrawals from a connected MT5 terminal.

Pure functions over an `mt5` module-like object, so the logic is unit-tested with a fake (tests/test_trade_sync.py).

Things that are easy to get wrong, and how this handles them
- MT5 timestamps are the BROKER SERVER's clock presented as if it were UTC. We estimate the offset from a live tick
  and refuse to report trades until it is known, rather than report times that are silently hours off.
- A position is "closed" only when exit volume >= entry volume (partial closes stay open).
- The entry deal can fall outside a short history window, so candidates found in a recent window are re-fetched
  by position id to get the full deal set.
- Only positions opened by this bot (our magic number) are listed, but equity (and so the chart) is the whole account.
"""
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

MAGIC = 770077
PROBE_SYMBOLS = ("EURUSD", "XAUUSD", "GBPUSD", "USDJPY", "BTCUSD")
MAX_OFFSET_S = 14 * 3600


def _iso(server_ts: float, offset: int) -> str:
    return datetime.fromtimestamp(server_ts - offset, timezone.utc).isoformat()


class ServerClock:
    """Learns (server time - UTC) from a live tick. 'Live' = tick time advanced between two samples."""

    def __init__(self):
        self.offset: int | None = None
        self._last: dict[str, float] = {}

    def sample(self, mt5, symbols, wall: float | None = None):
        wall = time.time() if wall is None else wall
        for sym in dict.fromkeys(symbols):
            try:
                mt5.symbol_select(sym, True)
                tick = mt5.symbol_info_tick(sym)
            except Exception:  # noqa: BLE001
                continue
            if tick is None or not tick.time:
                continue
            prev = self._last.get(sym)
            self._last[sym] = tick.time
            if prev is None or tick.time <= prev:
                continue  # first look, or a stale quote (market closed): can't trust it yet
            raw = tick.time - wall
            rounded = round(raw / 900) * 900  # real offsets are multiples of 15 minutes
            if abs(raw - rounded) <= 90 and abs(rounded) <= MAX_OFFSET_S:
                self.offset = int(rounded)
                return


def _position_to_open(mt5, p, offset: int) -> dict:
    return {"position_id": str(p.ticket), "symbol": p.symbol,
            "side": "buy" if p.type == mt5.POSITION_TYPE_BUY else "sell",
            "volume": p.volume, "open_time": _iso(p.time, offset), "open_price": p.price_open,
            "sl": p.sl or None, "tp": p.tp or None, "profit": p.profit + getattr(p, "swap", 0.0),
            "swap": getattr(p, "swap", None)}


def _full_position(mt5, pid: int, deals, offset: int) -> dict | str:
    """Returns the closed trade, or "foreign" (not opened by this bot: skip for good) / "partial" (still open: look again)."""
    ins = [d for d in deals if d.entry == mt5.DEAL_ENTRY_IN]
    outs = [d for d in deals if d.entry in (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY, mt5.DEAL_ENTRY_INOUT)]
    if not ins or ins[0].magic != MAGIC:
        return "foreign"
    vin, vout = sum(d.volume for d in ins), sum(d.volume for d in outs)
    if not outs or vout + 1e-9 < vin:
        return "partial"
    vw = lambda ds: sum(d.price * d.volume for d in ds) / sum(d.volume for d in ds)
    comm = sum(d.commission + getattr(d, "fee", 0.0) for d in deals)
    swap = sum(d.swap for d in deals)
    return {"position_id": str(pid), "symbol": ins[0].symbol,
            "side": "buy" if ins[0].type == mt5.DEAL_TYPE_BUY else "sell", "volume": vin,
            "open_time": _iso(min(d.time for d in ins), offset), "open_price": vw(ins),
            "close_time": _iso(max(d.time for d in outs), offset), "close_price": vw(outs),
            "profit": sum(d.profit for d in deals) + comm + swap, "commission": comm, "swap": swap}


class TradeSync:
    def __init__(self, mt5, history_days: int = 30, interval: float = 10.0):
        self.mt5, self.days, self.interval = mt5, history_days, interval
        self.clock = ServerClock()
        self._emitted: set[int] = set()
        self._cash: set[int] = set()
        self._first = True
        self._next_at = 0.0

    def poll(self, wall: float | None = None, now: datetime | None = None) -> dict | None:
        wall = time.time() if wall is None else wall
        if wall < self._next_at:
            return None
        self._next_at = wall + self.interval
        mt5 = self.mt5

        positions = [p for p in (mt5.positions_get() or ()) if p.magic == MAGIC]
        self.clock.sample(mt5, [p.symbol for p in positions] + list(PROBE_SYMBOLS), wall)
        if self.clock.offset is None:
            return None  # don't report times we can't place
        off = self.clock.offset

        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        window = timedelta(days=self.days if self._first else 2)
        # generous bounds: the terminal's idea of "now" may differ from UTC by hours
        deals = mt5.history_deals_get(now - window - timedelta(days=1), now + timedelta(days=2)) or ()

        candidates, cash = {}, []
        for d in deals:
            if d.type == mt5.DEAL_TYPE_BALANCE:
                if d.ticket not in self._cash:
                    cash.append(d)
            elif d.position_id and d.entry != mt5.DEAL_ENTRY_IN and d.position_id not in self._emitted:
                candidates[d.position_id] = None
        batch = list(candidates)[:500]
        complete = len(candidates) <= 500  # a first report with a backlog can't claim to be the full picture
        closed = []
        for pid in batch:
            res = _full_position(mt5, pid, mt5.history_deals_get(position=pid) or (), off)
            if isinstance(res, dict):
                closed.append(res)
                self._emitted.add(pid)
            elif res == "foreign":
                self._emitted.add(pid)
            # "partial": leave it out of _emitted so it is re-examined once the rest of the position closes

        report = {
            "open": [_position_to_open(mt5, p, off) for p in positions][:200],
            "closed": closed,
            "cashflows": [{"ticket": str(d.ticket), "time": _iso(d.time, off), "amount": d.profit} for d in cash][:200],
            "reconcile": self._first and complete,
        }
        self._cash.update(d.ticket for d in cash[:200])
        if complete:
            self._first = False
        return report

    def flush(self) -> dict | None:
        """One last look right before the terminal shuts down (e.g. after 'close all')."""
        self._next_at = 0.0
        return self.poll()
