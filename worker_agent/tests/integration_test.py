"""Backend (real HTTP, uvicorn) + real agent.py + mock terminal. Run: python integration_test.py"""
import base64, os, subprocess, sys, tempfile, time, requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
tmp = tempfile.mkdtemp()
env = {**os.environ, "APP_ROLE": "all", "ENV": "dev", "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/i.db",
       "JWT_SECRET": "x" * 40, "DATA_ENC_KEY": base64.b64encode(os.urandom(32)).decode(),
       "LOCAL_KMS_MASTER_KEY": base64.b64encode(os.urandom(32)).decode(), "ADMIN_API_KEY": "adm",
       "REQUIRE_2FA_FOR_ACCOUNTS": "false", "REQUIRE_EMAIL_VERIFICATION": "false", "PYTHONPATH": os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "quant"), "ENFORCE_SUBSCRIPTION": "false", "RATE_LIMIT_ENABLED": "false"}
srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8765", "--log-level", "warning"],
                       cwd=f"{ROOT}/backend", env=env)
B = "http://127.0.0.1:8765"
try:
    for _ in range(50):
        try: requests.get(B + "/healthz", timeout=1); break
        except requests.RequestException: time.sleep(0.2)
    tok = requests.post(B + "/internal/admin/workers", headers={"X-Admin-Key": "adm"}, json={"name": "win-1"}).json()["token"]
    os.makedirs(f"{tmp}/template"); open(f"{tmp}/template/terminal64.exe", "w").write("x")
    aenv = {**os.environ, "ORCH_URL": B, "ALLOW_INSECURE_HTTP": "1", "WORKER_TOKEN": tok, "SYNC_INTERVAL": "0.5",
            "TERMINALS_DIR": f"{tmp}/terminals", "MT5_TEMPLATE_DIR": f"{tmp}/template",
            "WORKER_SCRIPT": os.path.join(ROOT, "worker_agent/tests/mock_terminal.py")}
    agent = subprocess.Popen([sys.executable, "agent.py"], cwd=f"{ROOT}/worker_agent", env=aenv)

    def wait(fn, want, what, t=20):
        end = time.time() + t
        while time.time() < end:
            v = fn()
            if v == want: print("OK  ", what); return
            time.sleep(0.4)
        raise SystemExit(f"FAIL {what}: got {v!r}, wanted {want!r}")

    requests.post(B + "/auth/register", json={"email": "i@example.com", "password": "correct-horse-battery"})
    H = {"Authorization": "Bearer " + requests.post(B + "/auth/login", json={"email": "i@example.com", "password": "correct-horse-battery"}).json()["access_token"]}
    time.sleep(1.5)  # let the agent come online

    bad = requests.post(B + "/accounts", headers=H, json={"login": "11112222", "server": "Exness-MT5Real19", "password": "wrong"}).json()
    wait(lambda: requests.get(f"{B}/accounts/{bad['id']}", headers=H).json()["status"], "failed", "bad credentials -> failed")
    good = requests.post(B + "/accounts", headers=H, json={"login": "33334444", "server": "Exness-MT5Real19", "password": "good-password"}).json()
    wait(lambda: requests.get(f"{B}/accounts/{good['id']}", headers=H).json()["status"], "active", "good credentials -> active (validated via agent)")

    requests.post(f"{B}/bot/{good['id']}/start", headers=H)
    st = lambda: requests.get(f"{B}/bot/{good['id']}/status", headers=H).json()
    wait(lambda: st()["status"], "running", "start -> running")
    wait(lambda: (st()["equity"] or 0) > 1000, True, "live equity flowing to dashboard API")
    wait(lambda: len(requests.get(f"{B}/accounts/{good['id']}/trades", params={"status": "closed"}, headers=H).json()["items"]), 1, "closed trade reached the API via agent")
    wait(lambda: [t["symbol"] for t in requests.get(f"{B}/accounts/{good['id']}/trades", params={"status": "open"}, headers=H).json()["items"]], ["XAUUSD"], "open position reached the API")
    wait(lambda: requests.get(f"{B}/accounts/{good['id']}/stats", headers=H).json().get("net_profit"), 49.1, "stats computed from reported trades")
    wait(lambda: len(requests.get(f"{B}/accounts/{good['id']}/equity", params={"range": "1d"}, headers=H).json()["points"]) >= 1, True, "equity curve is being recorded")
    requests.post(f"{B}/bot/{good['id']}/stop", headers=H)
    wait(lambda: st()["status"], "stopped", "stop -> stopped")
    left = os.listdir(f"{tmp}/terminals")
    print("terminal dirs left after stop:", left)
    assert good["id"] not in left, "terminal dir was not wiped"
    print("ALL INTEGRATION CHECKS PASSED")
finally:
    try: agent.terminate()
    except Exception: pass
    srv.terminate()
