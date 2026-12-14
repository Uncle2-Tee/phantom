/** Pure chart maths (no React, no DOM) so it can be tested in isolation. */

export type Pt = { x: number; y: number };

/** Value range with breathing room; a flat series still gets a visible band. */
export function extent(values: number[]): [number, number] {
  const lo = Math.min(...values), hi = Math.max(...values);
  if (!isFinite(lo) || !isFinite(hi)) return [0, 1];
  if (lo === hi) {
    const pad = Math.abs(lo) * 0.01 || 1;
    return [lo - pad, hi + pad];
  }
  const pad = (hi - lo) * 0.12;
  return [lo - pad, hi + pad];
}

function niceStep(raw: number): number {
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  return (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
}

/** "Nice" gridline values (1, 2, 5 times a power of ten) inside [lo, hi]. Always tries for at least two. */
export function niceTicks(lo: number, hi: number, target = 3): number[] {
  let raw = (hi - lo) / target;
  if (!(raw > 0)) return [];
  let out: number[] = [];
  for (let attempt = 0; attempt < 4; attempt++) {
    const step = niceStep(raw);
    out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
    if (out.length >= 2) break;
    raw /= 2; // range sits between two coarse gridlines: use a finer step
  }
  return out;
}

export const linear = (d0: number, d1: number, r0: number, r1: number) => (v: number) =>
  d1 === d0 ? (r0 + r1) / 2 : r0 + ((v - d0) / (d1 - d0)) * (r1 - r0);

/** Index of the entry in ascending `xs` closest to `x`. */
export function nearestIndex(xs: number[], x: number): number {
  let lo = 0, hi = xs.length - 1;
  if (hi < 0) return -1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] <= x) lo = mid; else hi = mid;
  }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

export function linePath(pts: Pt[]): string {
  return pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
}

export function areaPath(pts: Pt[], baseY: number): string {
  if (!pts.length) return "";
  return `${linePath(pts)} L${pts[pts.length - 1].x.toFixed(1)} ${baseY} L${pts[0].x.toFixed(1)} ${baseY} Z`;
}

/** Fewest decimals that show every tick exactly (so 1.08025 is never displayed as 1.08). */
export function decimalsForTicks(ticks: number[]): number {
  for (let d = 0; d <= 6; d++) {
    const f = Math.pow(10, d);
    if (ticks.every((t) => Math.abs(Math.round(t * f) / f - t) < 1e-9)) return d;
  }
  return 6;
}

export type RangeKey = "1d" | "7d" | "30d" | "90d" | "all";

export function timeLabel(range: RangeKey, ms: number, long = false): string {
  const d = new Date(ms);
  if (range === "1d") return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  if (long || range === "7d")
    return d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  if (range === "all") return d.toLocaleDateString(undefined, { month: "short", year: "numeric" });
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
