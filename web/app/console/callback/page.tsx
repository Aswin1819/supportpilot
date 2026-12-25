"use client";

// OIDC redirect target. The IdP sends the browser here with ?code=...&state=...
// We exchange the code for tokens, then replace the URL with /console so the
// one-time code never stays in browser history.

import { LogIn } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Loading } from "@/components/ui/states";
import { handleCallback } from "@/lib/oidc";

export default function CallbackPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Read the query string directly (avoids the Suspense boundary that
    // useSearchParams would need for static rendering).
    handleCallback(window.location.search)
      .then(() => router.replace("/console"))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Sign-in failed."));
  }, [router]);

  return (
    <>
      <AppHeader />
      <main id="main" className="mx-auto flex max-w-md justify-center px-4 py-16">
        {error ? (
          <Card className="w-full p-6">
            <h1 className="text-lg font-semibold">Sign-in didn&apos;t finish</h1>
            <Alert tone="danger" className="mt-4">
              {error}
            </Alert>
            <Button asChild variant="primary" className="mt-6">
              <Link href="/console">
                <LogIn /> Try again
              </Link>
            </Button>
          </Card>
        ) : (
          <Loading label="Completing sign-in…" />
        )}
      </main>
    </>
  );
}
