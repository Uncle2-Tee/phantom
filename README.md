> **Deploying?** Read [DEPLOY.md](DEPLOY.md) first: the dashboard goes on Vercel/Netlify with Root Directory `dashboard`, the backend on a container host.

# Trading Platform: FastAPI backend + Windows worker agent + Next.js dashboard

Folders: `backend/` (API + orchestrator), `worker_agent/` (Windows VPS), `dashboard/` (Next.js UI, see its README).

```
Dashboard ──HTTPS──> PUBLIC API (APP_ROLE=public)        INTERNAL API (APP_ROLE=internal)
                      auth, accounts, bot control   ───>  orchestrator, KMS decrypt, agent sync
                      can ENCRYPT, can't decrypt   Postgres        ▲ (private network, HTTPS/mTLS)
                                                                    │  outbound-only polling
                                                      Windows VPS: agent.py ──> terminal_worker.py ──> MT5 ──> broker
```

**Why two services:** the public API only writes ciphertext and `Command` rows. Only the internal
service holds decrypt permission, so a compromised web tier can't read broker passwords.
**Why pull-based agents:** VPSes need zero inbound ports (no RDP/API exposed); they only dial out.

## Run locally (everything in one process)
```bash
cd backend
pip install -r requirements.txt
cp .env.example .env        # fill DATA_ENC_KEY, LOCAL_KMS_MASTER_KEY, ADMIN_API_KEY (see file for the generator)
uvicorn app.main:app --reload          # docs at /docs (dev only)
pytest -q tests                        # 43 tests: auth, email/reset, alerts, Telegram, credentials, failover, billing, equity/trades, strategies API
(cd ../quant && python -m pytest -q tests)   # 61 tests: indicators, strategies, engine mechanics, no-look-ahead, research tools, live parity
(cd ../worker_agent && ORCH_URL=http://x WORKER_TOKEN=t MT5_TEMPLATE_DIR=/tmp python -m pytest -q tests/test_trade_sync.py)
(cd ../dashboard && node --experimental-strip-types --test tests/chart.test.mjs)
python ../worker_agent/tests/integration_test.py   # real HTTP + real agent + mock terminal
```

## Production layout
| Service | Env | Permissions |
|---|---|---|
| public API (internet-facing, behind Cloudflare/WAF) | `APP_ROLE=public`, `ENV=prod`, `COOKIE_SECURE=true` | DB, `kms:Encrypt` only, `DATA_ENC_KEY` |
| internal API + monitor (private network) | `APP_ROLE=internal`, `ADMIN_API_KEY` | DB, `kms:Decrypt` |
| Windows workers | agent only | outbound HTTPS to internal API; no DB, no KMS |

Run the internal service as a **single replica** (it runs the monitor loop) until you add a leader lock.
Use Postgres (`postgresql+asyncpg://...`) and Alembic migrations (`init_db()` is dev-only).

## Add a worker
```bash
curl -X POST https://internal.example.com/internal/admin/workers \
  -H "X-Admin-Key: $ADMIN_API_KEY" -H "Content-Type: application/json" \
  -d '{"name":"vps-1","capacity":8}'
# -> {"worker_id": "...", "token": "<id>.<secret>"}   (shown once; only a hash is stored)
```
Kill switch: `POST /internal/admin/global-pause {"enabled": true}` stops every bot on next sync (<= 5s).

## Windows VPS setup
1. Windows Server, RDP closed to the internet (VPN/bastion only). Firewall: inbound deny-all.
2. Install MT5 from your broker once, then copy the install folder to `C:\mt5-template`
   (don't log in; disable auto-update/news). Agent clones it per account in portable mode.
3. Install Python 3.11+ (64-bit), `pip install -r requirements.txt`.
4. Copy `agent.py terminal_worker.py risk.py strategy.py` to `C:\agent\`.
5. Set machine env vars from `agent.env.example` (token in the service's environment, not a shared file).
6. Run as a service with [NSSM](https://nssm.cc): `nssm install PhantomAgent python C:\agent\agent.py`,
   run under a dedicated **low-privilege** local user, restart on failure.
7. ACLs: `C:\terminals` readable only by that service user; logs in `C:\agent-logs`.
8. Capacity: ~300-500 MB RAM per terminal. Set `CAPACITY` accordingly; the orchestrator keeps 20% headroom.

## Strategies and backtesting (`quant/`)
4 strategies (EMA 10/20 cross, EMA & MA crossover, Smart EMA signals, EMA 20/50/100/200 stack) and a recommender
behind one plugin interface, a backtest harness (out-of-sample sweeps, walk-forward, Monte Carlo, HTML reports) and a live runner that executes the **same classes** on the worker.
See `quant/README.md` for commands, provenance of every strategy, and limits.

- **Two modes per account:** `mode: "manual"` (the user picks the strategy and parameters) or `mode: "auto"` ("Recommend for me": the worker backtests every strategy on recent MT5 history when the bot starts, runs the best one only if it held up out-of-sample, and otherwise stays out and only monitors).
- **Assigning a strategy:** `PUT /accounts/{id}/strategy` (validated by the same registry; risk hard-capped at 2%; real/unknown-mode accounts need `confirm_live`). No strategy = monitor only.
- **Delivery:** the saved config is re-validated and sent to the worker with the start credentials. An invalid config means *no trading*, never wrong trading.
- **Deploy:** copy `quant/` next to the worker agent (`C:\agent\quant`); `pip install -e quant` for the backend.
- **Dashboard:** account page > Strategy; the Control screen says plainly when no strategy is assigned.

## Email verification, password reset and alerts
**Email** (`app/mail.py`): `console` (dev: prints the email, including the link, in the server terminal), `smtp`, `resend`. Production refuses to start on `console`.
Set up SPF, DKIM and DMARC for the sending domain, or verification emails will land in spam.

| Flow | Behaviour |
|---|---|
| Verify email | Link emailed at signup (24 h, single use). Until confirmed: can't connect an account, start a bot or open checkout (403 `email_not_verified`). Works from any device. |
| Password reset | `POST /auth/forgot-password` answers identically for known and unknown emails; max 3 mails/hour/account. Link lasts 30 min, single use, only the newest works. Reset signs out **every** session, clears lockout, marks the email verified (they proved the inbox), and emails "password changed". **2FA still applies** after a reset. |
| Tokens | Only SHA-256 hashes stored; atomic single-use consume; nothing sensitive left in the outbox after sending. |

**Alerts** (risk pauses, bot errors, payment failures, plan lapse): written to a **transactional outbox** in the same transaction as the event, then delivered by the internal service with retries.
- Email and Telegram, per-user toggles per alert type. Alerts only go to a *confirmed* email.
- Fired on the **transition** into a state (not every cycle). Extra rate limits: bot errors once per 30 min (a distinct "stopped retrying" message always gets through), risk pause once per 6 h, payment failure once per 12 h.
- Retries with backoff (30 s, 2 min, 10 min, 1 h, then dead); Telegram `retry_after` honoured; a user who blocks the bot is switched off, not retried forever; a crash mid-send is recovered (at-least-once).
- Telegram link flow: dashboard mints a 15-min single-use code, user presses Start in the bot, the webhook (secret-token header, fail-closed) binds the chat. Private chats only. `/stop` unlinks.
- **Setup:** see the Telegram block in `backend/.env.example`. The public API needs `TELEGRAM_WEBHOOK_SECRET` + `TELEGRAM_BOT_USERNAME`; only the internal service needs the bot token.

**Gaps:** no "change password" or "change email" screen yet (reset covers forgotten passwords); no per-account alert muting; no bounce/complaint handling from the mail provider; Telegram has no inline buttons (e.g. "close all" from chat, deliberately left out for safety).

## Trades and equity history
**Flow:** terminal process (`trade_sync.py`) → agent (buffers until acknowledged) → `POST /internal/agent/sync` → Postgres → dashboard.

| Endpoint | Returns |
|---|---|
| `GET /accounts/{id}/equity?range=1d\|7d\|30d\|90d\|all` | Down-sampled equity curve (≤ ~240 points) + summary: profit, return %, max drawdown, high/low, cash flows |
| `GET /accounts/{id}/stats?range=` | Closed-trade stats: win rate, profit factor, avg win/loss, best/worst, avg hold |
| `GET /accounts/{id}/trades?status=open\|closed&limit=&offset=` | Paged trades, newest first |

**Rules that keep the numbers honest**
- **Deposits are not profit.** Profit = equity change minus net deposits/withdrawals; return uses *Modified Dietz*; drawdown is measured on the cash-flow-adjusted curve, so a withdrawal never looks like a loss.
- Equity timestamps are **our receive time** (UTC), so broker clock quirks can't distort the chart. Sampling is throttled: one point per 5 min, or per 30 s when equity moves ≥ 0.25%. Retention 400 days.
- Trades are upserted by `(account, position_id)`: redelivery is harmless, a late "open" snapshot can't reopen a closed trade, and sl/tp already known are never blanked by a closed report.
- Only the worker that runs a bot may write history for it; reports are size-capped and validated.
- Deleting an account deletes its trades, equity points and cash flows.
- Profit factor is `null` (not infinity) until there is a losing trade.

**Worker-side caveats (verify on a real terminal before trusting trade times)**
- MT5's Python API returns **broker-server time presented as UTC**. `trade_sync.ServerClock` learns the offset from a *live* quote (tick must advance between samples; offset must round to a 15-minute multiple within 90 s) and **holds back trade reports until it is known**. So a bot started on a closed market reports trades once ticks flow. Equity is unaffected.
- Only positions opened by the bot's magic number (`770077`) are listed. Equity covers the whole account, so manual trades move the curve but don't appear in the trade list.
- A position counts as closed only when exit volume ≥ entry volume. The first report after a start covers the last 30 days (and reconciles stale "open" rows); later polls look back 2 days and re-fetch each candidate by position id so a trade opened last week still resolves.
- Tables are new (`equity_points`, `trades`, `cash_flows`), so `init_db()` creates them. Use Alembic in production.

## Billing (Paystack subscriptions)
**Setup**
1. Paystack Dashboard > Plans: create a monthly and a yearly plan. Put the `PLN_` codes and amounts (minor units) in `.env`.
2. Dashboard > Settings > API Keys & Webhooks: set the webhook URL to `https://<public-api>/webhooks/paystack`
   (test and live keys have separate webhook settings). Use `sk_test_` keys until the whole flow has passed.
3. `FRONTEND_URL` must be the dashboard's origin: Paystack sends customers back to `{FRONTEND_URL}/billing/return`.

**How access is decided** (`app/billing.py`, one place)
- Webhooks are the source of truth: HMAC-SHA512 of the *raw* body, constant-time compare, 256 KB cap, optional IP allowlist.
  Replays are ignored (body-hash ledger, committed atomically with the effects); a processing failure returns 500 so Paystack retries.
- The checkout redirect is never trusted. `POST /billing/verify` re-asks Paystack server-to-server and shares the same idempotent path as the webhook.
- Access = status in (active, non_renewing, past_due) **and** `now < period end + BILLING_GRACE_DAYS`. A failed renewal degrades gracefully.
- Charges are rejected if the plan isn't one of yours, the amount is under the configured plan amount, or the currency differs.
- The subscription gate covers **new starts** (402) and **bots already running**: the orchestrator's monitor loop stops bots of lapsed or disputed users.
  Open positions are left open on purpose (force-closing realises losses the user didn't choose).
- The `email_token` Paystack needs for cancelling is sealed at rest. Card data never touches your servers (hosted checkout).
- Manual grants for comps or off-Paystack payments: `POST /internal/admin/grant {"email","days"}` with the admin key.

**Handled events:** `charge.success`, `subscription.create`, `invoice.payment_failed`, `subscription.not_renew`, `subscription.disable`, `charge.dispute.create`.

## Security properties implemented
- Argon2id passwords, 15-min JWT access tokens, rotating refresh tokens in HttpOnly+SameSite=Strict cookie,
  **reuse detection** (replaying a rotated token revokes all sessions), lockout after 5 failures, TOTP 2FA (secret encrypted at rest).
- Broker passwords: AES-256-GCM envelope encryption, KMS-wrapped data key, AAD bound to the account id.
- Passwords are **write-only**: no response model contains them; validation errors are scrubbed (FastAPI's default 422 echoes input).
- Credentials leave the internal API only via a **single-use claim** tied to one command and one worker, `Cache-Control: no-store`, audit-logged.
- Child terminals don't inherit the agent's environment (token isn't visible to them); creds travel over stdin only.
- Terminal folders wiped on stop; orphan terminals killed on agent start.
- Hard risk limits (daily loss, drawdown, max lot, max trades, SL required) enforced inside the terminal process, independent of strategy.
- Fail-safe: if the agent can't reach the orchestrator for `LOST_PAUSE_SECONDS`, new entries are paused.
- Same 404 for "not yours" vs "doesn't exist"; per-IP rate limits; security headers; docs disabled outside dev.

## NOT implemented yet (do before real money)
- TOTP replay protection; change-password and change-email screens.
- Billing gaps: refunds (`refund.*`) aren't handled; no card-update link; no lifetime/one-time plan; no receipts or emails; dunning is Paystack's own retry schedule.
- **Test in Paystack test mode first**, including a failed card, a cancel, and a real renewal cycle (create a short-interval test plan). Confirm that checkout works with `plan` and no `amount` on your account.
- MetaApi strategy runner (account creation + validation exist; `/bot/start` returns 501 for `provider=metaapi`). Verify SDK calls against current MetaApi docs.
- Real strategy: `strategy.py` ships a no-op. Backtest, then forward-test on demo for months.
- Running each terminal under its **own Windows user** (documented hardening; needs `CreateProcessAsUser`/`runas` plumbing).
- Redis-backed rate limiting, Alembic migrations, leader election for the monitor, mTLS between agent and internal API, Sentry/metrics.
- Worker capacity race: two simultaneous starts can both pick the last free slot (soft limit; the agent enforces a hard cap and fails the start, and the monitor retries elsewhere).
- Python can't reliably zero strings in memory; the password lives in the child's heap for the session. Treat the VPS as a trust boundary.
- Penetration test + legal review (managed-account/advisory rules, broker T&Cs) before taking live client money.

## Upgrading an existing database (strategy replacement)
There are no migrations in dev (`create_all`), so on an existing database run:
```sql
ALTER TABLE account_strategies ADD COLUMN mode VARCHAR(8) NOT NULL DEFAULT 'manual';
-- Accounts still pointing at a removed strategy would be sent to the worker with no strategy (monitor only, never wrong trading). Clear them:
DELETE FROM account_strategies WHERE strategy NOT IN ('ema_cross','ema_ma_cross','smart_ema','ema_ribbon','auto');
```
"# phantom" 
