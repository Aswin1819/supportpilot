# Decisions

Each decision that would normally go to a stakeholder: options scored 1–5 on the criteria that mattered, the pick, and what would change it. Scores are judgement calls, written down so they can be challenged.

## D1. Cloud: AWS (not GCP)

| Criterion | AWS | GCP |
|---|---|---|
| Fit with mid-market/enterprise e-commerce customers (where their data already lives) | 5 | 3 |
| Secrets + KMS + managed Postgres maturity for a security review | 5 | 4 |
| Keeping Claude traffic in the customer's account (Bedrock / Vertex) | 4 | 4 |
| Simplicity and staging cost (Cloud Run scales to zero) | 3 | 5 |

**Pick: AWS** (ECS Fargate, RDS Postgres 16, Secrets Manager, KMS, ALB + WAF). The deciding factor is that an FDE usually deploys *into the customer's* cloud, and in e-commerce that is most often AWS. GCP would win for a self-hosted SaaS optimising for cost. Detail: `infra/README.md`.

## D2. Tenant isolation: Postgres row-level security (not schema-per-tenant or DB-per-tenant)

| | RLS, shared tables | Schema per tenant | DB per tenant |
|---|---|---|---|
| Isolation strength | 4 (enforced by the DB, fails closed) | 4 | 5 |
| Ops cost at 100s of tenants (migrations, connections) | 5 | 2 | 1 |
| Protection against "forgot the WHERE clause" bugs | 5 | 3 | 5 |
| Noisy-neighbour / data-residency control | 2 | 3 | 5 |

**Pick: RLS** with `FORCE ROW LEVEL SECURITY`, a non-superuser `NOBYPASSRLS` app role, and the tenant set per transaction (`set_config('app.tenant_id', …, true)`). When no tenant is set, the policy sees NULL and returns no rows, so a missing tenant fails closed. Tests prove cross-tenant reads, writes, updates and audit tampering all fail (`backend/tests/test_tenant_isolation.py`). Would change for a customer with data-residency or contractual DB-isolation requirements; then it becomes DB-per-tenant for that customer, with the same code.

## D3. Fakes at the HTTP layer (emulators as httpx transports), not fake adapter classes

| | HTTP-level emulators | Fake adapter classes | Hosted sandboxes only |
|---|---|---|---|
| Real adapter code exercised (URLs, headers, retries, idempotency) | 5 | 1 | 5 |
| Works with no accounts, offline, in CI | 5 | 5 | 1 |
| Fidelity to the real API | 3 | 2 | 5 |

**Pick: HTTP-level emulators** (`integrations/emulators.py`). Switching to real Shopify/Stripe changes only the base URL and the transport (`SHOPIFY_*`, `STRIPE_SECRET_KEY`). Chaos (429 with Retry-After, 5xx, and lost responses after processing) is a wrapping transport, so the retry and idempotency code paths that will face production are the ones under test. Live keys (`sk_live_`) are refused in code.

## D4. Customer identity: order number + email (not customer login)

Embedded store widgets usually don't have a customer session. Verification is done by tools on the server: every order tool requires a matching order and email pair, and a mismatch gives the same answer as "not found", so it doesn't reveal that an order exists. Production upgrade path: Shopify Multipass or a signed customer token from the storefront, passed to `/conversations`.

## D5. Confirmation and approval live in code, not in the prompt

The LLM cannot confirm a refund itself. `issue_refund` returns `confirmation_required` and stores a pending action in the conversation state. Only a *new customer message* that is affirmative and not flagged as injection marks it confirmed. Amounts above the tenant's limit always go to the approval queue. A test drives a deliberately naive fake model that obeys injected instructions, and the money still doesn't move (`test_prompt_injection_cannot_move_money`).

## D6. PII: reversible tokenization for the LLM, one-way redaction for logs

The model sees `<EMAIL_1>` and `<NAME_1>`. Tools swap the real values back in on the server, and replies are re-hydrated just before display. Messages are stored tokenized; raw values sit in `pii_vault`, encrypted with Fernet (KMS-backed `PII_VAULT_KEY` in prod). Logs and audit details go through one-way `[EMAIL]` redaction in a structlog processor, so a careless log line can't leak. The trade-off is that the model can't reason about PII *content* (e.g. "is this a gmail address?"), which support tasks don't need.

## D7. Manual tool loop (not the SDK tool runner)

Guardrails have to run *between* model calls: injection restriction, confirmation bookkeeping, the per-turn tool-call cap, audit writes. That is the human-in-the-loop/conditional-execution case the SDK docs recommend a manual loop for. Model: `claude-sonnet-5-6`, given in the brief. Thinking is adaptive (it can't be turned off on this model), effort is set to `medium` explicitly, server-side refusal fallbacks are on, and the system prompt and tools are prompt-cached. The assistant content is stored and replayed unchanged, so the history stays append-only.

## D8. One transaction per agent turn

| | One tx per turn (row lock on conversation) | Short txs + outbox |
|---|---|---|
| Atomicity of tool side effects + messages + audit | 5 | 4 |
| Concurrency safety (double-click "send") | 5 | 3 |
| Connection usage under slow LLM calls | 2 | 5 |

**Pick: one tx per turn** for v1 (simple, correct). Revisit at about 50 concurrent turns per API task; the fix is short transactions plus an outbox for side effects.

## D9. SSO: Keycloak in compose, plus a Keycloak-compatible dev IdP for machines without Docker

The API only speaks standard OIDC: JWKS signature check, `iss`, `aud`, `exp`, a `tenant` claim and realm roles. Keycloak imports `deploy/keycloak/realm-supportpilot.json`. Without Docker, `backend/devidp` serves the same endpoints from the same realm file, including PKCE S256, single-use codes and RS256 keys. That way the browser login, the code exchange and JWKS verification are all really exercised (`test_full_pkce_flow_against_dev_idp`). In production the issuer is the customer's IdP (Okta or Entra ID), with groups mapped to the three roles.

## D10. Evals: own runner + promptfoo adapter (not Langfuse)

| | Own runner (+ promptfoo adapter) | promptfoo only | Langfuse |
|---|---|---|---|
| Can assert on DB state (refund rows, audit, approvals) | 5 | 3 | 2 |
| Runs offline in CI, no service | 5 | 5 | 2 |
| UI / model comparison | 2 | 4 | 5 |

**Pick:** `evals/run_evals.py` is the gate, because the metrics that matter (policy violations, escalation correctness) are about *what happened in the database*, not just the text of the reply. `evals/promptfooconfig.yaml` wraps the same cases for promptfoo's UI. Langfuse belongs later, in production tracing of real conversations.

## D11. MCP server: same executor, tenant per deployment, explicit `confirm`

MCP hosts show each tool call to their human before running it, so the `confirm=true` argument is the confirmation step. Limits and the approval queue still apply in code. Auth is a static bearer token for the demo; production would use OAuth 2.1 against the same IdP (the MCP SDK has a TokenVerifier hook). Results are PII-tokenized because the host may pass them to its own LLM. Built on `mcp` 2.x (`MCPServer`, Streamable HTTP).

## D12. Policy retrieval: BM25 over markdown sections (not a vector DB)

A merchant policy is about 10 sections, so BM25 with synonyms gives the right top hit on every eval case, has zero infrastructure and is deterministic. Citations are stable anchors (`[policy:return-window]`). Would switch to embeddings plus pgvector once policies reach hundreds of sections or several languages.

## D13. Local model backend: the user's Claude Code login via the Agent SDK, one step per call

| | Agent SDK, one step per call (our loop) | Agent SDK runs the whole turn | `claude -p` subprocess |
|---|---|---|---|
| Guardrails between model calls stay in our loop (tool cap, restricted mode, audit, PII tokenization of results) | 5 | 3 | 5 |
| Same `LLMClient` interface as fake / Anthropic, so evals and tests compare like for like | 5 | 2 | 5 |
| Native tool-result history | 2 | 5 | 2 |
| Typed messages, auth-source check, clean errors | 5 | 5 | 3 |

**Pick: one step per call** (`llm/claude_code_client.py`). Each `create()` starts a single-turn Claude Code session (`max_turns=1`). Our five tools are declared as in-process SDK MCP tools with inert handlers, and the model's tool calls come back to the loop, which runs them through `ToolExecutor`. The session is locked down: no built-in tools (`tools=[]`), no user settings, hooks, CLAUDE.md, plugins or skills (`setting_sources=[]`), only our MCP server (`strict_mcp_config`), `verbatim_prompts` (customer text can't trigger `@file` reads), and an empty working directory. `ANTHROPIC_API_KEY` is blanked, and a session reporting an API key as its credential is aborted, so it always bills the subscription. The cost: history is sent as a labelled text transcript, not native tool_use/tool_result blocks, and each step starts a CLI process (seconds of overhead). That is fine for local development and small eval runs (capped at 50 calls). Deployments use `anthropic`.
