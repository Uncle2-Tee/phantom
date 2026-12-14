import type { Account } from "@/lib/types";

export function ModeBadge({ demo }: { demo: Account["is_demo"] }) {
  if (demo === true) return <span className="pill">Demo</span>;
  if (demo === false) return <span className="pill live">Live</span>;
  return <span className="pill">Mode unknown</span>;
}

export function ConnPill({ status }: { status: Account["status"] }) {
  const map = { pending: ["hold", "Checking login"], active: ["gain", "Connected"], failed: ["loss", "Login failed"] } as const;
  const [tone, text] = map[status];
  return <span className="pill"><span className={`dot ${tone}`} />{text}</span>;
}

export function Banner({ tone = "info", children }: { tone?: "info" | "warn" | "err"; children: React.ReactNode }) {
  return <div className={`banner ${tone}`} role={tone === "err" ? "alert" : "status"}>{children}</div>;
}

export function accountName(a: Account) {
  return a.label || `${a.login} on ${a.server}`;
}
