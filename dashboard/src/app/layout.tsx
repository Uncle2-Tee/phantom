import type { Metadata, Viewport } from "next";
import { createElement, type ReactNode } from "react";
import { AuthProvider } from "@/lib/auth";
// @ts-ignore -- Next.js handles loading this stylesheet at build time.
import "./globals.css";

export const metadata: Metadata = {
  title: "Caleb's PhantomBot",
  description: "Run and monitor your MT5 trading bot.",
  robots: { index: false },
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return createElement(
    "html",
    { lang: "en" },
    createElement(
      "head",
      null,
      createElement("link", { rel: "preconnect", href: "https://fonts.googleapis.com" }),
      createElement("link", { rel: "preconnect", href: "https://fonts.gstatic.com", crossOrigin: "" }),
      createElement("link", {
        rel: "stylesheet",
        href: "https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@400;500;600;700&family=Source+Serif+4:opsz,wght@8..60,500;8..60,600&display=swap",
      }),
    ),
    createElement("body", null, createElement(AuthProvider, null, children)),
  );
}
