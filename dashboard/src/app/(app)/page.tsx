"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ageSeconds, ago, num, signed } from "@/lib/format";
import { describe } from "@/lib/status";
import { usePoll } from "@/lib/usePoll";
import { useAccounts } from "@/lib/useAccounts";
import { Dialog } from "@/components/Dialog";
import { HoldButton } from "@/components/HoldButton";
import { Performance } from "@/components/Performance";
import { Banner, ModeBadge, accountName } from "@/components/ui";

const STALE_AFTER = 30; // seconds without a heartbeat before we warn

export default function ControlPage() {
  const { user } = useAuth();
  const { accounts, list, acct, select } = useAccounts();

  const bot = usePoll(
    acct && acct.status === "active" ? () => api.bot.status(acct.id) : null,
    (d) => (d && (d.status === "starting" || d.status === "stopping") ? 2000 : 5000),
    [acct?.id, acct?.status],
  );
  const b = bot.data;
  const info = describe(b?.status);

  const strat = usePoll(acct && acct.status === "active" ? () => api.strategies.get(acct.id) : null, 60000, [acct?.id, acct?.status]);
  const cat = usePoll(api.strategies.catalog, 3_600_000);
  const stratTitle = cat.data?.strategies.find((x) => x.name === strat.data?.strategy)?.title;

  // re-render every second so "updated 5s ago" stays honest
  const [, setTick] = useState(0);
  useEffect(() => { const t = setInterval(() => setTick((n) => n + 1), 1000); return () => clearInterval(t); }, []);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [needPlan, setNeedPlan] = useState(false);
  const [liveDlg, setLiveDlg] = useState(false);
  const [liveOk, setLiveOk] = useState(false);
  const [stopDlg, setStopDlg] = useState(false);

  async function act(fn: () => Promise<unknown>, done?: string) {
    setBusy(true); setError(null); setNotice(null); setNeedPlan(false);
    try { await fn(); if (done) setNotice(done); await bot.refresh(); }
    catch (e) {
      if (e instanceof ApiError && e.status === 402) setNeedPlan(true);
      else setError(errorText(e));
    }
    finally { setBusy(false); }
  }

  const start = () => { setLiveDlg(false); setLiveOk(false); void act(() => api.bot.start(acct!.id)); };
  const onStart = () => (acct!.is_demo === false ? setLiveDlg(true) : start());
  const onStop = () => ((b?.open_positions ?? 0) > 0 ? setStopDlg(true) : void act(() => api.bot.stop(acct!.id)));
  const stop = (closeAll: boolean) => { setStopDlg(false); void act(() => api.bot.stop(acct!.id, closeAll)); };

  if (accounts.loading) return <div className="skeleton" style={{ height: 260 }} aria-busy="true" />;

  if (!acct) {
    return (
      <div className="stack">
        <h1>Control</h1>
        <div className="panel"><section className="stack">
          <h2>Connect your first MT5 account</h2>
          <p className="muted">Add the login you use for your broker. We check it, then you can start the bot. Try a demo account first.</p>
          {!user?.totp_enabled && <Banner tone="warn">Turn on two-factor authentication first. <Link href="/security">Open security</Link></Banner>}
          <div><Link className="btn primary" style={{ display: "inline-grid", placeItems: "center" }} href="/accounts">Add an account</Link></div>
        </section></div>
      </div>
    );
  }

  const hb = ageSeconds(b?.last_heartbeat ?? null);
  const stale = b?.status === "running" && hb !== null && hb > STALE_AFTER;
  const floating = b?.equity != null && b?.balance != null ? b.equity - b.balance : null;
  const live = b?.status === "running" || b?.status === "paused_risk";
  const positions = b?.open_positions ?? 0;
  const canStart = acct.status === "active" && (b?.status === "stopped" || b?.status === "error" || !b);
  const canStop = b?.status === "running" || b?.status === "paused_risk" || b?.status === "starting";

  let sub = "Not trading.";
  if (b?.status === "running") sub = stale ? `No update for ${hb}s. The worker may be reconnecting.` : `Updated ${ago(hb)}.`;
  if (b?.status === "starting") sub = "Connecting to your broker. This can take up to a minute.";
  if (b?.status === "stopping") sub = "Shutting down the terminal.";
  if (b?.status === "paused_risk") sub = `${b.last_error ?? "A risk limit was hit."} Open positions were closed and new trades are blocked.`;
  if (b?.status === "error") sub = `${b.last_error ?? "The bot hit an error."} We retry automatically up to 3 times.`;

  return (
    <div className="stack">
      <div className="row between">
        <h1>Control</h1>
        <div className="row">
          {list.length > 1 && (
            <>
              <label htmlFor="acct" className="sr">Account</label>
              <select id="acct" className="input" style={{ width: "auto", maxWidth: 260 }} value={acct.id}
                onChange={(e) => select(e.target.value)}>
                {list.map((a) => <option key={a.id} value={a.id}>{accountName(a)}</option>)}
              </select>
            </>
          )}
          <ModeBadge demo={acct.is_demo} />
        </div>
      </div>

      {error && <Banner tone="err">{error}</Banner>}
      {needPlan && <Banner tone="warn">Starting the bot needs an active plan. <Link href="/billing">See plans</Link></Banner>}
      {notice && <Banner tone="info">{notice}</Banner>}
      {acct.status === "pending" && <Banner tone="info">Checking your login with the broker. This takes under a minute.</Banner>}
      {acct.status === "failed" && (
        <Banner tone="err">
          {acct.last_error ?? "The broker rejected this login."} <Link href={`/accounts/${acct.id}`}>Replace the credentials</Link>
        </Banner>
      )}

      {acct.status === "active" && (
        <div className="panel">
          <section className="row between" style={{ alignItems: "flex-start" }}>
            <div className="stack tight">
              <div className="state">
                <span className={`dot ${info.tone === "idle" ? "" : info.tone}${info.busy || (b?.status === "running" && !stale) ? " pulse" : ""}`} aria-hidden />
                <span className="state-word" aria-live="polite">{stale ? "Running, no data" : info.label}</span>
              </div>
              <p className={`small ${stale ? "hold" : "muted"}`} style={{ maxWidth: "52ch" }}>{sub}</p>
              <p className="small muted">
                {strat.loading ? "" : strat.data
                  ? `${strat.data.mode === "auto" ? "Engine-recommended strategy (picked from recent price history when the bot starts)" : `Strategy: ${stratTitle ?? strat.data.strategy}`} on ${strat.data.symbol} ${strat.data.timeframe}, risking ${strat.data.risk_pct}% per trade.`
                  : <>No strategy assigned: the bot only monitors this account and will not trade. <Link href={`/accounts/${acct.id}`}>Choose one</Link></>}
              </p>
            </div>
            <div className="row">
              {canStart && <button className="btn primary" disabled={busy || bot.loading} onClick={onStart}>Start bot</button>}
              {canStop && <button className="btn" disabled={busy} onClick={onStop}>Stop bot</button>}
            </div>
          </section>

          <section className="stack">
            <div>
              <p className="muted small">Equity</p>
              <p className="equity" aria-label={`Equity ${num(b?.equity)}`}>{num(b?.equity)}</p>
            </div>
            <dl className="figs" style={{ margin: 0 }}>
              <div className="fig"><dt>Balance</dt><dd>{num(b?.balance)}</dd></div>
              <div className="fig"><dt>Floating P/L</dt>
                <dd className={floating === null ? "" : floating > 0 ? "gain" : floating < 0 ? "loss" : ""}>{floating === null ? "–" : signed(floating)}</dd></div>
              <div className="fig"><dt>Open positions</dt><dd>{b?.open_positions ?? "–"}</dd></div>
            </dl>
          </section>

          <section>
            <Performance accountId={acct.id} />
          </section>

          <section className="stack">
            <div className="row between">
              <h2>Safety</h2>
              <Link className="small" href={`/accounts/${acct.id}#limits`}>Edit limits</Link>
            </div>
            <dl className="limits" style={{ margin: 0 }}>
              <div><dt>Daily loss limit</dt><dd>{acct.risk.max_daily_loss_pct}%</dd></div>
              <div><dt>Drawdown limit</dt><dd>{acct.risk.max_drawdown_pct}%</dd></div>
              <div><dt>Largest trade</dt><dd>{acct.risk.max_lot} lot</dd></div>
              <div><dt>Open trades</dt><dd>up to {acct.risk.max_open_trades}</dd></div>
            </dl>
            <HoldButton
              label={positions > 0 ? `Hold to close ${positions} open ${positions === 1 ? "position" : "positions"}` : "Hold to close all positions"}
              holdLabel="Keep holding to close all"
              disabled={!live || busy || positions === 0}
              onConfirm={() => act(() => api.bot.closeAll(acct.id), "Close request sent. Positions close within a few seconds.")}
            />
            {!live && <p className="small muted">Available while the bot is running.</p>}
          </section>
        </div>
      )}

      <Dialog open={liveDlg} onClose={() => { setLiveDlg(false); setLiveOk(false); }} title="Start on a live account?">
        <p className="muted">This account trades real money. Losses are possible. The risk limits above apply, but they can't remove risk.</p>
        <label className="check">
          <input type="checkbox" checked={liveOk} onChange={(e) => setLiveOk(e.target.checked)} />
          I understand this trades real money.
        </label>
        <div className="actions">
          <button className="btn" onClick={() => setLiveDlg(false)}>Cancel</button>
          <button className="btn primary" disabled={!liveOk} onClick={start}>Start on live</button>
        </div>
      </Dialog>

      <Dialog open={stopDlg} onClose={() => setStopDlg(false)} title="You have open positions">
        <p className="muted">{positions} {positions === 1 ? "position is" : "positions are"} open. Stopping the bot doesn't close {positions === 1 ? "it" : "them"} by itself.</p>
        <div className="actions">
          <button className="btn" onClick={() => setStopDlg(false)}>Cancel</button>
          <button className="btn" onClick={() => stop(false)}>Stop, keep positions open</button>
          <button className="btn solid-danger" onClick={() => stop(true)}>Stop and close all</button>
        </div>
      </Dialog>
    </div>
  );
}
