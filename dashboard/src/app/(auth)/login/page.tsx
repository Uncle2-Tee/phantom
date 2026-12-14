"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "@/components/ui";
import { PasswordInput } from "@/components/PasswordInput";

export default function LoginPage() {
  const { login, status } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (status === "authed") router.replace("/"); }, [status, router]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await login(email.trim(), password, needCode ? code : undefined);
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401 && err.detail === "totp_required") setNeedCode(true);
      else if (err instanceof ApiError && err.status === 401 && err.detail === "invalid_totp") setError("That code didn't match. Wait for the next one and try again.");
      else if (err instanceof ApiError && err.status === 401) { setError("Email or password is wrong."); setNeedCode(false); }
      else setError(errorText(err));
    } finally { setBusy(false); }
  }

  return (
    <main className="auth">
      <form className="auth-card" onSubmit={submit}>
        <header className="auth-header">
          <div className="auth-brand">Caleb's PhantomBot</div>
          <h1>Sign in</h1>
        </header>
        {error && <Banner tone="err">{error}</Banner>}
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" className="input" type="email" autoComplete="username" required
            value={email} onChange={(e) => setEmail(e.target.value)} disabled={needCode} placeholder="name@example.com" />
        </div>
        <div className="field">
          <label htmlFor="pw">Password</label>
          <PasswordInput id="pw" className="input" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)} disabled={needCode} placeholder="Enter your password" />
        </div>
        {needCode && (
          <div className="field">
            <label htmlFor="code">Authenticator code</label>
            <input id="code" className="input num" inputMode="numeric" autoComplete="one-time-code" autoFocus
              pattern="\d{6}" maxLength={6} required value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="123456" />
            <span className="hint">Open your authenticator app and enter the 6-digit code.</span>
          </div>
        )}
        <button className="btn primary" disabled={busy}>{busy ? "Signing in" : needCode ? "Verify and sign in" : "Sign in"}</button>
        {!needCode && <p className="small"><Link href="/forgot-password">Forgot your password?</Link></p>}
        <p className="small muted">New here? <Link href="/register">Create an account</Link></p>
      </form>
    </main>
  );
}
