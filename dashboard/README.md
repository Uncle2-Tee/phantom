# Caleb's PhantomBot dashboard (Next.js 14, App Router, TypeScript)

Consumes the FastAPI **public** API from `../backend`. No UI library; styling is one CSS file of design tokens.

## Run
```bash
cd dashboard
cp .env.example .env.local     # set BACKEND_URL / NEXT_PUBLIC_API_URL
npm install
npm run dev                    # http://localhost:3000
```
Backend `.env` must allow this origin, because the refresh cookie needs credentialed CORS:
```
CORS_ORIGINS=["http://localhost:3000"]
```

## Screens
| Route | What it does | Endpoints used |
|---|---|---|
| `/login`, `/register` | Sign in (with a 6-digit step when 2FA is on), create account | `/auth/login`, `/auth/register` |
| `/` Control | Bot state, live equity, **performance chart + stats**, start/stop, press-and-hold "close all", risk summary | `/accounts`, `/bot/{id}/*`, `/accounts/{id}/equity|stats` |
| `/trades` | Open trades (live) and closed trades (paged) with P/L, prices, hold time | `/accounts/{id}/trades` |
| `/accounts` | List accounts, add an MT5 account (password is write-only) | `/accounts` |
| `/accounts/[id]` | Replace password, edit risk limits, **choose a strategy and tune it**, remove account | `/accounts/{id}`, `/credentials`, `/risk` |
| `/billing` | Plan status, subscribe (hosted Paystack checkout), cancel renewal | `/billing/plans|status|checkout|cancel` |
| `/billing/return` | Where Paystack sends the customer back; confirms the payment server-side | `/billing/verify` |
| `/verify-email`, `/forgot-password`, `/reset-password` | Email confirmation and password reset (tokens are read from the URL, then removed from history) | `/auth/verify-email|forgot-password|reset-password` |
| `/security` | Set up 2FA with QR code, **alerts** (email/Telegram, per-type toggles, test buttons), sign out | `/auth/2fa/setup|enable`, `/auth/me` |

## How the session works (and why)
- The **access token lives only in memory**, never in localStorage, so injected scripts can't read it from storage.
  The **refresh token is an HttpOnly cookie** the backend sets. On every page load `AuthProvider` trades that cookie for a fresh access token.
- The backend rotates refresh tokens and treats reuse as theft (it revokes every session). So `refreshSession()` allows
  **one refresh in flight per tab** and takes a **Web Lock across tabs**. Without this, React Strict Mode or two open tabs would log users out.
- On a 401 the client refreshes once and retries the request.
- **Deploy requirement:** the cookie is `SameSite=Strict`, so the app and the API must be *same-site*
  (e.g. `app.example.com` and `api.example.com`). Different registrable domains will not work.

## Safety UX that matters
- Starting on a **live** account needs an explicit "real money" confirmation.
- Stopping with open positions asks whether to keep them open or close them. The bot's stop alone does not close trades.
- "Close all" is press-and-hold (1.2s), works with the keyboard (hold Space/Enter), and is only enabled while positions exist.
- A heartbeat older than 30s shows "Running, no data" instead of a stale green state.
- No password reveal toggle anywhere. The API never returns the password, so the UI has nothing to reveal.
- Backend timestamps are naive UTC; `parseUtc()` appends the zone before parsing so "updated 5s ago" is right in every timezone.

## The chart
`src/lib/chart.ts` holds the maths (scales, gridlines, hover lookup) as pure functions with tests; `EquityChart.tsx` is plain SVG, no chart library.
Hover or drag on touch to read exact values; arrow keys work when focused. Numbers beside it come from the API, which keeps
profit and return **net of deposits and withdrawals** and says so under the chart whenever the period contains one.

## Known gaps (the backend doesn't expose these yet)
- **Billing extras:** invoices/receipts and a "change card" flow.
- A "change password" screen for signed-in users.
- Not browser-tested in the build sandbox: it type-checks, builds, serves every route, and the CORS and cookie contract was verified against the live backend, but give the screens a real click-through, especially on a phone.

## Production
`npm run build && npm start` behind HTTPS. `next.config.mjs` sets a strict CSP (connect-src is limited to `BACKEND_URL / NEXT_PUBLIC_API_URL`),
`X-Frame-Options: DENY` and `nosniff`. Set `COOKIE_SECURE=true` on the backend. Fonts load from Google Fonts at runtime with system fallbacks;
swap to `next/font` self-hosting if you want zero third-party requests.
