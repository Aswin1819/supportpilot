# SupportPilot

**An AI customer-support agent for e-commerce stores that issues small refunds on its own, sends larger ones to a human, and keeps every step on the record.** It is built the way an enterprise customer needs it deployed: multi-tenant with Postgres row-level security, SSO with roles, PII redaction before anything reaches the model, a human approval queue, an audit trail, an MCP server, Terraform for AWS, and an eval suite that gates CI.

![Customer chat: the agent checks the order and the warranty policy, then hands off to a person instead of refunding](docs/images/chat-handoff-light.png)

## The business problem

A mid-size online store answers the same tickets every day: _where is my order_, _can I return this_, _I want a refund_. Most are routine, but refunds move money, so stores either let agents (and bots) refund freely and leak margin, or route every refund to a person and leave customers waiting.

SupportPilot automates the routine part and keeps people in charge of the risky part:

- **Order status and tracking** after verifying the order number _and_ the email on it.
- **Policy answers with citations** to the store's own policy pages.
- **Refunds with rules enforced in code**, not in the prompt: return window, refundable balance, one refund per conversation, explicit customer confirmation, and a per-store limit. Above the limit, the refund waits in an **approval queue** for a supervisor.
- **Handoff to a person** when the customer asks, the case needs judgement, or a tool fails.
- **One deployment, many stores.** Each store's data is isolated in the database itself.

|                                                                                                                     |                                                                                                              |
| ------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| ![Supervisor approval queue](docs/images/console-approvals-light.png)                                               | ![Audit log, dark mode](docs/images/console-audit-dark.png)                                                  |
| Supervisor console: a $250 refund (above Acme's $100 limit) waiting for approval. The reason was written by Claude. | Audit log: the customer's message, each tool the agent ran, the supervisor's approval and the Stripe refund. |

## Architecture

```
 customer ─▶ web chat (Next.js :3104) ─▶ API (FastAPI :8104) ─▶ agent loop ─▶ Claude (Opus 5.6 / Sonnet 5.6) or offline fake
 staff ───▶ console (OIDC PKCE) ──────┘        │                  │
                                               │                  ├─ tools: lookup_order · track_shipment · search_policy
 MCP host ─▶ MCP server (:8204/mcp) ───────────┤                  │         issue_refund (limit/confirm/approval) · handoff_to_human
                                               ▼                  ▼
                                   Postgres 16 + RLS (:5504)   Shopify Admin API / Stripe  ← adapters (emulated locally, real via env)
                                   audit · approvals · vault     retries · Retry-After · idempotency keys · circuit breaker
 IdP: Keycloak (:8304) in compose │ Keycloak-compatible dev IdP without Docker │ customer's Okta/Entra in prod
```

- **Agent loop** (`backend/supportpilot/agent/`): Claude chooses tools; the executor enforces every rule and writes the audit trail. One database transaction per turn, so a turn's effects land together. If the model fails after a refund ran, the refund is kept and the customer gets a fallback reply.
- **Tenant isolation**: every tenant table has `FORCE ROW LEVEL SECURITY`; the app role can't bypass it, and each transaction sets `app.tenant_id`.
- **PII**: emails, phones, cards and addresses are replaced by tokens before the model sees them, and restored only in the customer's reply.
- **Integrations**: Shopify and Stripe adapters with retries, `Retry-After`, idempotency keys and a circuit breaker; HTTP-level emulators locally.
- **Infra**: Terraform for ECS Fargate, RDS, ALB + WAF, Secrets Manager, KMS and GitHub OIDC (`infra/terraform/`). Validated, never applied.

The [illustrated guide (PDF)](docs/guide/supportpilot-guide.pdf) walks through each part with diagrams.

## Quick start

### No Docker (verified on Windows)

```powershell
python -m venv .venv; .venv\Scripts\pip install -e "backend[dev,claude-code]"
.venv\Scripts\python scripts/dev.py          # Postgres 16 on :5504 (pgserver wheel), API :8104, MCP :8204, dev IdP :8304
cd web; npm install; npm run dev              # web on :3104
```

Open http://localhost:3104. `scripts/dev.py` runs a real Postgres 16 from the `pgserver` wheel (so RLS is real) and `backend/devidp`, a small IdP that serves Keycloak's URL layout from the same realm file. `python scripts/dev.py reset` starts over with fresh demo data.

Staff console users: `alice` (agent), `sam` (supervisor), `ada` (admin) at Acme, and `bob` (supervisor) at Globex. Their dev-only passwords are in `deploy/keycloak/realm-supportpilot.json`.

### With Docker

```powershell
docker compose up --build
```

Needs about 4 GB of free RAM (it includes Keycloak and Jaeger at http://localhost:16686). Compose uses `LLM_PROVIDER=fake` because containers have no Claude Code login; set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` to use Claude. Ports are published on 127.0.0.1 only.

### Tests, lint, evals, MCP

```powershell
cd backend; ..\.venv\Scripts\python -m pytest            # 167 tests; uses Postgres on :5504 if running, else starts a temporary one
..\.venv\Scripts\ruff check ..; ..\.venv\Scripts\ruff format --check ..
..\.venv\Scripts\python ..\evals\run_evals.py             # eval report -> evals/report.md (offline fake model)
..\.venv\Scripts\python ..\scripts\mcp_smoke.py           # MCP client against the running server
cd ..\web; npm run lint; npm run format:check; npm run build
```

### Which model runs the agent (`LLM_PROVIDER`)

| Value                   | What it uses                                                                                | Where                          |
| ----------------------- | ------------------------------------------------------------------------------------------- | ------------------------------ |
| `claude_code` (default) | Your own Claude Code login (Claude subscription), through the Claude Agent SDK. No API key. | Local runs                     |
| `anthropic`             | Messages API with `ANTHROPIC_API_KEY` (`claude-sonnet-5-6`)                                 | Deployments (set in Terraform) |
| `fake`                  | Offline rule-based model                                                                    | Tests, CI, docker compose      |

`claude_code` needs the `claude-code` extra and a signed-in `claude` CLI. Run `claude` once and sign in, or set `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`. Each model step is one single-turn Claude Code session. That session has no built-in tools (no Bash, Read, Write, Edit or WebFetch) and none of your settings, hooks, plugins or MCP servers; it only sees SupportPilot's five tools. Those tools still run in SupportPilot's own executor, so every refund limit and confirmation rule applies. The API key variable is blanked for the subprocess, and a session that reports an API key as its credential is stopped. The model is `CLAUDE_CODE_MODEL` (default `opus`, which is Claude Opus 5.6).

Real-model evals use your subscription, so keep them small. The runner stops after 50 model calls (`--max-llm-calls`):

```powershell
.venv\Scripts\python evals/run_evals.py --provider claude_code --subset real --report-name report-claude-code.md   # 10 cases
```

With an API key instead: `python evals/run_evals.py --provider anthropic`.

## Switching to real Shopify and Stripe

Set `SHOPIFY_SHOP_DOMAIN` + `SHOPIFY_ACCESS_TOKEN` (dev store custom app, `read_orders`, `read_fulfillments`) and `STRIPE_SECRET_KEY=sk_test_…`. The same adapter code then talks to the real APIs for the tenant `REAL_INTEGRATIONS_TENANT` (default `acme`); see `.env.example`. Orders link to Stripe through a `stripe_payment_intent` note attribute. Live Stripe keys are refused.

## Results

| What                                                         | Result                                                                                                                                                                                                                            | Where                                      |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------ |
| Offline eval gate (fake model, 42 conversations)             | 100% task success, 0% policy violations; same under injected 429/5xx chaos | `evals/report.md`, `evals/report-chaos.md` |
| Real Claude eval subset (Opus 5.6, 12 cases)                 | 12/12 passed (35 + 7 calls), **0 policy violations**, escalation accuracy 100%. Earlier runs: 5/10, then 8/10. The two label questions were settled in `docs/DECISIONS.md` D14. Multilingual cases (Spanish, Chinese, Hindi, disguised English, an ordinary Spanish question): 5/5 (16 calls) | `evals/report-claude-code.md` |
| End to end with real Claude, through the API and the browser | Order lookup with tracking link; $45 refund auto-issued after confirmation; $250 refund queued, approved in the console, executed; warranty case handed to a person; audit trail shows each step                                  | screenshots above                          |
| Eight real-world scenarios, end to end with real Claude      | Order tracking, a damaged item (handed to a person for the photo), a small refund paid at once, a large one approved in the console, another customer's or shop's order (nothing leaks), an angry customer (one ticket), a return outside the window, an injection attempt. All checks pass. Of 35 edge cases, 14 fixed (including yen and dinar amounts, a 24-hour approval SLA with escalation, and injection in six more languages), 1 deferred | `docs/scenarios.md`, `docs/edge-cases.md` |
| MCP server (official MCP client, Streamable HTTP)            | Lists 5 tools; refund preview runs every check; confirm=true queues above the limit                                                                                                                                               | `scripts/mcp_smoke.py`                     |
| Code review                                                  | A fresh reviewer found 17 issues (refund splitting across conversations, same-order races, idempotency-key reuse, rollback of a paid refund on model failure, deploy config gaps). All real ones are fixed, with regression tests | `backend/tests/test_review_fixes.py`       |

## Verified vs not verified

| Verified here                                                                                                          | How                                              |
| ---------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| 167 pytest tests: tenant isolation (DB and API), redaction, resilience, auth/PKCE, MCP, agent flows, review regressions, scenario edge cases, currencies, approval SLA, multilingual injection | `pytest` against real Postgres 16 |
| Every screen in light and dark mode, desktop (1280×800) and mobile (375×812)                                           | built-in browser against the dev stack           |
| Lint and format: ruff, ESLint, Prettier, `terraform fmt`; TypeScript; `next build`                                     | locally, and the same commands run in CI         |
| Terraform `validate`                                                                                                   | Terraform 1.17 locally; never planned or applied |

| Not verified on this machine                        | Why                                                                                                                                                          |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `docker compose up`, the Keycloak container, Jaeger | **Pending.** All images build. `up` was tried twice and the Docker Desktop VM crashed from memory pressure; the dev IdP covers the same OIDC flow until then |
| Real Shopify / Stripe                               | No accounts yet (adapters + emulators only)                                                                                                                  |
| AWS deploy                                          | By design: never applied                                                                                                                                     |

## Docs

- [`docs/guide/supportpilot-guide.pdf`](docs/guide/supportpilot-guide.pdf): the whole project in one illustrated guide (rebuild with `python docs/guide/build_guide.py`)
- [`docs/LEARNING.md`](docs/LEARNING.md): reading order, key ideas, exercises
- [`docs/scenarios.md`](docs/scenarios.md): eight real-world support-desk scenarios and how each ran end to end
- [`docs/edge-cases.md`](docs/edge-cases.md): 35 edge cases: expected, before, and the fix or decision
- [`docs/DECISIONS.md`](docs/DECISIONS.md): scored trade-offs (AWS vs GCP, RLS, fakes, evals, …)
- [`docs/CUSTOMER_BRIEF.md`](docs/CUSTOMER_BRIEF.md): what a merchant's CTO or CISO reads
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md): deploy, rollback, rotate keys, on-call checks
- [`docs/POSTMORTEM.md`](docs/POSTMORTEM.md): injected bug, detected by the eval gate and monitoring, fixed
- [`infra/terraform/README.md`](infra/terraform/README.md): AWS architecture, secrets flow, cost
- [`web/README.md`](web/README.md): frontend, design system and auth flow

## Layout

```
backend/supportpilot/   api.py · agent/{loop,tools,guardrails,policy_search}.py · integrations/{adapters,emulators,resilience}.py
                        llm/{base,anthropic_client,claude_code_client,fake}.py · redaction.py · auth.py · db.py · repo.py · mcp_server.py
                        migrations/001_schema.sql (RLS) · data/ (seed stores, policies, tenants)
backend/devidp/         Keycloak-compatible dev OIDC provider (no-Docker path only)
backend/tests/          pytest
web/                    Next.js customer chat + staff console (Tailwind, Radix, light/dark)
evals/                  dataset.yaml · run_evals.py · thresholds.yaml · report*.md · promptfooconfig.yaml
infra/terraform/        AWS: network, RDS, ECS, ALB/WAF, Secrets Manager, KMS, GitHub OIDC
deploy/                 Keycloak realm · monitoring alert rules
docs/                   guide (PDF) · decisions · runbook · postmortem · customer brief · screenshots
scripts/                dev.py (no-Docker stack) · mcp_smoke.py
.github/workflows/      CI: lint, tests, eval gate, web build, terraform validate, docker build
```

## License

[MIT](LICENSE)
