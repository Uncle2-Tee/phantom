"""Stands in for terminal_worker.py on machines without MT5 (same stdin/stdout protocol)."""
import json, sys, threading, time

def emit(event, **d): print(json.dumps({"event": event, "data": d}), flush=True)

creds = json.loads(sys.stdin.readline())
if "--validate" in sys.argv:
    emit("validate", ok=creds["password"] != "wrong", trade_mode=0, detail=None if creds["password"] != "wrong" else "MT5 login failed (-6): Authorization failed")
    sys.exit(0 if creds["password"] != "wrong" else 2)
stop = threading.Event()
def reader():
    for line in sys.stdin:
        if json.loads(line).get("cmd") == "stop": stop.set()
    stop.set()
threading.Thread(target=reader, daemon=True).start()
emit("trades", reconcile=True,
     open=[{"position_id": "201", "symbol": "XAUUSD", "side": "sell", "volume": 0.02, "open_time": "2026-11-04T08:00:00+00:00",
            "open_price": 2400.0, "sl": 2410.0, "tp": None, "profit": -3.0}],
     closed=[{"position_id": "101", "symbol": "EURUSD", "side": "buy", "volume": 0.1, "open_time": "2026-11-04T06:00:00+00:00",
              "open_price": 1.08, "close_time": "2026-11-04T07:00:00+00:00", "close_price": 1.085, "profit": 49.1, "commission": -0.7, "swap": -0.2}],
     cashflows=[{"ticket": "1", "time": "2026-11-03T12:00:00+00:00", "amount": 1000.0}])
eq = 1000.0
while not stop.is_set():
    eq += 0.5
    emit("state", state="running", balance=1000.0, equity=eq, open_positions=0)
    time.sleep(0.5)
emit("state", state="stopped"); sys.exit(0)
