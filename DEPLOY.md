# Deploying without errors

The platform has **three parts**, and only one of them can live on Vercel or Netlify:

| Part | Where it runs |
|---|---|
| **Dashboard** (`dashboard/`, Next.js) | **Vercel or Netlify** |
| **Backend API** (`backend/`, FastAPI + database + background loops) | A container host: **Render** (blueprint included), Fly.io, Railway |
| **Worker** (`worker_agent/`, drives MetaTrader 5) | A Windows PC/VPS running MT5. Never a web host |

## Why you saw `404 NOT_FOUND`
Vercel/Netlify were pointed at the repository root, which has no website in it (the Next.js app is in `dashboard/`), so there was
nothing to serve. The backend also cannot run on those hosts, and without it the dashboard has nothing to log in to. The steps below fix both.

## Step 1: Deploy the backend (Render)
1. Push this repo to GitHub.
2. Render > **New > Blueprint** > choose the repo. It reads `render.yaml` and creates the API plus a Postgres database.
3. When asked, fill in:
   - `DATA_ENC_KEY` and `LOCAL_KMS_MASTER_KEY`: two different values from `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`
   - `FRONTEND_URL`: your dashboard address (you get it in step 2; you can edit it afterwards)
   - `MAIL_FROM` and `RESEND_API_KEY`: the backend refuses to start in production with console email
4. Wait for the deploy, then open `https://<your-api>.onrender.com/healthz`. It must answer `ok`.

Other hosts: build the root `Dockerfile` (build context = repo root), use a Postgres URL (`postgres://` is accepted and converted), and set
the same variables as `render.yaml`. The ones that matter: `ENV=prod`, `COOKIE_SECURE=true`, `COOKIE_PATH=/api/auth`, `TRUST_PROXY=true`.

## Step 2: Deploy the dashboard

### Vercel (recommended settings)
1. New Project > import the repo.
2. **Root Directory: `dashboard`** (Settings > General). This is the setting that was missing.
3. Environment Variables: `BACKEND_URL` = `https://phantom-api-zsqg.onrender.com` (https, no trailing slash).
4. Deploy. (If you leave the Root Directory empty, the root `vercel.json` also builds the dashboard, but setting it is more reliable.)

### Netlify
1. Add new site > import the repo. `netlify.toml` already sets the base directory (`dashboard`), build command and Node 20.
2. Site settings > Environment variables: `BACKEND_URL` = `https://phantom-api-zsqg.onrender.com`.
3. Deploy.

If `BACKEND_URL` is missing the build stops with a message saying exactly that. That is deliberate: a dashboard built without it would load
fine and then fail every login.

## Step 3: Connect them
Set the backend's `FRONTEND_URL` to the dashboard's address (used in verification and password-reset emails and for the Paystack return),
redeploy the backend, and register an account from the dashboard.

No CORS setup is needed: the dashboard calls its own `/api/...` path and Vercel/Netlify forward it to the backend. That also keeps the login
cookie first-party. (Calling the API on a different domain directly would silently log you out on every refresh, because the cookie is `SameSite=Strict`.)

## Existing database
Run the two SQL statements at the bottom of `README.md` (adds the strategy `mode` column, clears removed strategies).

## Checklist if something is wrong
| Symptom | Cause |
|---|---|
| `404 NOT_FOUND` on the Vercel/Netlify URL | Root Directory is not `dashboard` (Vercel) / base directory ignored (Netlify) |
| Build stops: "BACKEND_URL is not set" | Add the variable and redeploy |
| Login says it can't reach the server / 502 | Backend asleep or down: open `/healthz`. Free Render instances sleep, the first request is slow |
| Logged out on every refresh | Backend `COOKIE_PATH` is not `/api/auth`, or `COOKIE_SECURE` is not `true` |
| Everyone gets "Too many requests" | Backend `TRUST_PROXY` is not `true` (every user looks like the same IP) |
| Backend crashes at start | It lists the missing production setting in the log (JWT secret, cookie, mail) |
| Netlify: "Secrets scanning found secrets" | Keep `SECRETS_SCAN_OMIT_KEYS` in `netlify.toml` |
