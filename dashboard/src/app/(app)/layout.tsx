"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/lib/auth";
import { VerifyBanner } from "@/components/VerifyBanner";

const icons = {
  control: <path d="M4 18V9m5 9V5m5 13v-6m5 6V8" />,
  accounts: <><rect x="3" y="6" width="18" height="13" rx="2" /><path d="M3 10h18M7 15h3" /></>,
  trades: <path d="M5 7h14M5 12h14M5 17h9" />,
  billing: <><circle cx="12" cy="12" r="8" /><path d="M14.5 9.5c-.4-.7-1.2-1-2.5-1-1.5 0-2.5.6-2.5 1.6 0 2.2 5 1 5 3.2 0 1-1 1.7-2.5 1.7-1.3 0-2.2-.4-2.6-1.2M12 7v1.5M12 15.5V17" /></>,
  security: <path d="M12 3l7 3v5c0 5-3 8-7 10-4-2-7-5-7-10V6l7-3z" />,
};
const items = [
  { href: "/", label: "Control", icon: icons.control },
  { href: "/accounts", label: "Accounts", icon: icons.accounts },
  { href: "/trades", label: "Trades", icon: icons.trades },
  { href: "/billing", label: "Billing", icon: icons.billing },
  { href: "/security", label: "Security", icon: icons.security },
] as const;

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { status } = useAuth();
  const router = useRouter();
  const path = usePathname();

  useEffect(() => { if (status === "anon") router.replace("/login"); }, [status, router]);

  if (status !== "authed") {
    return <div className="main" aria-busy="true"><div className="skeleton" style={{ height: 180 }} /></div>;
  }
  return (
    <div className="shell">
      <div className="main"><VerifyBanner />{children}</div>
      <nav className="nav" aria-label="Main">
        <div className="brand">Caleb's PhantomBot</div>
        {items.map((it) => {
          const current = it.href === "/" ? path === "/" : path.startsWith(it.href);
          return (
            <Link key={it.href} href={it.href} aria-current={current ? "page" : undefined}>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>{it.icon}</svg>
              {it.label}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
