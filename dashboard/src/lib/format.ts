/** The API sends naive UTC timestamps (no "Z"). Treat them as UTC. */
export function parseUtc(s: string | null): Date | null {
  if (!s) return null;
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z");
}

export function ageSeconds(s: string | null): number | null {
  const d = parseUtc(s);
  return d ? Math.max(0, Math.round((Date.now() - d.getTime()) / 1000)) : null;
}

export function ago(sec: number | null): string {
  if (sec === null) return "never";
  if (sec < 5) return "just now";
  if (sec < 60) return `${sec}s ago`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
  return `${Math.floor(sec / 3600)}h ago`;
}

export const num = (n: number | null | undefined, digits = 2) =>
  n === null || n === undefined ? "–" : n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const signed = (n: number) => (n > 0 ? "+" : n < 0 ? "−" : "") + num(Math.abs(n));

export const date = (s: string | null) => {
  const d = parseUtc(s);
  return d ? d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "–";
};

export function dateTime(s: string | null): string {
  const d = parseUtc(s);
  return d ? d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "–";
}

export function held(from: string | null, to: string | null): string {
  const a = parseUtc(from), b = parseUtc(to);
  if (!a || !b) return "";
  const m = Math.max(0, Math.round((b.getTime() - a.getTime()) / 60000));
  if (m < 60) return `${m}m`;
  if (m < 1440) return `${Math.floor(m / 60)}h ${m % 60}m`;
  return `${Math.floor(m / 1440)}d ${Math.floor((m % 1440) / 60)}h`;
}

/** Forex quotes need 5 decimals, gold 2. Pick by magnitude and trim nothing the broker sent. */
export const price = (n: number | null | undefined) =>
  n == null ? "–" : n.toLocaleString(undefined, { minimumFractionDigits: n >= 100 ? 2 : n >= 10 ? 3 : 5, maximumFractionDigits: n >= 100 ? 3 : n >= 10 ? 3 : 5 });
