"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "@/components/ui";

function Verify() {
  const params = useSearchParams();
  const { status, reloadUser } = useAuth();
  const started = useRef(false); // Strict Mode runs effects twice in dev; the token is single-use
  const [phase, setPhase] = useState<"working" | "ok" | "bad">("working");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token = params.get("token");
    window.history.replaceState(null, "", window.location.pathname); // don't leave the token in history
    if (!token) { setPhase("bad"); setError("This link is incomplete."); return; }
    api.auth.verifyEmail(token)
      .then(async () => { setPhase("ok"); if (status === "authed") await reloadUser().catch(() => {}); })
      .catch((e) => { setPhase("bad"); setError(errorText(e)); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <main className="auth">
      <div className="auth-card">
        <div className="auth-brand">Caleb's PhantomBot</div>
        <h1>Email confirmation</h1>
        {phase === "working" && <Banner tone="info">Confirming your email.</Banner>}
        {phase === "ok" && (<>
          <Banner tone="info">Your email is confirmed. You can connect a trading account and receive alerts.</Banner>
          <Link className="btn primary" style={{ display: "grid", placeItems: "center" }} href={status === "authed" ? "/accounts" : "/login"}>
            {status === "authed" ? "Continue" : "Sign in"}
          </Link>
        </>)}
        {phase === "bad" && (<>
          <Banner tone="err">{error} Links work once and expire after 24 hours.</Banner>
          <Link className="btn" style={{ display: "grid", placeItems: "center" }} href="/security">Send a new link</Link>
        </>)}
      </div>
    </main>
  );
}

export default function VerifyEmailPage() {
  return <Suspense fallback={null}><Verify /></Suspense>;
}
