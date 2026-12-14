"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { api, errorText } from "@/lib/api";
import { Banner } from "@/components/ui";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await api.auth.forgotPassword(email.trim()); setDone(true); }
    catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  return (
    <main className="auth">
      <form className="auth-card" onSubmit={submit}>
        <div className="auth-brand">Caleb's PhantomBot</div>
        <h1>Reset your password</h1>
        {error && <Banner tone="err">{error}</Banner>}
        {done ? (
          <Banner tone="info">If an account exists for {email.trim()}, we've sent a link to reset the password. It works once and expires in 30 minutes. Check your spam folder too.</Banner>
        ) : (<>
          <p className="muted">Enter the email you signed up with and we'll send you a link.</p>
          <div className="field">
            <label htmlFor="email">Email</label>
            <input id="email" className="input" type="email" autoComplete="username" required autoFocus value={email}
              onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" />
          </div>
          <button className="btn primary" disabled={busy}>{busy ? "Sending" : "Send reset link"}</button>
        </>)}
        <p className="small"><Link href="/login">Back to sign in</Link></p>
      </form>
    </main>
  );
}
