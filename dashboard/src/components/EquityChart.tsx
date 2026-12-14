"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { areaPath, decimalsForTicks, extent, linePath, linear, nearestIndex, niceTicks, timeLabel } from "@/lib/chart";
import { parseUtc, num } from "@/lib/format";
import type { EquityPoint, RangeKey } from "@/lib/types";

const H = 220, PAD = { top: 14, right: 56, bottom: 26, left: 4 };

/** Responsive SVG line chart. Hover/touch-drag or arrow keys to read exact values. */
export function EquityChart({ points, range }: { points: EquityPoint[]; range: RangeKey }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(600);
  const [active, setActive] = useState<number | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  useEffect(() => setActive(null), [points]);

  const g = useMemo(() => {
    const ts = points.map((p) => parseUtc(p.t)!.getTime());
    const vs = points.map((p) => p.equity);
    const [lo, hi] = extent(vs);
    const x = linear(ts[0], ts[ts.length - 1], PAD.left, w - PAD.right);
    const y = linear(lo, hi, H - PAD.bottom, PAD.top);
    const xy = points.map((_, i) => ({ x: x(ts[i]), y: y(vs[i]) }));
    const ticks = niceTicks(lo, hi, 4);
    const dec = ticks.length ? Math.max(2, decimalsForTicks(ticks)) : 2; // money: never fewer than 2 decimals
    return { ts, vs, xy, y, ticks, dec, lo, hi };
  }, [points, w]);

  if (points.length < 2) {
    return (
      <div className="skeleton" style={{ height: H, display: "grid", placeItems: "center", padding: 16, textAlign: "center" }}>
        <p className="muted small" style={{ maxWidth: "34ch" }}>
          The chart fills in once the bot has been running for a few minutes.
        </p>
      </div>
    );
  }

  const last = points.length - 1;
  const shown = active ?? last;
  const up = g.vs[last] >= g.vs[0];
  const at = (clientX: number) => {
    const r = box.current!.getBoundingClientRect();
    setActive(nearestIndex(g.xy.map((p) => p.x), clientX - r.left));
  };
  const tipLeft = Math.min(Math.max(g.xy[shown].x - 64, 0), w - 132);

  return (
    <div
      className="chart" ref={box} tabIndex={0} role="group"
      aria-label={`Equity chart from ${num(g.vs[0])} to ${num(g.vs[last])}. Use the left and right arrow keys to read values.`}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft") { e.preventDefault(); setActive(Math.max(0, shown - 1)); }
        if (e.key === "ArrowRight") { e.preventDefault(); setActive(Math.min(last, shown + 1)); }
        if (e.key === "Escape") setActive(null);
      }}
      onBlur={() => setActive(null)}
    >
      <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} style={{ touchAction: "pan-y" }}
        onPointerMove={(e) => at(e.clientX)} onPointerDown={(e) => at(e.clientX)} onPointerLeave={(e) => e.pointerType === "mouse" && setActive(null)}>
        {g.ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={w - PAD.right} y1={g.y(t)} y2={g.y(t)} stroke="var(--line)" strokeWidth="1" />
            <text x={w} y={g.y(t) + 4} textAnchor="end">{t.toLocaleString(undefined, { minimumFractionDigits: g.dec, maximumFractionDigits: g.dec })}</text>
          </g>
        ))}
        {g.vs[0] > g.lo && g.vs[0] < g.hi && (
          <line x1={PAD.left} x2={w - PAD.right} y1={g.y(g.vs[0])} y2={g.y(g.vs[0])} stroke="var(--slate)" strokeWidth="1" strokeDasharray="3 4" opacity="0.7" />
        )}
        <path d={areaPath(g.xy, H - PAD.bottom)} fill="var(--signal)" fillOpacity="0.08" />
        <path d={linePath(g.xy)} className="line" />
        <text x={PAD.left} y={H - 6} textAnchor="start">{timeLabel(range, g.ts[0])}</text>
        <text x={w - PAD.right} y={H - 6} textAnchor="end">{timeLabel(range, g.ts[last])}</text>
        {active !== null && (
          <g>
            <line x1={g.xy[shown].x} x2={g.xy[shown].x} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--slate)" strokeWidth="1" />
            <circle cx={g.xy[shown].x} cy={g.xy[shown].y} r="5" fill="var(--surface)" stroke="var(--signal)" strokeWidth="2.5" />
          </g>
        )}
      </svg>
      {active !== null && (
        <div className="tip num" style={{ left: tipLeft }}>
          <div>{num(g.vs[shown])}</div>
          <div style={{ opacity: 0.75 }}>{timeLabel(range, g.ts[shown], true)}</div>
        </div>
      )}
      <span className="sr" aria-live="polite">{active !== null ? `${num(g.vs[shown])} at ${timeLabel(range, g.ts[shown], true)}` : ""}</span>
      <span className="sr">{up ? "Equity is up over this period." : "Equity is down over this period."}</span>
    </div>
  );
}
