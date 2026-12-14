"use client";
import { useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Banner } from "./ui";

/** Shown until the email is confirmed. Re-checks quietly, so it disappears after the user clicks the link on another device. */
export function VerifyBanner() {
  const { user, reloadUser } = useAuth();
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const unverified = !!user && !user.email_verified;

  useEffect(() => {
    if (!unverified) return;
    const t = setInterval(() => { if (!document.hidden) reloadUser().catch(() => {}); }, 15000);
    return () => clearInterval(t);
  }, [unverified, reloadUser]);

  if (!unverified) return null;
  async function resend() {
    setBusy(true); setMsg(null);
    try { await api.auth.resendVerification(); setMsg("Sent. Check your inbox and spam folder."); }
    catch (e) { setMsg(errorText(e)); }
    finally { setBusy(false); }
  }
  return (
    <div style={{ marginBottom: 16 }}>
      <Banner tone="warn">
        <div className="row between">
          <span>Confirm your email to connect an account. We sent a link to <strong>{user!.email}</strong>.{msg ? ` ${msg}` : ""}</span>
          <button className="btn" disabled={busy} onClick={resend}>{busy ? "Sending" : "Resend link"}</button>
        </div>
      </Banner>
    </div>
  );
}
