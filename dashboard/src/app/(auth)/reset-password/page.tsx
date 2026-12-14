"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { api, errorText, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "@/components/ui";
import { PasswordInput } from "@/components/PasswordInput";

function Reset() {
  const params = useSearchParams();
  const { logout } = useAuth();
  const [token, setToken] = useState<string | null>(null);
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setToken(params.get("token"));
    window.history.replaceState(null, "", window.location.pathname); // keep the token out of history and screenshots
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pw !== pw2) { setError("The two passwords don't match."); return; }
    setBusy(true); setError(null);
    try {
      await api.auth.resetPassword(token!, pw);
      await logout(); // every old session was revoked server-side; clear this tab's too
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) setExpired(true);
      else setError(errorText(err));
    } finally { setBusy(false); }
  }

  return (
    <main className="auth">
      <form className="auth-card" onSubmit={submit}>
        <div className="auth-brand">Caleb's PhantomBot</div>
        <h1>Choose a new password</h1>
        {done ? (<>
          <Banner tone="info">Your password is changed and you've been signed out everywhere. If two-factor is on, you'll still need your code to sign in.</Banner>
          <Link className="btn primary" style={{ display: "grid", placeItems: "center" }} href="/login">Sign in</Link>
        </>) : expired || token === "" ? (<>
          <Banner tone="err">This link is invalid or has expired. Reset links work once and last 30 minutes.</Banner>
          <Link className="btn primary" style={{ display: "grid", placeItems: "center" }} href="/forgot-password">Get a new link</Link>
        </>) : (<>
          {error && <Banner tone="err">{error}</Banner>}
          <div className="field">
            <label htmlFor="pw">New password</label>
            <PasswordInput id="pw" className="input" autoComplete="new-password" required minLength={12} maxLength={128}
              value={pw} onChange={(e) => setPw(e.target.value)} aria-describedby="pw-hint" placeholder="Create a new password" />
            <span id="pw-hint" className="hint">At least 12 characters. A few random words works well.</span>
          </div>
          <div className="field">
            <label htmlFor="pw2">Type it again</label>
            <PasswordInput id="pw2" className="input" autoComplete="new-password" required value={pw2}
              onChange={(e) => setPw2(e.target.value)} placeholder="Re-enter your new password" />
          </div>
          <button className="btn primary" disabled={busy || !token}>{busy ? "Saving" : "Change password"}</button>
        </>)}
      </form>
    </main>
  );
}

export default function ResetPasswordPage() {
  return <Suspense fallback={null}><Reset /></Suspense>;
}
