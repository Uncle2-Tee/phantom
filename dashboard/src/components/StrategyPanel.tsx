"use client";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { ApiError, api, errorText } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { Banner } from "./ui";
import type { Account, ParamDef, ParamValue, StrategyInfo, StrategyMode } from "@/lib/types";

const defaults = (s: StrategyInfo): Record<string, ParamValue> => Object.fromEntries(s.params.map((p) => [p.key, p.default]));

const FIDELITY: Record<StrategyInfo["fidelity"], string> = {
  original: "Defined by us",
  port: "Ported from a published script",
  interpreted: "Our interpretation: check it matches what you expect",
};

function ParamInput({ p, v, onChange }: { p: ParamDef; v: ParamValue; onChange: (v: ParamValue) => void }) {
  const id = `p-${p.key}`;
  if (p.kind === "bool") {
    return (
      <label className="check" htmlFor={id}>
        <input id={id} type="checkbox" checked={v === true} onChange={(e) => onChange(e.target.checked)} />
        <span>{p.label}{p.help && <><br /><span className="muted small">{p.help}</span></>}</span>
      </label>
    );
  }
  return (
    <div className="field">
      <label htmlFor={id}>{p.label}</label>
      {p.kind === "choice" ? (
        <select id={id} className="input" value={String(v)} onChange={(e) => onChange(e.target.value)}>
          {(p.choices ?? []).map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      ) : (
        <input id={id} className="input num" type="number" required value={Number.isNaN(v as number) ? "" : (v as number)}
          min={p.min} max={p.max} step={p.kind === "int" ? 1 : p.step ?? "any"}
          onChange={(e) => onChange(e.target.value === "" ? NaN : p.kind === "int" ? parseInt(e.target.value, 10) : parseFloat(e.target.value))} />
      )}
      {p.help && <span className="hint">{p.help}</span>}
    </div>
  );
}

export function StrategyPanel({ account }: { account: Account }) {
  const cat = usePoll(api.strategies.catalog, 3_600_000);
  const cur = usePoll(() => api.strategies.get(account.id), 60_000, [account.id]);
  const list = cat.data?.strategies ?? [];

  const [mode, setMode] = useState<StrategyMode>("manual");
  const [name, setName] = useState("");
  const [symbol, setSymbol] = useState("EURUSD");
  const [tf, setTf] = useState("M15");
  const [params, setParams] = useState<Record<string, ParamValue>>({});
  const [risk, setRisk] = useState(0.5);
  const [maxSpread, setMaxSpread] = useState(0);
  const [live, setLive] = useState(false);
  const [msg, setMsg] = useState<{ tone: "info" | "err"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const info = useMemo(() => list.find((s) => s.name === name) ?? null, [list, name]);

  useEffect(() => {                       // load the saved config once both requests are back
    if (loaded || !cat.data || cur.loading) return;
    const c = cur.data;
    if (c) { setMode(c.mode ?? "manual"); setName(c.mode === "auto" ? "" : c.strategy ?? "");  setSymbol(c.symbol); setTf(c.timeframe); setParams(c.params); setRisk(c.risk_pct); setMaxSpread(c.max_spread_points); }
    setLoaded(true);
  }, [cat.data, cur.data, cur.loading, loaded]);

  function pick(n: string) {
    setName(n); setMsg(null);
    const s = list.find((x) => x.name === n);
    setParams(s ? defaults(s) : {});
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (mode === "manual" && !info) return;
    setBusy(true); setMsg(null);
    try {
      await api.strategies.set(account.id, { mode, strategy: mode === "auto" ? undefined : name, symbol: symbol.trim(), timeframe: tf, params: mode === "auto" ? {} : params, risk_pct: risk, max_spread_points: maxSpread, confirm_live: live });
      await cur.refresh();
      setMsg({ tone: "info", text: "Saved. It takes effect the next time the bot starts." });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError && err.detail === "confirm_live_required" ? "Tick the box below to confirm this account may trade real money." : errorText(err) });
    } finally { setBusy(false); }
  }

  async function clear() {
    setBusy(true); setMsg(null);
    try { await api.strategies.clear(account.id); setName(""); setParams({}); setMode("manual"); await cur.refresh(); setMsg({ tone: "info", text: "Strategy removed. The bot will only monitor this account." }); }
    catch (err) { setMsg({ tone: "err", text: errorText(err) }); }
    finally { setBusy(false); }
  }

  if (cat.loading || cur.loading) return <div className="skeleton" style={{ height: 160 }} aria-busy="true" />;
  const isLive = account.is_demo !== true;

  return (
    <form className="panel" onSubmit={save}>
      <section className="stack">
        <h2>Strategy</h2>
        <p className="muted small">Without a strategy the bot only monitors this account and never trades.</p>
        {msg && <Banner tone={msg.tone}>{msg.text}</Banner>}
        <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend className="small muted">How should the strategy be chosen?</legend>
          <label className="check">
            <input type="radio" name="mode" checked={mode === "manual"} onChange={() => { setMode("manual"); setMsg(null); }} />
            <span><strong>I choose the strategy</strong><br /><span className="muted small">Pick one below and adjust its settings yourself.</span></span>
          </label>
          <label className="check">
            <input type="radio" name="mode" checked={mode === "auto"} onChange={() => { setMode("auto"); setMsg(null); }} />
            <span><strong>Recommend for me</strong><br /><span className="muted small">When the bot starts, the engine tests every strategy below on this symbol's recent history (spread and costs included) and runs the best one only if it also made money on data it was not tuned on.</span></span>
          </label>
        </fieldset>
        {mode === "auto" && (
          <Banner tone="info">
            If no strategy holds up, the engine <strong>recommends staying out</strong>: the bot keeps monitoring and does not trade. Its choice is made once per start from past data, which does not predict the future, and it is written to the worker log. Candidates: {list.map((s) => s.title).join("; ")}.
          </Banner>
        )}
        {mode === "manual" && <div className="field">
          <label htmlFor="strat">Strategy</label>
          <select id="strat" className="input" value={name} onChange={(e) => pick(e.target.value)}>
            <option value="">None (monitor only)</option>
            {list.map((s) => <option key={s.name} value={s.name}>{s.title}</option>)}
          </select>
        </div>}
        {mode === "manual" && info && (<>
          <p>{info.description}</p>
          <p className="small"><span className="pill">{FIDELITY[info.fidelity]}</span></p>
          <details>
            <summary className="small">Where this logic comes from</summary>
            <p className="small muted" style={{ marginTop: 8 }}>{info.provenance}</p>
          </details>
        </>)}
      </section>

      {(mode === "auto" || info) && (<>
        <section className="stack">
          <div className="grid2">
            <div className="field">
              <label htmlFor="sym">Symbol</label>
              <input id="sym" className="input" list="symbols" required value={symbol} pattern="[A-Za-z0-9._#\-]{3,24}" onChange={(e) => setSymbol(e.target.value)} aria-describedby="sym-hint" />
              <datalist id="symbols">{(cat.data?.instruments ?? []).map((i) => <option key={i} value={i} />)}</datalist>
              <span id="sym-hint" className="hint">Exactly as your broker names it (Exness often adds a suffix, such as EURUSDm).</span>
            </div>
            <div className="field">
              <label htmlFor="tf">Timeframe</label>
              <select id="tf" className="input" value={tf} onChange={(e) => setTf(e.target.value)}>
                {(cat.data?.timeframes ?? []).map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="risk">Risk per trade (% of balance)</label>
              <input id="risk" className="input num" type="number" required min={0.1} max={cat.data?.max_risk_pct ?? 2} step={0.1} value={Number.isNaN(risk) ? "" : risk} onChange={(e) => setRisk(parseFloat(e.target.value))} aria-describedby="risk-hint" />
              <span id="risk-hint" className="hint">Position size is set so a stop-out loses about this much. Capped at {cat.data?.max_risk_pct ?? 2}%. Your account's own limits still apply.</span>
            </div>
            <div className="field">
              <label htmlFor="msp">Skip entries when spread is wider than (points, 0 = off)</label>
              <input id="msp" className="input num" type="number" min={0} max={1000} step={1} value={Number.isNaN(maxSpread) ? "" : maxSpread} onChange={(e) => setMaxSpread(parseFloat(e.target.value))} />
            </div>
          </div>
          {mode === "manual" && info && <details>
            <summary>Strategy settings</summary>
            <div className="stack" style={{ marginTop: 14 }}>
              <div className="grid2">{info.params.filter((p) => p.kind !== "bool").map((p) => <ParamInput key={p.key} p={p} v={params[p.key] ?? p.default} onChange={(v) => setParams({ ...params, [p.key]: v })} />)}</div>
              {info.params.filter((p) => p.kind === "bool").map((p) => <ParamInput key={p.key} p={p} v={params[p.key] ?? p.default} onChange={(v) => setParams({ ...params, [p.key]: v })} />)}
              <button type="button" className="btn quiet" style={{ justifySelf: "start" }} onClick={() => setParams(defaults(info))}>Reset to defaults</button>
            </div>
          </details>}
        </section>

        <section className="stack">
          <Banner tone="warn">
            No strategy can promise profit. Before using one, <strong>backtest it</strong> on your broker's data and <strong>run it on a demo account for weeks</strong>.
            <br /><code className="small">{mode === "auto" ? `python -m quant recommend --data bars.csv --symbol ${symbol} --tf ${tf}` : `python -m quant run --strategy ${name} --data bars.csv --symbol ${symbol} --tf ${tf}`}</code>
          </Banner>
          {isLive && (
            <label className="check">
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
              <span>This account may trade real money. I've tested this strategy and accept that I can lose money.</span>
            </label>
          )}
          <div className="row">
            <button className="btn primary" disabled={busy || (isLive && !live)}>{busy ? "Saving" : cur.data ? "Save changes" : "Use this strategy"}</button>
            {cur.data && <button type="button" className="btn danger" disabled={busy} onClick={clear}>Remove strategy</button>}
          </div>
        </section>
      </>)}
    </form>
  );
}
