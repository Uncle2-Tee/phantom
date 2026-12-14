"use client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { api, errorText } from "@/lib/api";
import { date } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";
import { Dialog } from "@/components/Dialog";
import { StrategyPanel } from "@/components/StrategyPanel";
import { Banner, ConnPill, ModeBadge, accountName } from "@/components/ui";
import { PasswordInput } from "@/components/PasswordInput";
import type { RiskSettings } from "@/lib/types";

export default function AccountDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const acct = usePoll(() => api.accounts.get(id), (d) => (d?.status === "pending" ? 3000 : 30000), [id]);
  const a = acct.data;

  const [risk, setRisk] = useState<RiskSettings | null>(null);
  useEffect(() => { if (a && !risk) setRisk(a.risk); }, [a, risk]);

  const [pw, setPw] = useState("");
  const [msg, setMsg] = useState<{ tone: "info" | "err"; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [delOpen, setDelOpen] = useState(false);
  const [confirmText, setConfirmText] = useState("");

  async function run(key: string, fn: () => Promise<unknown>, ok: string) {
    setBusy(key); setMsg(null);
    try { await fn(); setMsg({ tone: "info", text: ok }); await acct.refresh(); }
    catch (e) { setMsg({ tone: "err", text: errorText(e) }); }
    finally { setBusy(null); }
  }

  const replace = (e: FormEvent) => {
    e.preventDefault();
    void run("creds", async () => { await api.accounts.replaceCredentials(id, { password: pw }); setPw(""); },
      "Password replaced. We're checking the login again, and the bot has been stopped.");
  };
  const saveRisk = (e: FormEvent) => {
    e.preventDefault();
    if (risk) void run("risk", () => api.accounts.setRisk(id, risk), "Limits saved. They apply the next time the bot starts.");
  };
  const remove = async () => {
    setBusy("del");
    try { await api.accounts.remove(id); router.replace("/accounts"); }
    catch (e) { setMsg({ tone: "err", text: errorText(e) }); setDelOpen(false); setBusy(null); }
  };

  if (acct.loading) return <div className="skeleton" style={{ height: 240 }} aria-busy="true" />;
  if (!a || !risk) return (
    <div className="stack"><h1>Account not found</h1><p><Link href="/accounts">Back to accounts</Link></p></div>
  );
  const num = (k: keyof RiskSettings) => (e: React.ChangeEvent<HTMLInputElement>) => setRisk({ ...risk, [k]: Number(e.target.value) });

  return (
    <div className="stack">
      <p className="small"><Link href="/accounts">Accounts</Link></p>
      <div className="row between"><h1>{accountName(a)}</h1><div className="row" style={{ gap: 8 }}><ModeBadge demo={a.is_demo} /><ConnPill status={a.status} /></div></div>
      {msg && <Banner tone={msg.tone}>{msg.text}</Banner>}
      {a.status === "failed" && <Banner tone="err">{a.last_error ?? "The broker rejected this login."} Replace the password below to try again.</Banner>}

      <div className="panel">
        <section>
          <dl className="kv" style={{ margin: 0 }}>
            <dt>Login</dt><dd className="num">{a.login}</dd>
            <dt>Broker server</dt><dd>{a.server}</dd>
            <dt>Connected since</dt><dd>{date(a.connected_at)}</dd>
            <dt>Password</dt><dd className="muted">Stored encrypted. It can't be shown again.</dd>
          </dl>
        </section>

        <section>
          <form className="stack" onSubmit={replace} autoComplete="off">
            <h2>Replace password</h2>
            <div className="field">
              <label htmlFor="newpw">New MT5 password</label>
              <PasswordInput id="newpw" className="input" required autoComplete="new-password" value={pw}
                onChange={(e) => setPw(e.target.value)} placeholder="Enter the new MT5 password" />
              <span className="hint">Changing it stops the bot and re-checks the login.</span>
            </div>
            <div><button className="btn" disabled={!pw || busy === "creds"}>{busy === "creds" ? "Replacing" : "Replace password"}</button></div>
          </form>
        </section>

        <section id="limits">
          <form className="stack" onSubmit={saveRisk}>
            <h2>Risk limits</h2>
            <p className="muted small">The bot enforces these on every trade, whatever the strategy does. Hitting a loss limit closes all positions and pauses trading.</p>
            <div className="grid2">
              <div className="field"><label htmlFor="r1">Daily loss limit (%)</label>
                <input id="r1" className="input num" type="number" step="0.1" min="0.1" max="50" required value={risk.max_daily_loss_pct} onChange={num("max_daily_loss_pct")} /></div>
              <div className="field"><label htmlFor="r2">Drawdown limit (%)</label>
                <input id="r2" className="input num" type="number" step="0.5" min="0.5" max="90" required value={risk.max_drawdown_pct} onChange={num("max_drawdown_pct")} /></div>
              <div className="field"><label htmlFor="r3">Largest trade (lots)</label>
                <input id="r3" className="input num" type="number" step="0.01" min="0.01" max="100" required value={risk.max_lot} onChange={num("max_lot")} /></div>
              <div className="field"><label htmlFor="r4">Most open trades</label>
                <input id="r4" className="input num" type="number" step="1" min="1" max="100" required value={risk.max_open_trades} onChange={num("max_open_trades")} /></div>
            </div>
            <label className="check">
              <input type="checkbox" checked={risk.require_sl} onChange={(e) => setRisk({ ...risk, require_sl: e.target.checked })} />
              <span>Require a stop loss on every trade<br /><span className="muted small">Recommended. Trades without one are blocked.</span></span>
            </label>
            <div><button className="btn primary" disabled={busy === "risk"}>{busy === "risk" ? "Saving" : "Save limits"}</button></div>
          </form>
        </section>

        <section className="stack">
          <h2>Remove account</h2>
          <p className="muted small">Stops the bot and deletes the stored password and the terminal data on our servers. Your broker account isn't touched.</p>
          <div><button className="btn danger" onClick={() => { setConfirmText(""); setDelOpen(true); }}>Remove account</button></div>
        </section>
      </div>

      {a.status === "active" && a.provider === "local" && <StrategyPanel account={a} />}

      <Dialog open={delOpen} onClose={() => setDelOpen(false)} title="Remove this account?">
        <p className="muted">Type the login number <strong className="num">{a.login}</strong> to confirm.</p>
        <div className="field">
          <label htmlFor="conf" className="sr">Login number</label>
          <input id="conf" className="input num" inputMode="numeric" value={confirmText} onChange={(e) => setConfirmText(e.target.value)} />
        </div>
        <div className="actions">
          <button className="btn" onClick={() => setDelOpen(false)}>Cancel</button>
          <button className="btn solid-danger" disabled={confirmText !== a.login || busy === "del"} onClick={remove}>Remove account</button>
        </div>
      </Dialog>
    </div>
  );
}
