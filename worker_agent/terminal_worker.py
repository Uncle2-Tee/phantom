"""One process per MT5 terminal (the MetaTrader5 package binds to a single terminal per process).

Protocol with agent.py (newline-delimited JSON):
  stdin  line 1 : credentials {"login","server","password","risk":{...}}   (never written to disk)
  stdin  later  : {"cmd": "stop" | "close_all" | "pause_entries" | "resume"}
  stdout        : {"event": "state", "data": {...}}  /  {"event": "validate", "data": {...}}
"""
import argparse
import json
import os
import queue
import sys
import threading
import time
from datetime import datetime, timezone

from risk import RiskSettings, breach, check_order
from strategy import CloseIntent, load_strategy
from trade_sync import MAGIC, TradeSync

LOOP_SECONDS = 2


def emit(event: str, **data):
    print(json.dumps({"event": event, "data": data}), flush=True)


def _filling(mt5, sym):
    fm = sym.filling_mode
    if fm & 1:
        return mt5.ORDER_FILLING_FOK
    if fm & 2:
        return mt5.ORDER_FILLING_IOC
    return mt5.ORDER_FILLING_RETURN


def send_order(mt5, i) -> bool:
    sym = mt5.symbol_info(i.symbol)
    if sym is None or not mt5.symbol_select(i.symbol, True):
        return False
    tick = mt5.symbol_info_tick(i.symbol)
    buy = i.side == "buy"
    req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": i.symbol, "volume": float(i.volume),
           "type": mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL,
           "price": tick.ask if buy else tick.bid, "sl": float(i.sl or 0), "tp": float(i.tp or 0),
           "deviation": 20, "magic": MAGIC, "comment": i.comment[:30],
           "type_time": mt5.ORDER_TIME_GTC, "type_filling": _filling(mt5, sym)}
    res = mt5.order_send(req)
    return res is not None and res.retcode == mt5.TRADE_RETCODE_DONE


def close_symbol(mt5, symbol: str):
    """Close this bot's positions on one symbol (used by strategy exits and reversals)."""
    for p in mt5.positions_get(symbol=symbol) or ():
        if p.magic != MAGIC:
            continue
        sym, tick = mt5.symbol_info(p.symbol), mt5.symbol_info_tick(p.symbol)
        if sym is None or tick is None:
            continue
        buy = p.type == mt5.POSITION_TYPE_BUY
        mt5.order_send({"action": mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume,
                        "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY, "position": p.ticket,
                        "price": tick.bid if buy else tick.ask, "deviation": 20, "magic": MAGIC,
                        "comment": "strategy exit", "type_time": mt5.ORDER_TIME_GTC, "type_filling": _filling(mt5, sym)})


def close_all(mt5):
    for p in mt5.positions_get() or ():
        sym = mt5.symbol_info(p.symbol)
        tick = mt5.symbol_info_tick(p.symbol)
        if sym is None or tick is None:
            continue
        buy = p.type == mt5.POSITION_TYPE_BUY
        mt5.order_send({"action": mt5.TRADE_ACTION_DEAL, "symbol": p.symbol, "volume": p.volume,
                        "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY, "position": p.ticket,
                        "price": tick.bid if buy else tick.ask, "deviation": 20, "magic": MAGIC,
                        "comment": "close_all", "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": _filling(mt5, sym)})


class Ctx:
    def __init__(self, mt5, account, positions):
        self.mt5, self.account, self.positions = mt5, account, positions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--terminal-dir", required=True)
    ap.add_argument("--validate", action="store_true")
    args = ap.parse_args()

    creds = json.loads(sys.stdin.readline())
    import MetaTrader5 as mt5  # Windows only

    ok = mt5.initialize(path=os.path.join(args.terminal_dir, "terminal64.exe"),
                        login=int(creds["login"]), password=creds["password"],
                        server=creds["server"], portable=True, timeout=60000)
    creds["password"] = None
    if not ok:
        code, msg = mt5.last_error()
        if args.validate:
            emit("validate", ok=False, detail=f"MT5 login failed ({code}): {msg}")
        else:
            emit("state", state="error", error=f"MT5 init failed ({code}): {msg}"[:300])
        sys.exit(2)

    if args.validate:
        info = mt5.account_info()
        emit("validate", ok=info is not None, trade_mode=getattr(info, "trade_mode", None),
             detail=None if info else "no account info")
        mt5.shutdown()
        sys.exit(0 if info else 2)

    rs = RiskSettings.from_dict(creds.get("risk"))
    strategy = load_strategy(creds.get("strategy"))
    cmds: "queue.Queue[dict]" = queue.Queue()

    def reader():
        for line in sys.stdin:
            try:
                cmds.put(json.loads(line))
            except ValueError:
                pass
        cmds.put({"cmd": "stop"})  # agent died -> shut down cleanly

    threading.Thread(target=reader, daemon=True).start()

    tsync = TradeSync(mt5)
    if hasattr(strategy, "bind_clock"):
        strategy.bind_clock(tsync.clock)
    remote_paused, risk_kind, risk_reason = False, None, None
    day, day_start_eq, peak_eq, bad_reads = None, 0.0, 0.0, 0
    emit("state", state="running")

    while True:
        stop = False
        while not cmds.empty():
            c = cmds.get().get("cmd")
            if c == "stop":
                stop = True
            elif c == "close_all":
                close_all(mt5)
            elif c == "pause_entries":
                remote_paused = True
            elif c == "resume":
                remote_paused = False
        if stop:
            break

        info = mt5.account_info()
        if info is None:
            bad_reads += 1
            if bad_reads >= 10:
                emit("state", state="error", error="lost connection to MT5 terminal")
                sys.exit(3)
            time.sleep(LOOP_SECONDS)
            continue
        bad_reads = 0

        today = datetime.now(timezone.utc).date()
        if today != day:
            day, day_start_eq = today, info.equity
            if risk_kind == "daily_loss":            # daily limit resets at 00:00 UTC
                risk_kind, risk_reason = None, None
        peak_eq = max(peak_eq, info.equity)

        positions = mt5.positions_get() or ()
        if risk_kind is None:
            b = breach(info.equity, day_start_eq, peak_eq, rs)
            if b:
                risk_kind, risk_reason = b
                close_all(mt5)

        if risk_kind is None and not remote_paused:
            try:
                for intent in strategy.on_tick(Ctx(mt5, info, positions)):
                    if isinstance(intent, CloseIntent):
                        close_symbol(mt5, intent.symbol)
                        continue
                    ok_, why = check_order(intent, len(mt5.positions_get() or ()), rs)
                    if ok_:
                        send_order(mt5, intent)
                    else:
                        print(f"order blocked by risk gate: {why}", file=sys.stderr, flush=True)
            except Exception as e:  # noqa: BLE001  strategy bugs must not kill the risk loop
                emit("state", state="error", error=f"strategy error: {type(e).__name__}")
                sys.exit(4)

        state = "paused_risk" if risk_kind else ("paused" if remote_paused else "running")
        emit("state", state=state, balance=info.balance, equity=info.equity,
             open_positions=len(positions), error=risk_reason)
        try:
            rep = tsync.poll()
            if rep:
                emit("trades", **rep)
        except Exception as e:  # noqa: BLE001  history problems must never stop the risk loop
            print(f"trade sync error: {type(e).__name__}", file=sys.stderr, flush=True)
        time.sleep(LOOP_SECONDS)

    try:
        rep = tsync.flush()
        if rep:
            emit("trades", **rep)
    except Exception:  # noqa: BLE001
        pass
    mt5.shutdown()
    emit("state", state="stopped")
    sys.exit(0)


if __name__ == "__main__":
    main()
