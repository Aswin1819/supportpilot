// Central place for environment-driven configuration.
//
// Next.js inlines `process.env.NEXT_PUBLIC_*` into the browser bundle at
// BUILD time, so these must be referenced with their full literal names
// (dynamic lookups like process.env[name] would not be replaced).

export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8104"
).replace(/\/+$/, "");

export const OIDC_ISSUER = (
  process.env.NEXT_PUBLIC_OIDC_ISSUER ||
  "http://localhost:8304/realms/supportpilot"
).replace(/\/+$/, "");

export const OIDC_CLIENT_ID =
  process.env.NEXT_PUBLIC_OIDC_CLIENT_ID || "supportpilot-web";
