"""Windows worker agent: pulls commands from the orchestrator and supervises MT5 terminal processes.

- Outbound HTTPS only (no inbound ports needed on the VPS).
- Credentials are fetched per start/validate command, piped to the child over stdin,
  and never written to disk. The child does NOT inherit this agent's environment (WORKER_TOKEN).
- Terminal folders are wiped on stop (WIPE_ON_STOP=1) so no broker session data lingers.
"""
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import requests

log = logging.getLogger("agent")
ACCT_RE = re.compile(r"^[0-9a-f]{32}$")  # defence in depth against path traversal
HERE = Path(__file__).resolve().parent


class Cfg:
    def __init__(self):
        e = os.environ
        self.url = e["ORCH_URL"].rstrip("/")
        self.token = e["WORKER_TOKEN"]
        self.capacity = int(e.get("CAPACITY", "8"))
        self.terminals_dir = Path(e.get("TERMINALS_DIR", r"C:\terminals"))
        self.template_dir = Path(e["MT5_TEMPLATE_DIR"])
        self.wipe_on_stop = e.get("WIPE_ON_STOP", "1") == "1"
        self.interval = float(e.get("SYNC_INTERVAL", "5"))
        self.lost_pause = float(e.get("LOST_PAUSE_SECONDS", "120"))
        self.ca = e.get("CA_BUNDLE") or True
        self.cert = (e["CLIENT_CERT"], e["CLIENT_KEY"]) if e.get("CLIENT_CERT") else None
        self.script = e.get("WORKER_SCRIPT", str(HERE / "terminal_worker.py"))
        if not self.url.startswith("https://") and e.get("ALLOW_INSECURE_HTTP") != "1":
            raise SystemExit("ORCH_URL must be https:// (set ALLOW_INSECURE_HTTP=1 for local dev only)")


def kill_under(directory: Path):
    """Kill any process whose executable lives inside `directory` (MT5 terminal64.exe)."""
    d = str(directory).lower()
    for p in psutil.process_iter(["exe"]):
        try:
            if p.info["exe"] and p.info["exe"].lower().startswith(d):
                p.kill()
        except (psutil.Error, OSError):
            pass


class TradeBuffer:
    """Holds trade data from one terminal until a sync succeeds. Closed trades and cash flows are re-sent until
    acknowledged (the backend upserts, so duplicates are harmless); the open snapshot is just the latest one."""

    def __init__(self, account_id: str):
        self.account_id = account_id
        self.open: list | None = None
        self.closed: dict[str, dict] = {}
        self.cashflows: dict[str, dict] = {}
        self.reconcile = False

    def merge(self, ev: dict):
        self.open = ev.get("open", self.open)
        for t in ev.get("closed", []):
            self.closed[t["position_id"]] = t
        for c in ev.get("cashflows", []):
            self.cashflows[c["ticket"]] = c
        self.reconcile = self.reconcile or bool(ev.get("reconcile"))

    def report(self, max_closed: int = 500, max_cf: int = 200) -> dict | None:
        if self.open is None and not self.closed and not self.cashflows:
            return None
        closed, cf = list(self.closed.values())[:max_closed], list(self.cashflows.values())[:max_cf]
        complete = len(closed) == len(self.closed) and len(cf) == len(self.cashflows)
        return {"account_id": self.account_id, "open": self.open, "closed": closed, "cashflows": cf,
                "reconcile": self.reconcile and complete and self.open is not None}

    def ack(self, rep: dict):
        for t in rep["closed"]:
            self.closed.pop(t["position_id"], None)
        for c in rep["cashflows"]:
            self.cashflows.pop(c["ticket"], None)
        if rep["reconcile"]:
            self.reconcile = False


class Managed:
    def __init__(self, account_id: str, proc: subprocess.Popen, tdir: Path):
        self.account_id, self.proc, self.dir = account_id, proc, tdir
        self.stop_requested = False
        self.state: dict = {"account_id": account_id, "state": "starting"}
        self.trades = TradeBuffer(account_id)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("event") == "state":
                self.state.update(m["data"])
            elif m.get("event") == "trades":
                self.trades.merge(m["data"])

    def send(self, obj: dict):
        try:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def alive(self) -> bool:
        return self.proc.poll() is None

    def snapshot(self) -> dict:
        return {k: v for k, v in self.state.items()
                if k in ("account_id", "state", "balance", "equity", "open_positions", "error")}


class Agent:
    def __init__(self, cfg: Cfg):
        self.cfg = cfg
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {cfg.token}"
        self.http.verify, self.http.cert = cfg.ca, cfg.cert
        self.terminals: dict[str, Managed] = {}
        self.finished: list[dict] = []
        self.finished_trades: list[TradeBuffer] = []   # buffers of terminals that exited with undelivered data
        self.results: list[dict] = []
        self.lock = threading.Lock()
        self.last_ok = time.time()
        self.entries_paused = False
        self.running = True
        cfg.terminals_dir.mkdir(parents=True, exist_ok=True)
        self._clean_slate()

    # ---------------------------------------------------------- plumbing
    def post(self, path: str, body: dict | None = None) -> dict:
        r = self.http.post(self.cfg.url + path, json=body or {}, timeout=20)
        r.raise_for_status()
        return r.json()

    def add_result(self, cmd_id: str, ok: bool, detail: str | None = None, info: dict | None = None):
        with self.lock:
            self.results.append({"command_id": cmd_id, "ok": ok, "detail": (detail or "")[:300], "info": info})

    def _clean_slate(self):
        kill_under(self.cfg.terminals_dir)
        for d in self.cfg.terminals_dir.iterdir():
            if d.is_dir():
                shutil.rmtree(d, ignore_errors=True)

    def _prepare_dir(self, name: str) -> Path:
        dest = self.cfg.terminals_dir / name
        if not dest.exists():
            shutil.copytree(self.cfg.template_dir, dest)
        return dest

    def _wipe(self, d: Path):
        kill_under(d)
        shutil.rmtree(d, ignore_errors=True)

    def _spawn(self, tdir: Path, validate: bool = False) -> subprocess.Popen:
        env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "TEMP", "TMP") if k in os.environ}
        args = [sys.executable, self.cfg.script, "--terminal-dir", str(tdir)] + (["--validate"] if validate else [])
        log_dir = self.cfg.terminals_dir.parent / "agent-logs"
        log_dir.mkdir(exist_ok=True)
        return subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, env=env,
            stderr=open(log_dir / f"{tdir.name}.err.log", "ab"), cwd=str(HERE),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    # ---------------------------------------------------------- command handlers
    def handle(self, cmd: dict):
        cid, typ, acct = cmd["id"], cmd["type"], cmd["account_id"]
        try:
            if not ACCT_RE.match(acct):
                raise ValueError("bad account id")
            {"start": self.start, "stop": self.stop, "close_all": self.close_all,
             "validate": self.validate, "wipe": self.wipe}[typ](cid, acct)
        except Exception as e:  # noqa: BLE001  (messages never contain credentials)
            log.exception("command %s failed", typ)
            self.add_result(cid, False, f"{type(e).__name__}: {e}")

    def start(self, cid, acct):
        t = self.terminals.get(acct)
        if t and t.stop_requested:
            try:
                t.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                raise RuntimeError("previous instance still stopping")
            self._reap()
            t = self.terminals.get(acct)
        if t and t.alive():
            return self.add_result(cid, True, "already running")
        if len(self.terminals) >= self.cfg.capacity:
            raise RuntimeError("worker at capacity")
        creds = self.post(f"/internal/agent/commands/{cid}/credentials")
        tdir = self._prepare_dir(acct)
        proc = self._spawn(tdir)
        proc.stdin.write(json.dumps(creds) + "\n")
        proc.stdin.flush()
        creds.clear()
        self.terminals[acct] = Managed(acct, proc, tdir)
        self.add_result(cid, True, "launched")

    def stop(self, cid, acct):
        t = self.terminals.get(acct)
        if t and t.alive():
            t.stop_requested = True
            t.send({"cmd": "stop"})
        else:  # nothing running here: confirm so the orchestrator can settle the state
            with self.lock:
                self.finished.append({"account_id": acct, "state": "stopped"})
            self._wipe(self.cfg.terminals_dir / acct)
        self.add_result(cid, True)

    def close_all(self, cid, acct):
        t = self.terminals.get(acct)
        if not t:
            raise RuntimeError("not running")
        t.send({"cmd": "close_all"})
        self.add_result(cid, True)

    def wipe(self, cid, acct):
        if acct in self.terminals:
            return self.add_result(cid, False, "still running")
        self._wipe(self.cfg.terminals_dir / acct)
        self.add_result(cid, True)

    def validate(self, cid, acct):
        creds = self.post(f"/internal/agent/commands/{cid}/credentials")  # claim now, run in a thread
        threading.Thread(target=self._validate_worker, args=(cid, creds), daemon=True).start()

    def _validate_worker(self, cid, creds):
        tdir = self._prepare_dir(f"validate-{cid}")
        try:
            proc = self._spawn(tdir, validate=True)
            out, _ = proc.communicate(input=json.dumps(creds) + "\n", timeout=90)
            creds.clear()
            ev = None
            for line in out.splitlines():
                try:
                    m = json.loads(line)
                    if m.get("event") == "validate":
                        ev = m["data"]
                except ValueError:
                    pass
            if ev and ev.get("ok"):
                self.add_result(cid, True, info={"trade_mode": ev.get("trade_mode")})
            else:
                self.add_result(cid, False, (ev or {}).get("detail") or "validation failed")
        except subprocess.TimeoutExpired:
            proc.kill()
            self.add_result(cid, False, "validation timed out")
        except Exception as e:  # noqa: BLE001
            self.add_result(cid, False, f"{type(e).__name__}")
        finally:
            self._wipe(tdir)

    # ---------------------------------------------------------- supervision loop
    def _reap(self):
        for acct, t in list(self.terminals.items()):
            if t.alive():
                continue
            final = t.snapshot()
            if t.stop_requested and t.proc.returncode == 0:
                final["state"] = "stopped"
            elif final.get("state") != "error":
                final.update(state="error", error=final.get("error") or f"terminal exited (code {t.proc.returncode})")
            with self.lock:
                self.finished.append(final)
                if t.trades.report():
                    self.finished_trades.append(t.trades)
            if self.cfg.wipe_on_stop:
                self._wipe(t.dir)
            else:
                kill_under(t.dir)
            del self.terminals[acct]

    def sync_once(self):
        self._reap()
        with self.lock:
            results, finished = list(self.results), list(self.finished)
        live = [t.snapshot() for t in self.terminals.values()]
        states = [x for x in live if x["state"] != "stopped"] + finished
        buffers = [t.trades for t in self.terminals.values()] + list(self.finished_trades)
        reports = [(b, r) for b in buffers if (r := b.report())]
        resp = self.post("/internal/agent/sync", {"capacity": self.cfg.capacity, "states": states, "results": results,
                                                  "trades": [r for _, r in reports]})
        for b, r in reports:
            b.ack(r)
        with self.lock:
            self.finished_trades = [b for b in self.finished_trades if b.closed or b.cashflows]
            self.results = self.results[len(results):]
            self.finished = self.finished[len(finished):]
        self.last_ok = time.time()
        if self.entries_paused:  # contact restored
            self.entries_paused = False
            for t in self.terminals.values():
                t.send({"cmd": "resume"})
        if resp.get("global_pause"):
            for t in self.terminals.values():
                t.stop_requested = True
                t.send({"cmd": "stop"})
        else:
            for cmd in resp.get("commands", []):
                self.handle(cmd)

    def run(self):
        log.info("agent started; capacity=%s", self.cfg.capacity)
        while self.running:
            try:
                self.sync_once()
            except requests.RequestException as e:
                log.warning("orchestrator unreachable: %s", type(e).__name__)
                if time.time() - self.last_ok > self.cfg.lost_pause and not self.entries_paused:
                    log.error("contact lost > %ss: pausing new entries on all terminals", self.cfg.lost_pause)
                    self.entries_paused = True
                    for t in self.terminals.values():
                        t.send({"cmd": "pause_entries"})
            except Exception:  # noqa: BLE001
                log.exception("sync error")
            time.sleep(self.cfg.interval)

    def shutdown(self, *_):
        self.running = False
        for t in self.terminals.values():
            t.stop_requested = True
            t.send({"cmd": "stop"})
        time.sleep(3)
        for t in self.terminals.values():
            kill_under(t.dir)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    agent = Agent(Cfg())
    signal.signal(signal.SIGINT, agent.shutdown)
    signal.signal(signal.SIGTERM, agent.shutdown)
    agent.run()
