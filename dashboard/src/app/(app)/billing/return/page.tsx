"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { date } from "@/lib/format";
import { Banner } from "@/components/ui";

type Phase = "checking" | "paid" | "failed" | "slow" | "error";

function Return() {
  const params = useSearchParams();
  const reference = params.get("reference") ?? params.get("trxref");
  const [phase, setPhase] = useState<Phase>("checking");
  const [until, setUntil] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!reference) { setPhase("error"); setError("This page needs a payment reference. Open Billing to start again."); return; }
    let alive = true;
    (async () => {
      // The URL proves nothing; ask the server, which asks Paystack. Retry briefly in case the bank is still confirming.
      for (let i = 0; i < 10 && alive; i++) {
        try {
          const r = await api.billing.verify(reference);
          if (r.paid) { setUntil(r.access_until); setPhase("paid"); return; }
          if (r.gateway_status && ["failed", "abandoned", "reversed"].includes(r.gateway_status)) { setPhase("failed"); return; }
        } catch (e) {
          if (i === 9) { setError(errorText(e)); setPhase("error"); return; }
        }
        await new Promise((res) => setTimeout(res, 3000));
      }
      if (alive) setPhase("slow");
    })();
    return () => { alive = false; };
  }, [reference]);

  return (
    <div className="stack">
      <h1>Payment</h1>
      {phase === "checking" && <Banner tone="info">Confirming your payment with Paystack. This usually takes a few seconds.</Banner>}
      {phase === "paid" && (
        <div className="panel"><section className="stack">
          <div className="state"><span className="dot gain" /><span className="state-word">Payment received</span></div>
          <p className="muted">Your plan is active until {date(until)}.</p>
          <div><Link className="btn primary" style={{ display: "inline-grid", placeItems: "center" }} href="/">Go to Control</Link></div>
        </section></div>
      )}
      {phase === "failed" && (
        <Banner tone="err">The payment didn't go through and you weren't charged. <Link href="/billing">Try again</Link></Banner>
      )}
      {phase === "slow" && (
        <Banner tone="warn">Your bank hasn't confirmed yet. If you were charged, your plan turns on automatically once it does, usually within a few minutes. <Link href="/billing">Check billing</Link></Banner>
      )}
      {phase === "error" && <Banner tone="err">{error} <Link href="/billing">Back to billing</Link></Banner>}
    </div>
  );
}

export default function BillingReturnPage() {
  return <Suspense fallback={<div className="skeleton" style={{ height: 120 }} />}><Return /></Suspense>;
}
