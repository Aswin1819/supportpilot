import Link from "next/link";
import styles from "./page.module.css";

const DEMO_STORES = [
  { slug: "acme", name: "Acme", blurb: "Demo store #1: customer-facing support chat." },
  { slug: "globex", name: "Globex", blurb: "Demo store #2: same agent, separate tenant data and refund limits." },
];

export default function LandingPage() {
  return (
    <main className={styles.page}>
      <header className={styles.hero}>
        <span className="badge badge-accent">Portfolio demo</span>
        <h1>SupportPilot</h1>
        <p className={styles.lead}>
          An AI support agent for e-commerce merchants. It looks up orders,
          answers policy questions and issues refunds, with guardrails,
          PII redaction and a human approval queue for anything above the
          merchant&apos;s auto-refund limit.
        </p>
        <ul className={styles.features}>
          <li>Multi-tenant: each store has its own data, limits and staff</li>
          <li>Staff console behind OIDC single sign-on (Keycloak)</li>
          <li>Role-based refund approvals with a full audit log</li>
        </ul>
      </header>

      <section className={styles.grid}>
        {DEMO_STORES.map((s) => (
          <Link key={s.slug} href={`/chat/${s.slug}`} className={`card ${styles.tile}`}>
            <span className={styles.tileLabel}>Customer chat</span>
            <h2>{s.name}</h2>
            <p className="muted">{s.blurb}</p>
            <span className={styles.tileCta}>Open /chat/{s.slug} →</span>
          </Link>
        ))}
        <Link href="/console" className={`card ${styles.tile}`}>
          <span className={styles.tileLabel}>Staff</span>
          <h2>Support console</h2>
          <p className="muted">
            Approve refunds, review conversations, handoffs and the audit log.
            Requires sign-in.
          </p>
          <span className={styles.tileCta}>Open /console →</span>
        </Link>
      </section>
    </main>
  );
}
