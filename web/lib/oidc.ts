/* eslint-disable @next/next/no-location-assign-relative-destination --
   These are full-page navigations to the identity provider (login/logout), not Next.js routes. */
// Minimal OpenID Connect client: Authorization Code flow + PKCE.
//
// Why PKCE? This is a "public" client: code running in a browser cannot keep
// a client secret. PKCE (RFC 7636) replaces the secret with a one-time proof:
//   1. Before redirecting, we generate a random `code_verifier` and send only
//      its SHA-256 hash (`code_challenge`) to the IdP.
//   2. When exchanging the returned `code` for tokens, we send the original
//      verifier. The IdP hashes it and checks it matches the challenge.
// Someone who intercepts the authorization code cannot redeem it, because
// they never saw the verifier (it never left this browser tab).
//
// `state` is a separate random value echoed back by the IdP; checking it on
// return protects against CSRF (an attacker tricking us into finishing a
// login flow they started).
//
// Token storage trade-off: tokens live in sessionStorage (per-tab, cleared
// when the tab closes). Any script on this origin can read them, so an XSS
// bug would expose them. That is acceptable for a demo. Production would use
// a Backend-for-Frontend that keeps tokens server-side and gives the browser
// only an httpOnly, SameSite session cookie.

import { OIDC_CLIENT_ID, OIDC_ISSUER } from "./config";

interface DiscoveryDocument {
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

interface TokenResponse {
  access_token: string;
  id_token?: string;
  expires_in?: number;
  token_type: string;
}

// sessionStorage keys
const K = {
  accessToken: "sp.access_token",
  idToken: "sp.id_token",
  expiresAt: "sp.expires_at",
  verifier: "sp.pkce_verifier",
  state: "sp.oauth_state",
} as const;

// ---------- Helpers ----------

let discoveryCache: Promise<DiscoveryDocument> | null = null;

/** Fetch (once per page load) the IdP's endpoint URLs from its discovery doc. */
export function discover(): Promise<DiscoveryDocument> {
  if (!discoveryCache) {
    discoveryCache = fetch(`${OIDC_ISSUER}/.well-known/openid-configuration`)
      .then((res) => {
        if (!res.ok) throw new Error(`OIDC discovery failed (${res.status})`);
        return res.json() as Promise<DiscoveryDocument>;
      })
      .catch((err) => {
        discoveryCache = null; // allow retry
        throw err instanceof Error ? err : new Error("Could not reach the identity provider.");
      });
  }
  return discoveryCache;
}

/** Base64url encoding (RFC 4648 §5): URL-safe alphabet, no padding. */
function base64url(bytes: Uint8Array): string {
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Cryptographically random string (32 bytes -> 43 base64url chars). */
function randomString(): string {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  return base64url(bytes);
}

/** PKCE S256: code_challenge = BASE64URL(SHA256(code_verifier)). */
async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

function redirectUri(): string {
  return `${window.location.origin}/console/callback`;
}

// ---------- Public API ----------

/** Start login: store verifier + state, then redirect to the IdP. */
export async function login(): Promise<void> {
  const config = await discover();
  const verifier = randomString();
  const state = randomString();
  sessionStorage.setItem(K.verifier, verifier);
  sessionStorage.setItem(K.state, state);

  const params = new URLSearchParams({
    response_type: "code",
    client_id: OIDC_CLIENT_ID,
    redirect_uri: redirectUri(),
    scope: "openid profile email",
    state,
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: "S256",
  });
  window.location.assign(`${config.authorization_endpoint}?${params}`);
}

// React StrictMode runs effects twice in development. An authorization code
// can only be redeemed once, so we de-duplicate the exchange here.
let pendingCallback: Promise<void> | null = null;

/** Finish login on /console/callback: validate state, exchange code for tokens. */
export function handleCallback(search: string): Promise<void> {
  if (!pendingCallback) pendingCallback = exchangeCode(search);
  return pendingCallback;
}

// Plain-language text for the OAuth error codes people actually run into.
const IDP_ERRORS: Record<string, string> = {
  access_denied: "Sign-in was cancelled or your account isn't allowed to use the console.",
  login_required: "Your session has ended. Please sign in again.",
  temporarily_unavailable: "The sign-in service is busy. Please try again in a moment.",
  server_error: "The sign-in service had a problem. Please try again.",
};

async function exchangeCode(search: string): Promise<void> {
  const params = new URLSearchParams(search);
  const error = params.get("error");
  if (error) {
    throw new Error(IDP_ERRORS[error] ?? params.get("error_description") ?? error);
  }

  const code = params.get("code");
  const state = params.get("state");
  const expectedState = sessionStorage.getItem(K.state);
  const verifier = sessionStorage.getItem(K.verifier);
  // One-time values: remove them whatever happens next.
  sessionStorage.removeItem(K.state);
  sessionStorage.removeItem(K.verifier);

  if (!code) throw new Error("Missing authorization code.");
  if (!state || state !== expectedState) {
    throw new Error("Login state mismatch. Please try signing in again.");
  }
  if (!verifier) throw new Error("Missing PKCE verifier. Please sign in again.");

  const config = await discover();
  const res = await fetch(config.token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: redirectUri(),
      client_id: OIDC_CLIENT_ID,
      code_verifier: verifier,
    }),
  });
  if (!res.ok) {
    let msg = `Token exchange failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.error_description || data.error) {
        msg = data.error_description || data.error;
      }
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }

  const tokens = (await res.json()) as TokenResponse;
  sessionStorage.setItem(K.accessToken, tokens.access_token);
  if (tokens.id_token) sessionStorage.setItem(K.idToken, tokens.id_token);
  if (tokens.expires_in) {
    sessionStorage.setItem(K.expiresAt, String(Date.now() + tokens.expires_in * 1000));
  }
}

/**
 * Current access token, or null if missing/expired. We don't use refresh
 * tokens in this demo: when the token expires the user just logs in again
 * (Keycloak usually still has an SSO session, so it's a quick redirect).
 */
export function getAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  const token = sessionStorage.getItem(K.accessToken);
  const expiresAt = Number(sessionStorage.getItem(K.expiresAt) || 0);
  // 10s skew so we don't send a token that expires in flight.
  if (!token || (expiresAt && Date.now() > expiresAt - 10_000)) return null;
  return token;
}

/** Drop tokens locally (e.g. after a 401) without leaving the page. */
export function clearSession(): void {
  for (const key of Object.values(K)) sessionStorage.removeItem(key);
}

/** Log out locally and at the IdP (RP-initiated logout). */
export async function logout(): Promise<void> {
  const idToken = sessionStorage.getItem(K.idToken);
  clearSession();
  const home = `${window.location.origin}/`;
  try {
    const config = await discover();
    if (!config.end_session_endpoint) {
      window.location.assign(home);
      return;
    }
    const params = new URLSearchParams({
      post_logout_redirect_uri: home,
      client_id: OIDC_CLIENT_ID,
    });
    if (idToken) params.set("id_token_hint", idToken);
    window.location.assign(`${config.end_session_endpoint}?${params}`);
  } catch {
    window.location.assign(home);
  }
}
