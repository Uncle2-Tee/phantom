import Link from "next/link";

export default function NotFound() {
  return (
    <main className="main" style={{ maxWidth: 480, margin: "20vh auto", padding: 24 }}>
      <h1>Page not found</h1>
      <p className="muted">That address doesn't exist. Head back to the dashboard.</p>
      <p><Link href="/">Go to the dashboard</Link></p>
    </main>
  );
}
