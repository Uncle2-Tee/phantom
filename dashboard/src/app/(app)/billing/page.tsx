"use client";
import { useState } from "react";
import { api, errorText } from "@/lib/api";
import { date } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";
import { Dialog } from "@/components/Dialog";
import { Banner } from "@/components/ui";
import type { BillingStatus, Plan } from "@/lib/types";

function summary(b: BillingStatus): { word: string; tone: "gain" | "hold" | "loss" | "idle"; text: string } {
  const until = date(b.access_until);
  switch (b.status) {
    case "active": return { word: "Active", tone: "gain", text: `Renews around ${date(b.current_period_end)}.` };
    case "non_renewing": return { word: "Ends soon", tone: "hold", text: `Your plan won't renew. You keep full access until ${until}.` };
    case "past_due": return { word: "Payment failed", tone: "loss", text: `Your last renewal didn't go through and we're retrying. Your bots keep running until ${until}.` };
    case "cancelled": return { word: "Cancelled", tone: "idle", text: "Your plan has ended. Subscribe to start the bot again." };
    case "disputed": return { word: "On hold", tone: "loss", text: "A payment on this account is under dispute, so access is paused. Contact support to resolve it." };
    default: return { word: "No plan", tone: "idle", text: "Pick a plan to run the bot. Connecting accounts and testing on demo is free." };
  }
}

export default function BillingPage() {
  const status = usePoll(api.billing.status, 60000);
  const plans = usePoll(api.billing.plans, 600000);
  const b = status.data;
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cancelDlg, setCancelDlg] = useState(false);

  async function subscribe(plan: Plan["key"]) {
    setBusy(plan); setError(null);
    try {
      const { authorization_url } = await api.billing.checkout(plan);
      const host = new URL(authorization_url).hostname;
      if (!host.endsWith("paystack.com")) throw new Error("unexpected checkout address");
      window.location.assign(authorization_url); // hosted Paystack checkout: card details never touch our servers
    } catch (e) {
      setError(e instanceof Error && !("status" in e) ? "Couldn't open checkout. Try again." : errorText(e));
      setBusy(null);
    }
  }
  async function cancel() {
    setCancelDlg(false); setBusy("cancel"); setError(null);
    try { await api.billing.cancel(); await status.refresh(); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(null); }
  }

  if (status.loading || !b) return <div className="skeleton" style={{ height: 220 }} aria-busy="true" />;
  const s = summary(b);
  const canBuy = b.status !== "active";

  return (
    <div className="stack">
      <h1>Billing</h1>
      {error && <Banner tone="err">{error}</Banner>}
      {!b.enforced && <Banner tone="info">Plans aren't being enforced on this server yet, so the bot runs without one.</Banner>}

      <div className="panel">
        <section className="stack tight">
          <div className="state">
            <span className={`dot ${s.tone === "idle" ? "" : s.tone}`} aria-hidden />
            <span className="state-word">{s.word}</span>
            {b.plan && <span className="pill">{b.plan === "monthly" ? "Monthly" : "Yearly"}</span>}
          </div>
          <p className="muted" style={{ maxWidth: "56ch" }}>{s.text}</p>
        </section>

        {canBuy && (
          <section className="stack">
            <h2>{b.status === "none" ? "Choose a plan" : "Subscribe again"}</h2>
            <div className="grid2">
              {(plans.data ?? []).map((p) => (
                <div key={p.key} className="panel" style={{ background: "var(--ground)" }}>
                  <section className="stack tight">
                    <strong>{p.key === "monthly" ? "Monthly" : "Yearly"}</strong>
                    <p className="equity" style={{ fontSize: "2rem" }}>{p.price ?? "–"}</p>
                    <p className="small muted">per {p.interval}. Cancel any time.</p>
                    <button className="btn primary" disabled={!p.available || busy !== null} onClick={() => subscribe(p.key)}>
                      {busy === p.key ? "Opening checkout" : `Pay ${p.key === "monthly" ? "monthly" : "yearly"}`}
                    </button>
                  </section>
                </div>
              ))}
            </div>
            <p className="small muted">You'll pay on Paystack's secure page. Your card details never reach us.</p>
          </section>
        )}

        {b.can_cancel && (
          <section className="stack tight">
            <h2>Cancel renewal</h2>
            <p className="muted small">Stops future charges. You keep access until the end of the period you've paid for.</p>
            <div><button className="btn danger" disabled={busy !== null} onClick={() => setCancelDlg(true)}>Cancel renewal</button></div>
          </section>
        )}
      </div>

      <Dialog open={cancelDlg} onClose={() => setCancelDlg(false)} title="Cancel your plan?">
        <p className="muted">Your plan stays active until {date(b.access_until)}. Your bots keep running until then. After that they stop, and any open positions stay open in MT5 for you to manage.</p>
        <div className="actions">
          <button className="btn" onClick={() => setCancelDlg(false)}>Keep my plan</button>
          <button className="btn solid-danger" onClick={cancel}>Cancel renewal</button>
        </div>
      </Dialog>
    </div>
  );
}
