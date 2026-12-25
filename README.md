# SupportPilot

An AI customer-support agent for e-commerce merchants, **deployed the way an enterprise customer needs it**: multi-tenant with Postgres row-level security, OIDC SSO with roles, PII redaction before anything reaches the LLM, refunds gated by limits, confirmation and a human approval queue, a full audit trail, resilience against flaky third-party APIs, an MCP server, Terraform for AWS, a runbook, a postmortem, and an eval suite that gates CI.

```
 customer ─▶ web chat (Next.js :3104) ─▶ API (FastAPI :8104) ─▶ agent loop ─▶ Claude (claude-sonnet-5-6) / offline fake
 staff ───▶ console (OIDC PKCE) ──────┘        │                  │
                                               │                  ├─ tools: lookup_order · track_shipment · search_policy
 MCP host ─▶ MCP server (:8204/mcp) ───────────┤                  │         issue_refund (limit/confirm/approval) · handoff_to_human
                                               ▼                  ▼
                                   Postgres 16 + RLS (:5504)   Shopify Admin API / Stripe  ← adapters (emulated locally, real via env)
                                   audit · approvals · vault     retries · Retry-After · idempotency keys · circuit breaker
 IdP: Keycloak (:8304) in compose │ Keycloak-compatible dev IdP without Docker │ customer's Okta/Entra in prod
```

## What it does

- **Order lookup and tracking.** The customer gives an order number and email; tools verify the pair on the server. A mismatch gives the same answer as "not found", so the agent never confirms that an order exists.
- **Policy Q&A with citations** (`[policy:return-window]`), using BM25 over the merchant's policy markdown.
- **Refunds:**
  - the customer must explicitly confirm, in a new message;
  - amounts at or under the tenant's limit (Acme $100, Globex $50) are issued automatically through Stripe, with an idempotency key;
  - amounts above the limit go to the **approval queue**, where a supervisor approves or rejects in the console;
  - also enforced: the return window, the refundable balance, and one refund per conversation.
- **Human handoff** when the customer asks for one, mentions legal action or a chargeback, or a tool fails.
- **Guardrails in code, not just in the prompt:**
  - prompt-injection detection takes refund tools away for that turn;
  - the model can't confirm on the customer's behalf;
  - tool calls are capped per turn;
  - every step is written to an append-only audit log.

## Quick start

### With Docker
```powershell
docker compose up --build
```
Docker Desktop needs roughly 4 GB of free RAM for this stack, which includes Keycloak. Compose uses `LLM_PROVIDER=fake` because containers have no Claude Code login. Set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` there to use Claude.
Then open http://localhost:3104. Staff console users come from the Keycloak realm: `alice` (agent), `sam` (supervisor), `ada` (admin) at Acme, and `bob` (supervisor) at Globex. Passwords are in `deploy/keycloak/realm-supportpilot.json`; they are dev-only test values. Traces are at http://localhost:16686.

### No-Docker path (verified on Windows)
```powershell
python -m venv .venv; .venv\Scripts\pip install -e "backend[dev,claude-code]"
.venv\Scripts\python scripts/dev.py          # Postgres 16 on :5504 (pgserver wheel), API :8104, MCP :8204, dev IdP :8304
cd web; npm install; npm run dev              # web on :3104
```
`scripts/dev.py` runs a real Postgres 16 from the `pgserver` wheel, so RLS is real. It also runs `backend/devidp`, a small IdP that serves Keycloak's URL layout from the same realm file. The SSO flow (Authorization Code + PKCE, RS256, JWKS) is therefore the same one the API would see with Keycloak.

### Tests, evals, MCP
```powershell
cd backend; ..\.venv\Scripts\python -m pytest            # 66 tests (needs Postgres: uses :5504 if running, else starts a temp one)
..\.venv\Scripts\python ..\evals\run_evals.py             # eval report -> evals/report.md (offline fake LLM by default)
..\.venv\Scripts\python ..\scripts\mcp_smoke.py           # MCP client against the running server
```
### Which model runs the agent (`LLM_PROVIDER`)

| Value | What it uses | Where |
|---|---|---|
| `claude_code` (default) | Your own Claude Code login (Claude subscription), through the Claude Agent SDK. No API key. | Local runs |
| `anthropic` | Messages API with `ANTHROPIC_API_KEY` (`claude-sonnet-5-6`) | Deployments (set in Terraform) |
| `fake` | Offline rule-based model | Tests, CI, docker compose |

`claude_code` needs the `claude-code` extra and a signed-in `claude` CLI. Run `claude` once and sign in, or set `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`. Each model step is one single-turn Claude Code session. That session has no built-in tools (no Bash, Read, Write, Edit or WebFetch) and none of your settings, hooks, plugins or MCP servers; it only sees SupportPilot's five tools. Those tools still run in SupportPilot's own executor, so every refund limit and confirmation rule applies. The API key variable is blanked for the subprocess, and a session that reports an API key as its credential is stopped. The model is `CLAUDE_CODE_MODEL` (default `opus`, which is Claude Opus 5.6).

Real-model evals use your subscription, so keep them small. The runner stops after 50 model calls (`--max-llm-calls`):
```powershell
.venv\Scripts\python evals/run_evals.py --provider claude_code --subset real --report-name report-claude-code.md   # 10 cases
```
With an API key instead: `python evals/run_evals.py --provider anthropic`.

## Switching to real Shopify and Stripe

Set `SHOPIFY_SHOP_DOMAIN` + `SHOPIFY_ACCESS_TOKEN` (dev store custom app, `read_orders`, `read_fulfillments`) and `STRIPE_SECRET_KEY=sk_test_…`. The same adapter code then talks to the real APIs for the tenant `REAL_INTEGRATIONS_TENANT` (default `acme`); see `.env.example`. Orders link to Stripe through a `stripe_payment_intent` note attribute. Live Stripe keys are refused.

## Verified vs not verified

| Verified here | How |
|---|---|
| 55 pytest tests: tenant isolation (DB and API), redaction, resilience, auth/PKCE, MCP, flows, regressions | `pytest` against real Postgres 16 |
| Chat → refund → approval queue → supervisor approve, in a browser | built-in browser on :3104 with dev IdP SSO |
| MCP server over Streamable HTTP with the official MCP client | `scripts/mcp_smoke.py`, 401 without token |
| Evals: 34 conversations, 100% task success, 0% violations (fake LLM); same under chaos; promptfoo 34/34 | `evals/report.md`, `evals/report-chaos.md` |
| Real Claude (Opus 5.6, user's Claude Code login): 10-case subset 5/10, **0 policy violations**; browser chat → $109 refund → confirmation → approval queue → supervisor approve → executed | `evals/report-claude-code.md` explains the failures: Claude asks for the refund reason first, and the two-turn scripts end before it can act |
| Terraform `fmt` + `validate` | Terraform 1.17 locally; never planned or applied |

| Not verified on this machine | Why |
|---|---|
| `docker compose up`, Keycloak container, Jaeger | **Pending.** All four images build (`docker compose build`). `up` was tried twice on 2026-12-25, and both times the Docker Desktop VM crashed from memory pressure on this 13.7 GB RAM machine, with seven projects open. The user then stopped Docker. Until a check passes, the dev IdP covers the same OIDC flow |
| Real Shopify / Stripe | No accounts yet (adapters + emulators only) |
| AWS deploy | By design: never applied |

## Docs

- [`docs/guide/supportpilot-guide.pdf`](docs/guide/supportpilot-guide.pdf): the whole project in one illustrated guide (rebuild with `python docs/guide/build_guide.py`)
- [`docs/LEARNING.md`](docs/LEARNING.md): reading order, key ideas, exercises
- [`docs/DECISIONS.md`](docs/DECISIONS.md): scored trade-offs (AWS vs GCP, RLS, fakes, evals, …)
- [`docs/CUSTOMER_BRIEF.md`](docs/CUSTOMER_BRIEF.md): what a merchant's CTO or CISO reads
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md): deploy, rollback, rotate keys, on-call checks
- [`docs/POSTMORTEM.md`](docs/POSTMORTEM.md): injected bug, detected by the eval gate and monitoring, fixed
- [`infra/terraform/README.md`](infra/terraform/README.md): AWS architecture, secrets flow, cost
- [`web/README.md`](web/README.md): frontend and auth flow

## Layout

```
backend/supportpilot/   api.py · agent/{loop,tools,guardrails,policy_search}.py · integrations/{adapters,emulators,resilience}.py
                        llm/{base,anthropic_client,fake}.py · redaction.py · auth.py · db.py · repo.py · mcp_server.py
                        migrations/001_schema.sql (RLS) · data/ (seed stores, policies, tenants)
backend/devidp/         Keycloak-compatible dev OIDC provider (no-Docker path only)
backend/tests/          pytest
web/                    Next.js customer chat + staff console
evals/                  dataset.yaml · run_evals.py · thresholds.yaml · report*.md · promptfooconfig.yaml
infra/                  Terraform (AWS): network, RDS, ECS, ALB/WAF, Secrets Manager, KMS, GitHub OIDC
deploy/                 keycloak realm · monitoring alert rules
scripts/                dev.py (no-Docker stack) · mcp_smoke.py
```
