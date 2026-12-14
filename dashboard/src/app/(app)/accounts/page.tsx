"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { usePoll } from "@/lib/usePoll";
import { Banner, ConnPill, ModeBadge, accountName } from "@/components/ui";
import { PasswordInput } from "@/components/PasswordInput";
import type { AccountCreate } from "@/lib/types";

const METAAPI = process.env.NEXT_PUBLIC_ENABLE_METAAPI === "true";

export default function AccountsPage() {
  const { user } = useAuth();
  const accounts = usePoll(api.accounts.list, (d) => (d?.some((a) => a.status === "pending") ? 3000 : 20000));
  const list = accounts.data ?? [];
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<AccountCreate>({ provider: "local", login: "", server: "", password: "", label: "" });
  const set = (k: keyof AccountCreate, v: string) => setForm((f) => ({ ...f, [k]: v }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await api.accounts.create({ ...form, label: form.label?.trim() || undefined });
      setForm({ provider: "local", login: "", server: "", password: "", label: "" }); // clear the password from memory
      setAdding(false);
      await accounts.refresh();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  const need2fa = user && !user.totp_enabled;
  const needVerify = user && !user.email_verified;

  return (
    <div className="stack">
      <div className="row between">
        <h1>Accounts</h1>
        {!adding && <button className="btn primary" disabled={!!need2fa || !!needVerify} onClick={() => setAdding(true)}>Add account</button>}
      </div>

      {need2fa && <Banner tone="warn">Turn on two-factor authentication before connecting an account. <Link href="/security">Open security</Link></Banner>}
      {error && <Banner tone="err">{error}</Banner>}

      {adding && (
        <form className="panel" onSubmit={submit} autoComplete="off">
          <section className="stack">
            <h2>Connect an MT5 account</h2>
            <p className="muted small">Use the login from your broker's MT5 account. Start with a demo account to see how the bot behaves.</p>
            {METAAPI && (
              <div className="field">
                <label htmlFor="prov">Connection</label>
                <select id="prov" className="input" value={form.provider} onChange={(e) => set("provider", e.target.value)}>
                  <option value="local">Our trading servers</option>
                  <option value="metaapi">MetaApi (connects, can't trade yet)</option>
                </select>
              </div>
            )}
            <div className="grid2">
              <div className="field">
                <label htmlFor="login">MT5 login number</label>
                <input id="login" className="input num" inputMode="numeric" pattern="\d{4,12}" required value={form.login}
                  onChange={(e) => set("login", e.target.value.replace(/\D/g, ""))} placeholder="12345678" />
              </div>
              <div className="field">
                <label htmlFor="server">Broker server</label>
                <input id="server" className="input" required value={form.server} onChange={(e) => set("server", e.target.value)}
                  pattern="[A-Za-z0-9 ._\-]{2,64}" aria-describedby="srv-hint" placeholder="Exness-MT5Real19" />
                <span id="srv-hint" className="hint">Shown in MT5 under Login, for example Exness-MT5Real19.</span>
              </div>
            </div>
            <div className="field">
              <label htmlFor="pw">MT5 password</label>
              <PasswordInput id="pw" className="input" required autoComplete="new-password" value={form.password}
                onChange={(e) => set("password", e.target.value)} aria-describedby="pw-hint" placeholder="Enter your MT5 password" />
              <span id="pw-hint" className="hint">Stored encrypted and never shown again. You can replace it any time. Trading needs the main password, not the investor one.</span>
            </div>
            <div className="field">
              <label htmlFor="label">Nickname (optional)</label>
              <input id="label" className="input" maxLength={64} value={form.label} onChange={(e) => set("label", e.target.value)} placeholder="e.g. Demo account" />
            </div>
            <div className="row">
              <button className="btn primary" disabled={busy}>{busy ? "Checking login" : "Connect account"}</button>
              <button type="button" className="btn" onClick={() => { setAdding(false); setError(null); set("password", ""); }}>Cancel</button>
            </div>
          </section>
        </form>
      )}

      {accounts.loading ? <div className="skeleton" style={{ height: 120 }} aria-busy="true" /> :
        list.length === 0 && !adding ? (
          <div className="panel"><section><p className="muted">No accounts yet. Add one to get started.</p></section></div>
        ) : (
          <div className="panel" style={{ overflow: "hidden" }}>
            {list.map((a) => (
              <Link key={a.id} href={`/accounts/${a.id}`} className="acct">
                <div className="row between">
                  <strong>{accountName(a)}</strong>
                  <div className="row" style={{ gap: 8 }}><ModeBadge demo={a.is_demo} /><ConnPill status={a.status} /></div>
                </div>
                {a.status === "failed" && a.last_error && <span className="small loss">{a.last_error}</span>}
              </Link>
            ))}
          </div>
        )}
    </div>
  );
}
