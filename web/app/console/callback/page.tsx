"use client";

// OIDC redirect target. The IdP sends the browser here with ?code=...&state=...
// We exchange the code for tokens, then replace the URL with /console so the
// one-time code never stays in browser history.

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { handleCallback } from "@/lib/oidc";
import styles from "@/components/console/console.module.css";

export default function CallbackPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Read the query string directly (avoids a Suspense boundary that
    // useSearchParams would require for static rendering).
    handleCallback(window.location.search)
      .then(() => router.replace("/console"))
      .catch((err: unknown) =>
        setError(err instanceof Error ? err.message : "Sign-in failed."),
      );
  }, [router]);

  return (
    <main className={styles.centered}>
      {error ? (
        <div className={`card ${styles.statusCard}`}>
          <h1>Sign-in failed</h1>
          <p className="alert alert-error">{error}</p>
          <Link href="/console" className="btn btn-primary">
            Try again
          </Link>
        </div>
      ) : (
        <p className="muted">
          <span className="spinner" /> Completing sign-in…
        </p>
      )}
    </main>
  );
}
