import type { Account, AccountCreate, AccountStrategy, AlertPrefs, BillingStatus, BotStatus, EquityResponse, NotificationsOverview, Plan, RangeKey, RiskSettings, StrategyCatalog, TradeStats, TradesPage, User } from "./types";

// Default "/api": same-origin, proxied to the backend by next.config.mjs. That keeps the login cookie first-party, so
// SameSite=Strict works and CORS is not needed. Local dev can set an absolute URL instead (see .env.example).
const BASE = (process.env.NEXT_PUBLIC_API_URL || "/api").replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : "Request failed");
  }
}

/** Human-readable text for any API failure (handles FastAPI's 422 list too). */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail;
    if (typeof d === "string") return friendly(e.status, d);
    if (Array.isArray(d) && d.length) {
      const f = d[0] as { loc?: unknown[]; msg?: string };
      const field = Array.isArray(f.loc) ? String(f.loc[f.loc.length - 1]) : "";
      return field ? `${field}: ${f.msg}` : String(f.msg);
    }
    return friendly(e.status, "");
  }
  return "Can't reach the server. Check your connection and try again.";
}

function friendly(status: number, detail: string): string {
  if (detail === "email_not_verified") return "Confirm your email address first. We sent you a link when you signed up.";
  if (status === 402) return "An active subscription is required for this.";
  if (status === 429) return "Too many attempts. Wait a few minutes and try again.";
  if (status === 503) return detail || "No trading capacity is free right now. Try again in a minute.";
  if (status >= 500) return "Something went wrong on our side. Try again.";
  return detail || "Request failed.";
}

// ---- session: the access token lives ONLY in memory; the refresh token is an HttpOnly cookie ----
let accessToken: string | null = null;
let inflightRefresh: Promise<string | null> | null = null;

export const hasToken = () => accessToken !== null;
export const clearToken = () => { accessToken = null; };

async function doRefresh(): Promise<string | null> {
  try {
    const r = await fetch(`${BASE}/auth/refresh`, { method: "POST", credentials: "include" });
    if (!r.ok) { accessToken = null; return null; }
    accessToken = (await r.json()).access_token as string;
    return accessToken;
  } catch {
    return null;
  }
}

/**
 * Rotating refresh tokens + reuse detection means two simultaneous refreshes would log the user out.
 * Guard: one in-flight promise per tab, and a Web Lock across tabs (cookie jar is shared).
 */
export function refreshSession(): Promise<string | null> {
  if (inflightRefresh) return inflightRefresh;
  const locks = typeof navigator !== "undefined" ? (navigator as Navigator & { locks?: LockManager }).locks : undefined;
  const p: Promise<string | null> = (async () =>
    locks ? ((await locks.request("pp-refresh", () => doRefresh())) as unknown as string | null) : doRefresh())();
  inflightRefresh = p.finally(() => { inflightRefresh = null; });
  return inflightRefresh;
}

type Opts = { method?: string; body?: unknown; params?: Record<string, string | boolean>; noAuth?: boolean };

async function request<T>(path: string, opts: Opts = {}, retried = false): Promise<T> {
  const url = new URL(BASE + path, typeof window !== "undefined" ? window.location.origin : "http://localhost");
  Object.entries(opts.params ?? {}).forEach(([k, v]) => url.searchParams.set(k, String(v)));
  const headers: Record<string, string> = {};
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (accessToken && !opts.noAuth) headers.Authorization = `Bearer ${accessToken}`;

  const res = await fetch(url, {
    method: opts.method ?? "GET",
    headers,
    credentials: "include",
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });

  if (res.status === 401 && !opts.noAuth && !retried && !path.startsWith("/auth/refresh")) {
    if (await refreshSession()) return request<T>(path, opts, true);
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, data?.detail ?? "");
  return data as T;
}

export const api = {
  auth: {
    async login(email: string, password: string, totp_code?: string) {
      const r = await request<{ access_token: string }>("/auth/login", {
        method: "POST", noAuth: true, body: { email, password, ...(totp_code ? { totp_code } : {}) },
      });
      accessToken = r.access_token;
    },
    register: (email: string, password: string) =>
      request<User>("/auth/register", { method: "POST", noAuth: true, body: { email, password } }),
    async logout() {
      try { await request<void>("/auth/logout", { method: "POST", noAuth: true }); } finally { accessToken = null; }
    },
    me: () => request<User>("/auth/me"),
    verifyEmail: (token: string) => request<{ ok: boolean }>("/auth/verify-email", { method: "POST", noAuth: true, body: { token } }),
    resendVerification: () => request<{ ok: boolean; already_verified?: boolean }>("/auth/resend-verification", { method: "POST" }),
    forgotPassword: (email: string) => request<{ ok: boolean }>("/auth/forgot-password", { method: "POST", noAuth: true, body: { email } }),
    resetPassword: (token: string, password: string) =>
      request<{ ok: boolean }>("/auth/reset-password", { method: "POST", noAuth: true, body: { token, password } }),
    totpSetup: () => request<{ secret: string; otpauth_uri: string }>("/auth/2fa/setup", { method: "POST" }),
    totpEnable: (code: string) => request<void>("/auth/2fa/enable", { method: "POST", body: { code } }),
  },
  accounts: {
    list: () => request<Account[]>("/accounts"),
    get: (id: string) => request<Account>(`/accounts/${id}`),
    create: (b: AccountCreate) => request<Account>("/accounts", { method: "POST", body: b }),
    replaceCredentials: (id: string, b: { password: string; login?: string; server?: string }) =>
      request<Account>(`/accounts/${id}/credentials`, { method: "PUT", body: b }),
    setRisk: (id: string, r: RiskSettings) => request<Account>(`/accounts/${id}/risk`, { method: "PUT", body: r }),
    remove: (id: string) => request<void>(`/accounts/${id}`, { method: "DELETE" }),
  },
  bot: {
    status: (id: string) => request<BotStatus>(`/bot/${id}/status`),
    start: (id: string) => request<BotStatus>(`/bot/${id}/start`, { method: "POST" }),
    stop: (id: string, closeAll = false) =>
      request<BotStatus>(`/bot/${id}/stop`, { method: "POST", params: { close_all: closeAll } }),
    closeAll: (id: string) => request<{ queued: boolean }>(`/bot/${id}/close-all`, { method: "POST" }),
  },
  strategies: {
    catalog: () => request<StrategyCatalog>("/strategies"),
    get: (id: string) => request<AccountStrategy | null>(`/accounts/${id}/strategy`),
    set: (id: string, b: Omit<AccountStrategy, "strategy"> & { strategy?: string | null; confirm_live: boolean }) =>
      request<AccountStrategy>(`/accounts/${id}/strategy`, { method: "PUT", body: b }),
    clear: (id: string) => request<void>(`/accounts/${id}/strategy`, { method: "DELETE" }),
  },
  notifications: {
    get: () => request<NotificationsOverview>("/notifications"),
    savePrefs: (p: AlertPrefs) => request<AlertPrefs>("/notifications/prefs", { method: "PUT", body: p }),
    telegramLink: () => request<{ url: string; expires_in: number }>("/notifications/telegram/link", { method: "POST" }),
    telegramUnlink: () => request<void>("/notifications/telegram", { method: "DELETE" }),
    test: (channel: "email" | "telegram") => request<{ queued: boolean }>("/notifications/test", { method: "POST", body: { channel } }),
  },
  history: {
    equity: (id: string, range: RangeKey) => request<EquityResponse>(`/accounts/${id}/equity`, { params: { range } }),
    stats: (id: string, range: RangeKey) => request<TradeStats>(`/accounts/${id}/stats`, { params: { range } }),
    trades: (id: string, status: "open" | "closed", limit = 30, offset = 0) =>
      request<TradesPage>(`/accounts/${id}/trades`, { params: { status, limit: String(limit), offset: String(offset) } }),
  },
  billing: {
    plans: () => request<Plan[]>("/billing/plans"),
    status: () => request<BillingStatus>("/billing/status"),
    checkout: (plan: Plan["key"]) =>
      request<{ authorization_url: string; reference: string }>("/billing/checkout", { method: "POST", body: { plan } }),
    verify: (reference: string) =>
      request<BillingStatus & { paid: boolean; gateway_status: string | null }>("/billing/verify", { method: "POST", body: { reference } }),
    cancel: () => request<BillingStatus>("/billing/cancel", { method: "POST" }),
  },
};
