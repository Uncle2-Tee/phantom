// Where the FastAPI backend lives. Server-side only: the browser only ever talks to this site's own /api path.
const onHost = Boolean(process.env.VERCEL || process.env.NETLIFY);
const backend = (process.env.BACKEND_URL || "").replace(/\/+$/, "");
const direct = process.env.NEXT_PUBLIC_API_URL || "";       // optional: browser talks to the API directly (local dev)

if (onHost && !backend && !direct) {
  throw new Error(
    "\n\nBACKEND_URL is not set. This dashboard needs the address of your deployed backend (for example " +
    "https://phantom-api-zsqg.onrender.com, no trailing slash).\nSet it in your host's Environment Variables and redeploy. " +
    "Without it every login would fail. See DEPLOY.md, step 3.\n"
  );
}
if (onHost && backend && !/^https:\/\//.test(backend)) {
  throw new Error(`\n\nBACKEND_URL must start with https:// (got "${backend}").\n`);
}

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    // /api/auth/login -> <backend>/auth/login (the browser sees one origin, so cookies stay first-party)
    return backend ? [{ source: "/api/:path*", destination: `${backend}/:path*` }] : [];
  },
  async headers() {
    const csp = [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline'" + (process.env.NODE_ENV === "development" ? " 'unsafe-eval'" : ""),
      "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
      "font-src https://fonts.gstatic.com",
      "img-src 'self' data:",
      `connect-src 'self'${/^https?:\/\//.test(direct) ? " " + direct : ""}`,
      "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join("; ");
    return [{
      source: "/(.*)",
      headers: [
        { key: "Content-Security-Policy", value: csp },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "X-Frame-Options", value: "DENY" },
      ],
    }];
  },
};
export default nextConfig;
