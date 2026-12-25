# SupportPilot web

The Next.js frontend for SupportPilot. It has two parts:

- **Customer chat** (`/chat/[tenant]`): a support widget for a store's shoppers. No login.
- **Staff console** (`/console`): refund approvals, conversations, handoffs, audit log and
  settings. Staff sign in with OIDC single sign-on (Keycloak).

Stack: Next.js 16 (App Router), TypeScript, React 19, Tailwind CSS v4, Radix primitives and
lucide icons. ESLint (Next core-web-vitals + TypeScript) and Prettier (with the Tailwind plugin).

## Design system

The look is shared with the other projects in this portfolio; only the accent colour (violet here)
changes.

- **Tokens** are CSS variables in `app/globals.css` (`--background`, `--surface`, `--foreground`,
  `--muted`, `--border`, `--primary`, `--ring`, and `success` / `warning` / `danger` / `info` with
  `-soft` tints), mapped to Tailwind colours with `@theme inline`. Slate neutrals; text colours
  meet WCAG AA on their backgrounds in both themes.
- **Light, dark and system** themes: `components/ThemeToggle.tsx` sets a `dark` class on `<html>`.
  A small inline script applies the saved choice before first paint, so there is no flash.
- **Components** in `components/ui/` follow the shadcn/ui pattern (copy-in, `cva` variants,
  `cn()` helper): `Button`, `Badge`, `Card`, `Input`/`Textarea`/`Select`/`Label`, `Alert`, `Tabs`
  (Radix), `Table`, and `Spinner` / `Loading` / `SkeletonRows` / `EmptyState`.
- **Type and spacing**: Inter (self-hosted via `@fontsource-variable/inter`), Tailwind's 4 px grid
  used in 8 px steps, visible `focus-visible` rings, `prefers-reduced-motion` respected.
- **Layout**: `components/AppHeader.tsx` is the shared header (logo mark, nav with short labels on
  mobile, theme toggle). Every screen was checked at 1280×800 and 375×812 in both themes.
- **Checked with the `ui-ux-pro-max` design plugins** (`ui-ux-pro-max`, `design-system`,
  `ui-styling`). That pass found and fixed these gaps:
  - Components now use tokens only, with no raw palette classes (the danger button, the
    escalation dot).
  - Form-control borders meet WCAG 1.4.11 (3:1). Light `--input` is 3.4:1 and dark is 3.75:1.
  - The dark hover on primary buttons is violet-700, so its white text is 7.1:1.
  - Clickable elements show a pointer cursor again. Tailwind v4 dropped it from buttons.
  - Enter in the chat box does not send while an IME is composing (Japanese, Chinese, Korean).
  - The trace chips have larger targets.
  - Settings errors appear under their field, with `aria-invalid` and `aria-describedby`, and
    focus moves to the first field with an error.

```bash
npm run lint           # ESLint
npm run format         # Prettier (format:check in CI)
npm run typecheck      # tsc --noEmit (run after a build, which writes next-env.d.ts)
```

## Running it

```bash
cp .env.example .env.local   # optional: the defaults already point at localhost
npm install
npm run dev                  # http://localhost:3104
```

Production build:

```bash
npm run build
npm start                    # next start -p 3104
# or, using the standalone output directly (what Docker runs):
node .next/standalone/server.js   # set PORT=3104; copy .next/static and public alongside first
```

`next start` prints a warning when `output: 'standalone'` is set. The warning is harmless for local
use. The Docker image runs `server.js` instead.

Docker:

```bash
docker build -t supportpilot-web \
  --build-arg NEXT_PUBLIC_API_URL=http://localhost:8104 \
  --build-arg NEXT_PUBLIC_OIDC_ISSUER=http://localhost:8304/realms/supportpilot \
  --build-arg NEXT_PUBLIC_OIDC_CLIENT_ID=supportpilot-web .
docker run -p 3104:3104 supportpilot-web
```

## Environment variables

| Variable                     | Default                                     | Purpose                          |
| ---------------------------- | ------------------------------------------- | -------------------------------- |
| `NEXT_PUBLIC_API_URL`        | `http://localhost:8104`                     | SupportPilot backend base URL    |
| `NEXT_PUBLIC_OIDC_ISSUER`    | `http://localhost:8304/realms/supportpilot` | OIDC issuer (Keycloak realm URL) |
| `NEXT_PUBLIC_OIDC_CLIENT_ID` | `supportpilot-web`                          | Public OIDC client ID            |

`NEXT_PUBLIC_*` values are **inlined into the JavaScript bundle at build time**. To change them you
must rebuild the app; setting them on a running container does nothing. This is why the Dockerfile
takes them as `--build-arg`. All three URLs are called **from the browser**, so they must be
reachable from the user's machine. Docker-internal hostnames such as `http://api:8104` will not work.

## Project layout

```
app/
  page.tsx                 landing page
  chat/[tenant]/page.tsx   customer chat route (renders ChatWidget)
  console/page.tsx         staff console (renders ConsoleApp)
  console/callback/page.tsx  OIDC redirect target: code -> tokens
components/
  ui/                      design-system primitives (Button, Card, Alert, Tabs, ...)
  AppHeader.tsx            shared header; ThemeToggle.tsx  light / dark / system
  chat/                    ChatWidget, RichText (safe mini-markdown), TraceChips
  console/                 ConsoleApp shell, ConsoleContext (auth + data hook), one file per tab
lib/
  api.ts                   typed fetch wrappers + response types for every endpoint
  oidc.ts                  Authorization Code + PKCE client
  config.ts                env-var defaults
  format.ts                currency/date formatting
  utils.ts                 cn() class-name helper
```

## How the staff sign-in works

The console uses the **OAuth 2.0 Authorization Code flow with PKCE**. It is written by hand in
`lib/oidc.ts` with no auth library, so you can read the whole flow in one file.

1. **Discovery.** The app fetches `{ISSUER}/.well-known/openid-configuration` to find the
   `authorization_endpoint`, `token_endpoint` and `end_session_endpoint`. The URLs are never
   hard-coded.
2. **Login redirect.** `/console` finds no valid token, so it calls `login()`. This function:
   - Generates a random `code_verifier`.
   - Computes `code_challenge = base64url(SHA-256(verifier))` with WebCrypto.
   - Generates a random `state`.
   - Stores the verifier and the state in `sessionStorage`.
   - Redirects to the IdP with `response_type=code`, `client_id`,
     `redirect_uri={origin}/console/callback`, `scope=openid profile email`, `state`,
     `code_challenge` and `code_challenge_method=S256`.
3. **Callback.** The IdP redirects to `/console/callback?code=…&state=…`. The page then:
   - Checks that `state` matches the stored value (CSRF protection).
   - POSTs a form to `token_endpoint` with `grant_type=authorization_code`, `code`,
     `redirect_uri`, `client_id` and `code_verifier`.
   - Stores the `access_token`, the `id_token` and the expiry time.
   - Calls `router.replace('/console')`, so the one-time code does not stay in the browser
     history.
4. **API calls.** Every console request sends `Authorization: Bearer <access_token>`. The backend
   validates the token against the IdP's keys. The tenant and the roles come from the token, not
   from the browser.
5. **Expiry.** If the stored token has expired, or the API returns **401**, the app clears the
   session and starts login again. There is no refresh-token handling. Keycloak usually still has an
   SSO session, so the user goes through a quick redirect without typing a password.
6. **Logout.** The app clears `sessionStorage` and redirects to `end_session_endpoint` with
   `post_logout_redirect_uri={origin}/`, `id_token_hint` and `client_id`.

**Why PKCE?** A browser app cannot keep a client secret. PKCE replaces the secret with a one-time
proof that only this browser tab knows. If someone intercepts the authorization code, they cannot
exchange it for tokens without the verifier.

**Keycloak client setup:** a public client (`supportpilot-web`) with "Standard flow" enabled and
PKCE method S256. It needs these values:

- Valid redirect URI: `http://localhost:3104/console/callback`
- Post-logout redirect URI: `http://localhost:3104/*`
- Web origin: `http://localhost:3104`

The web origin setting enables CORS on the token endpoint.

### Token storage trade-off

Tokens are kept in `sessionStorage`. This storage is per tab and is cleared when the tab closes.
The downside is that any JavaScript running on this origin can read it, so an XSS bug would leak
the access token. **That is acceptable for a demo.** A production deployment would use a
**Backend-for-Frontend (BFF)**:

- A small server-side component performs the code exchange.
- It keeps the tokens on the server.
- It gives the browser only an `httpOnly`, `Secure`, `SameSite` session cookie, which scripts
  cannot read.
- It proxies API calls and attaches the bearer token on the server.

## Roles in the UI

- **agent**: can view approvals, conversations and handoffs.
- **supervisor**: can also approve or reject refunds and view the audit log.
- **admin**: can also view and edit tenant settings.

The UI hides controls that the user's roles do not allow. The backend still enforces the roles. If
the API returns 403 on a refund decision, the UI shows "You need the supervisor role…".

## Test hooks

These are stable `data-testid` attributes for end-to-end tests:

- Chat: `chat-input`, `chat-send`, `chat-message` (with a `data-role` attribute), `chat-loading`,
  `chat-suggestion`, `pending-confirmation`, `confirm-yes`, `confirm-no`, `escalated-notice`,
  `trace-tool`, `trace-guardrail`, `store-name`.
- Console: `approval-row`, `approve-{id}`, `reject-{id}`, `note-{id}`, `approval-filter`,
  `tab-{key}`, `conversation-row`, `handoff-row`, `audit-row`, `settings-*`, `logout`.
