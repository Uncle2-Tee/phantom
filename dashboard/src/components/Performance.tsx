"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { date, num, signed } from "@/lib/format";
import { usePoll } from "@/lib/usePoll";
import { EquityChart } from "./EquityChart";
import type { RangeKey } from "@/lib/types";

const RANGES: { key: RangeKey; label: string; name: string }[] = [
  { key: "1d", label: "1D", name: "Last 24 hours" },
  { key: "7d", label: "1W", name: "Last 7 days" },
  { key: "30d", label: "1M", name: "Last 30 days" },
  { key: "90d", label: "3M", name: "Last 90 days" },
  { key: "all", label: "All", name: "All time" },
];

const tone = (n: number | null | undefined) => (n == null || n === 0 ? "" : n > 0 ? "gain" : "loss");

export function Performance({ accountId }: { accountId: string }) {
  const [range, setRange] = useState<RangeKey>("7d");
  const eq = usePoll(() => api.history.equity(accountId, range), 60000, [accountId, range]);
  const st = usePoll(() => api.history.stats(accountId, range), 60000, [accountId, range]);
  const s = eq.data?.summary ?? null;
  const t = st.data;
  const name = RANGES.find((r) => r.key === range)!.name;

  return (
    <div className="stack">
      <div className="row between">
        <h2>Performance</h2>
        <div className="seg" role="group" aria-label="Time range">
          {RANGES.map((r) => (
            <button key={r.key} type="button" aria-pressed={range === r.key} onClick={() => setRange(r.key)} aria-label={r.name}>{r.label}</button>
          ))}
        </div>
      </div>

      {eq.loading ? <div className="skeleton" style={{ height: 220 }} aria-busy="true" /> : <EquityChart points={eq.data?.points ?? []} range={range} />}

      <dl className="figs six" style={{ margin: 0 }}>
        <div className="fig"><dt>Profit</dt><dd className={tone(s?.profit)}>{s ? signed(s.profit) : "–"}</dd></div>
        <div className="fig"><dt>Return</dt><dd className={tone(s?.return_pct)}>{s?.return_pct == null ? "–" : `${s.return_pct > 0 ? "+" : s.return_pct < 0 ? "−" : ""}${Math.abs(s.return_pct).toFixed(2)}%`}</dd></div>
        <div className="fig"><dt>Max drawdown</dt><dd>{s ? `${s.max_drawdown_pct.toFixed(2)}%` : "–"}</dd></div>
        <div className="fig"><dt>Win rate</dt><dd>{t?.trades ? `${t.win_rate_pct}%` : "–"}</dd></div>
        <div className="fig"><dt>Profit factor</dt><dd>{!t?.trades ? "–" : t.profit_factor == null ? "No losses" : t.profit_factor.toFixed(2)}</dd></div>
        <div className="fig"><dt>Closed trades</dt><dd>{t?.trades ?? "–"}</dd></div>
      </dl>

      <p className="small muted">
        {name}.{" "}
        {s && s.net_cashflow !== 0
          ? `This period includes deposits or withdrawals (net ${signed(s.net_cashflow)}, latest ${date(s.cashflows[s.cashflows.length - 1]?.t ?? null)}). Profit and return leave them out; the chart shows actual account equity.`
          : "Profit and return leave out deposits and withdrawals."}{" "}
        Equity covers the whole account. Trade statistics count only this bot's trades.
      </p>
    </div>
  );
}
