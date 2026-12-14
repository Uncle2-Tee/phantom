"use client";
import { useEffect, useRef, useState } from "react";
import { api, errorText } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { Banner } from "./ui";
import type { AlertGroup, AlertPrefs } from "@/lib/types";

const ROWS: { key: AlertGroup; title: string; hint: string }[] = [
  { key: "risk_pause", title: "Risk limit pauses", hint: "The bot hit a loss limit and closed positions." },
  { key: "bot_error", title: "Bot errors", hint: "The bot crashed, lost its connection, or gave up restarting." },
  { key: "billing", title: "Payment problems", hint: "A renewal failed, or your plan ended and the bot stopped." },
];

export function AlertsPanel() {
  const [waiting, setWaiting] = useState(false);
  const ov = usePoll(api.notifications.get, (d) => (waiting && !d?.telegram.linked ? 3000 : 60000), [waiting]);
  const o = ov.data;
  const [msg, setMsg] = useState<{ tone: "info" | "err"; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<AlertPrefs | null>(null);
  const timeout = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => { if (o) setPrefs(o.prefs); }, [o?.prefs]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (o?.telegram.linked && waiting) { setWaiting(false); setMsg({ tone: "info", text: "Telegram is connected." }); } }, [o?.telegram.linked, waiting]);
  useEffect(() => () => { if (timeout.current) clearTimeout(timeout.current); }, []);

  async function run(key: string, fn: () => Promise<unknown>, ok?: string) {
    setBusy(key); setMsg(null);
    try { await fn(); if (ok) setMsg({ tone: "info", text: ok }); await ov.refresh(); }
    catch (e) { setMsg({ tone: "err", text: errorText(e) }); }
    finally { setBusy(null); }
  }

  async function connect() {
    setBusy("link"); setMsg(null);
    try {
      const { url, expires_in } = await api.notifications.telegramLink();
      if (new URL(url).hostname !== "t.me") throw new Error("unexpected link");
      window.open(url, "_blank", "noopener,noreferrer");
      setWaiting(true);
      timeout.current = setTimeout(() => setWaiting(false), expires_in * 1000);
    } catch (e) { setMsg({ tone: "err", text: e instanceof Error && !("status" in e) ? "Couldn't open Telegram." : errorText(e) }); }
    finally { setBusy(null); }
  }

  function toggle(g: AlertGroup, ch: "email" | "telegram", v: boolean) {
    if (!prefs) return;
    const next = { ...prefs, [g]: { ...prefs[g], [ch]: v } };
    setPrefs(next); // optimistic
    api.notifications.savePrefs(next).catch((e) => { setPrefs(prefs); setMsg({ tone: "err", text: errorText(e) }); });
  }

  if (ov.loading || !o || !prefs) return <div className="skeleton" style={{ height: 200 }} aria-busy="true" />;
  const tgOn = o.telegram.linked && o.telegram.enabled;

  return (
    <div className="panel">
      <section className="stack">
        <h2>Alerts</h2>
        <p className="muted small">We message you when something needs attention, so you don't have to keep the dashboard open.</p>
        {msg && <Banner tone={msg.tone}>{msg.text}</Banner>}
      </section>

      <section className="stack tight">
        <div className="row between">
          <strong>Email</strong>
          <span className="pill"><span className={`dot ${o.email.verified ? "gain" : "hold"}`} />{o.email.verified ? "Confirmed" : "Not confirmed"}</span>
        </div>
        <p className="small muted">{o.email.address}</p>
        <div className="row">
          {!o.email.verified && <button className="btn" disabled={busy !== null} onClick={() => run("resend", api.auth.resendVerification, "Confirmation link sent.")}>Resend confirmation</button>}
          {o.email.verified && <button className="btn" disabled={busy !== null} onClick={() => run("t-email", () => api.notifications.test("email"), "Test email queued. It should arrive within a minute.")}>Send a test email</button>}
        </div>
      </section>

      <section className="stack tight">
        <div className="row between">
          <strong>Telegram</strong>
          {o.telegram.available && (
            <span className="pill"><span className={`dot ${tgOn ? "gain" : o.telegram.linked ? "loss" : ""}`} />
              {tgOn ? (o.telegram.username ? `Connected as @${o.telegram.username}` : "Connected") : o.telegram.linked ? "Off" : "Not connected"}</span>
          )}
        </div>
        {!o.telegram.available ? (
          <p className="small muted">Telegram alerts aren't set up on this server yet.</p>
        ) : tgOn ? (
          <div className="row">
            <button className="btn" disabled={busy !== null} onClick={() => run("t-tg", () => api.notifications.test("telegram"), "Test message queued. It should arrive in a few seconds.")}>Send a test message</button>
            <button className="btn danger" disabled={busy !== null} onClick={() => run("unlink", api.notifications.telegramUnlink, "Telegram disconnected.")}>Disconnect</button>
          </div>
        ) : (
          <>
            {o.telegram.linked && <Banner tone="warn">Alerts to Telegram are off because the bot was blocked or the chat was deleted. Unblock the bot in Telegram, then reconnect.</Banner>}
            <p className="small muted">{waiting ? "Waiting for you to press Start in Telegram. This page updates by itself." : "Opens Telegram with our bot. Press Start there to finish. It takes ten seconds."}</p>
            <div><button className="btn primary" disabled={busy !== null || waiting} onClick={connect}>{waiting ? "Waiting for Telegram" : o.telegram.linked ? "Reconnect Telegram" : "Connect Telegram"}</button></div>
          </>
        )}
      </section>

      <section className="stack tight">
        <strong>What to send</strong>
        <table className="prefs">
          <thead><tr><th scope="col"><span className="sr">Alert</span></th><th scope="col">Email</th><th scope="col">Telegram</th></tr></thead>
          <tbody>
            {ROWS.map((r) => (
              <tr key={r.key}>
                <th scope="row"><div>{r.title}</div><div className="small muted" style={{ fontWeight: 400 }}>{r.hint}</div></th>
                <td><input type="checkbox" aria-label={`${r.title} by email`} checked={prefs[r.key].email} disabled={!o.email.verified} onChange={(e) => toggle(r.key, "email", e.target.checked)} /></td>
                <td><input type="checkbox" aria-label={`${r.title} on Telegram`} checked={prefs[r.key].telegram} disabled={!tgOn} onChange={(e) => toggle(r.key, "telegram", e.target.checked)} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="small muted">Security emails (confirm email, password reset, password changed) are always sent.</p>
      </section>
    </div>
  );
}
