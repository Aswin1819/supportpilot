"use client";

// Shares the signed-in user and an authenticated API caller with every tab,
// so tabs don't each re-implement token handling and 401 logic.

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { ApiError, type Me, type Role } from "@/lib/api";
import { clearSession, getAccessToken, login } from "@/lib/oidc";

interface ConsoleContextValue {
  me: Me;
  hasRole: (...roles: Role[]) => boolean;
  /**
   * Run an API call with the current access token. If the token is missing
   * or the API answers 401 (expired/revoked), we drop the session and send
   * the user back through login. Other errors are re-thrown to the caller.
   */
  authed: <T>(fn: (token: string) => Promise<T>) => Promise<T>;
}

const Ctx = createContext<ConsoleContextValue | null>(null);

export function useConsole(): ConsoleContextValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useConsole must be used inside <ConsoleProvider>");
  return v;
}

/** Thrown (and swallowed by tabs) while we redirect to the IdP. */
export class RedirectingToLogin extends Error {}

export async function callWithToken<T>(fn: (token: string) => Promise<T>): Promise<T> {
  const token = getAccessToken();
  if (!token) {
    clearSession();
    await login();
    throw new RedirectingToLogin();
  }
  try {
    return await fn(token);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      clearSession();
      await login();
      throw new RedirectingToLogin();
    }
    throw err;
  }
}

export function ConsoleProvider({ me, children }: { me: Me; children: React.ReactNode }) {
  const hasRole = useCallback(
    (...roles: Role[]) => roles.some((r) => me.roles.includes(r)),
    [me.roles],
  );
  return (
    <Ctx.Provider value={{ me, hasRole, authed: callWithToken }}>{children}</Ctx.Provider>
  );
}

/**
 * Tiny data-loading hook: runs `load` on mount (and when `deps` change),
 * tracks loading/error, and exposes `reload` and `setData` for optimistic
 * updates (e.g. replacing one approval after a decision).
 */
export function useApiData<T>(
  load: (token: string) => Promise<T>,
  deps: React.DependencyList,
) {
  const { authed } = useConsole();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    authed(load)
      .then((d) => !cancelled && setData(d))
      .catch((e) => {
        if (!cancelled && !(e instanceof RedirectingToLogin)) setError(e);
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version]);

  return { data, setData, error, loading, reload: () => setVersion((v) => v + 1) };
}

/** Human-readable error text; 403 gets a role-specific hint. */
export function describeError(err: unknown, forbiddenText?: string): string {
  if (err instanceof ApiError) {
    if (err.status === 403 && forbiddenText) return forbiddenText;
    return err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}
