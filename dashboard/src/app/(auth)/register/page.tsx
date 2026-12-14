"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "@/components/ui";
import { PasswordInput } from "@/components/PasswordInput";

export default function RegisterPage() {
  const { register, status } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (status === "authed") router.replace("/security"); }, [status, router]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      await register(email.trim(), password);
      router.replace("/security"); // 2FA is required before connecting an account
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  }

  return (
    <main className="auth">
      <form className="auth-card" onSubmit={submit}>
        <div className="auth-brand">Caleb's PhantomBot</div>
        <h1>Create your account</h1>
        {error && <Banner tone="err">{error}</Banner>}
        <div className="field">
          <label htmlFor="email">Email</label>
          <input id="email" className="input" type="email" autoComplete="username" required
            value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" />
        </div>
        <div className="field">
          <label htmlFor="pw">Password</label>
          <PasswordInput id="pw" className="input" autoComplete="new-password" required minLength={12} maxLength={128}
            value={password} onChange={(e) => setPassword(e.target.value)} aria-describedby="pw-hint" placeholder="Create a unique passphrase" />
          <span id="pw-hint" className="hint">At least 12 characters. A few random words works well.</span>
        </div>
        <button className="btn primary" disabled={busy}>{busy ? "Creating account" : "Create account"}</button>
        <p className="small muted">Already registered? <Link href="/login">Sign in</Link></p>
      </form>
    </main>
  );
}
