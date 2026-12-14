"use client";
import { useRouter } from "next/navigation";
import { QRCodeSVG } from "qrcode.react";
import { useState, type FormEvent } from "react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "@/components/ui";
import { AlertsPanel } from "@/components/AlertsPanel";

export default function SecurityPage() {
  const { user, reloadUser, logout } = useAuth();
  const router = useRouter();
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function begin() {
    setBusy(true); setError(null);
    try { setSetup(await api.auth.totpSetup()); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  }
  async function enable(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await api.auth.totpEnable(code); setSetup(null); setCode(""); await reloadUser(); }
    catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  if (!user) return null;
  return (
    <div className="stack">
      <h1>Security</h1>
      {error && <Banner tone="err">{error}</Banner>}

      <div className="panel">
        <section className="stack">
          <div className="row between">
            <h2>Two-factor authentication</h2>
            <span className="pill"><span className={`dot ${user.totp_enabled ? "gain" : "hold"}`} />{user.totp_enabled ? "On" : "Off"}</span>
          </div>
          {user.totp_enabled ? (
            <p className="muted">You'll enter a code from your authenticator app each time you sign in.</p>
          ) : !setup ? (
            <>
              <p className="muted">Required before you can connect a broker account. You'll need an authenticator app such as Google Authenticator or Authy.</p>
              <div><button className="btn primary" onClick={begin} disabled={busy}>Set up two-factor</button></div>
            </>
          ) : (
            <form className="stack" onSubmit={enable}>
              <p className="muted">Scan this code with your authenticator app, then enter the 6-digit code it shows.</p>
              <div style={{ background: "#fff", padding: 12, width: "fit-content", borderRadius: 8 }}>
                <QRCodeSVG value={setup.otpauth_uri} size={176} />
              </div>
              <p className="small muted">Can't scan? Enter this key by hand: <code className="num" style={{ overflowWrap: "anywhere" }}>{setup.secret}</code></p>
              <div className="field" style={{ maxWidth: 220 }}>
                <label htmlFor="c">Code from the app</label>
                <input id="c" className="input num" inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" maxLength={6} required
                  value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
              </div>
              <div className="row">
                <button className="btn primary" disabled={busy || code.length !== 6}>Turn on two-factor</button>
                <button type="button" className="btn" onClick={() => setSetup(null)}>Cancel</button>
              </div>
            </form>
          )}
        </section>

        <section>
          <dl className="kv" style={{ margin: 0 }}>
            <dt>Email</dt><dd>{user.email}</dd>
            <dt>Subscription</dt><dd>{user.subscription_status === "active" ? "Active" : "None"}</dd>
          </dl>
        </section>

        <section>
          <button className="btn" onClick={async () => { await logout(); router.replace("/login"); }}>Sign out</button>
        </section>
      </div>

      <AlertsPanel />
    </div>
  );
}