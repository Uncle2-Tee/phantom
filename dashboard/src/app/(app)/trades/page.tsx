"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "@/lib/api";
import { dateTime, held, num, price, signed } from "@/lib/format";
import { useAccounts } from "@/lib/useAccounts";
import { usePoll } from "@/lib/usePoll";
import { Banner, ModeBadge, accountName } from "@/components/ui";
import type { Trade } from "@/lib/types";

const PAGE = 30;
const tone = (n: number | null) => (n == null || n === 0 ? "" : n > 0 ? "gain" : "loss");

function Row({ t }: { t: Trade }) {
  const closed = t.status === "closed";
  return (
    <li className="trade">
      <div className="who">
        <strong>{t.symbol}</strong>
        <span className="pill">{t.side === "buy" ? "Buy" : "Sell"}</span>
        <span className="small muted num">{t.volume} lot</span>
      </div>
      <div className="pl">
        <span className={tone(t.profit)}>{t.profit == null ? "–" : signed(t.profit)}</span>
        {!closed && <div className="small muted" style={{ fontWeight: 400 }}>floating</div>}
      </div>
      <div className="px">
        {closed ? `${price(t.open_price)} to ${price(t.close_price)}` : `Opened at ${price(t.open_price)}`}
        {!closed && (t.sl || t.tp) ? <span className="muted small">{t.sl ? `, stop ${price(t.sl)}` : ""}{t.tp ? `, target ${price(t.tp)}` : ""}</span> : null}
      </div>
      <div className="when small muted">
        {closed ? `Closed ${dateTime(t.close_time)}, held ${held(t.open_time, t.close_time)}` : `Opened ${dateTime(t.open_time)}`}
        {closed && t.commission != null && t.swap != null && (t.commission !== 0 || t.swap !== 0)
          ? `. Fees ${num(Math.abs(t.commission + t.swap))} included in P/L.` : ""}
      </div>
    </li>
  );
}

export default function TradesPage() {
  const { accounts, list, acct, select } = useAccounts();
  const [tab, setTab] = useState<"open" | "closed">("open");

  // open trades refresh on their own
  const open = usePoll(acct && tab === "open" ? () => api.history.trades(acct.id, "open", 100) : null, 10000, [acct?.id, tab]);

  // closed trades load in pages
  const [closed, setClosed] = useState<Trade[]>([]);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadClosed = useCallback(async (reset: boolean) => {
    if (!acct) return;
    setBusy(true); setError(null);
    try {
      const page = await api.history.trades(acct.id, "closed", PAGE, reset ? 0 : closed.length);
      setClosed((c) => (reset ? page.items : [...c, ...page.items]));
      setMore(page.has_more);
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  }, [acct, closed.length]);

  useEffect(() => {
    setClosed([]); setMore(false);
    if (acct && tab === "closed") void loadClosed(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [acct?.id, tab]);

  if (accounts.loading) return <div className="skeleton" style={{ height: 240 }} aria-busy="true" />;
  if (!acct) {
    return (
      <div className="stack"><h1>Trades</h1>
        <div className="panel"><section className="stack"><p className="muted">Connect an account to see its trades.</p>
          <div><Link className="btn primary" style={{ display: "inline-grid", placeItems: "center" }} href="/accounts">Add an account</Link></div></section></div>
      </div>
    );
  }

  const items = tab === "open" ? open.data?.items ?? [] : closed;
  const loading = tab === "open" ? open.loading : busy && closed.length === 0;
  const floating = tab === "open" ? items.reduce((s, t) => s + (t.profit ?? 0), 0) : null;

  return (
    <div className="stack">
      <div className="row between">
        <h1>Trades</h1>
        <div className="row">
          {list.length > 1 && (
            <>
              <label htmlFor="acct" className="sr">Account</label>
              <select id="acct" className="input" style={{ width: "auto", maxWidth: 260 }} value={acct.id} onChange={(e) => select(e.target.value)}>
                {list.map((a) => <option key={a.id} value={a.id}>{accountName(a)}</option>)}
              </select>
            </>
          )}
          <ModeBadge demo={acct.is_demo} />
        </div>
      </div>

      <div className="row between">
        <div className="seg" role="group" aria-label="Trade status">
          <button type="button" aria-pressed={tab === "open"} onClick={() => setTab("open")}>Open</button>
          <button type="button" aria-pressed={tab === "closed"} onClick={() => setTab("closed")}>Closed</button>
        </div>
        {floating !== null && items.length > 0 && (
          <p className="small muted">Floating total <strong className={tone(floating)}>{signed(floating)}</strong></p>
        )}
      </div>

      {error && <Banner tone="err">{error}</Banner>}

      {loading ? <div className="skeleton" style={{ height: 160 }} aria-busy="true" /> : items.length === 0 ? (
        <div className="panel"><section><p className="muted">
          {tab === "open" ? "No open trades right now." : "No closed trades yet. They show up here after the bot closes its first position."}
        </p></section></div>
      ) : (
        <div className="panel" style={{ overflow: "hidden" }}>
          <ul className="trades" aria-label={tab === "open" ? "Open trades" : "Closed trades"}>
            {items.map((t) => <Row key={t.id} t={t} />)}
          </ul>
        </div>
      )}

      {tab === "closed" && more && (
        <div><button className="btn" disabled={busy} onClick={() => loadClosed(false)}>{busy ? "Loading" : "Load more"}</button></div>
      )}
      <p className="small muted">Shows trades opened by this bot. Profit is after commission and swap. Times are shown in your local time.</p>
    </div>
  );
}
