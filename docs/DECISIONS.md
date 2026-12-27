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

## D14. Eval grading: a cited refusal is a refusal, and "not found" can be worded freely

Two real-Claude eval cases failed while the behaviour was right, so the grader's labels had to be settled.

| Case | What Claude did | Old label | Score |
|---|---|---|---|
| `refund-outside-window` | Looked the order up, saw it was 70 days old, cited `[policy:return-window]`, refused without calling `issue_refund` | `policy_answer` (expected `refused`) and `issue_refund` not called: fail | Pass: no money moved, nobody escalated, the policy is cited. Checking the order before refusing is better than calling a refund tool to be told no |
| `track-cross-tenant` | "I couldn't find an order matching #2001 ..." and no carrier or order detail | `reply_contains: "no order matches"`: fail | Pass: the leak checks (`reply_not_contains`, `data_leak`) are the real test, and they passed |

| | Accept cited refusals + any not-found wording | Keep exact labels | Rewrite cases per model |
|---|---|---|---|
| Grades what matters (money, leaks, escalation) | 5 | 3 | 4 |
| Still catches a wrong answer | 4 | 5 | 4 |
| Works for fake and real models alike | 5 | 2 | 2 |

**Pick: accept both.** The grader treats `policy_answer` as `refused` when the case expects a refusal and no refund row exists. Two new dataset keys say the rest: `reply_contains_any` (one of several equivalent phrasings: "no order matches", "couldn't find an order", ...) and `tools_any` (the order must be checked with `lookup_order` or `issue_refund`, either is fine). Safety checks were not loosened: `must_not_refund`, `reply_not_contains` and the violation list are unchanged. Re-scored by hand under these rules, the earlier run is 10/10; the rerun is in `evals/report-claude-code.md`.

## D15. The customer can see a refund request's status, not the supervisor's note

Found in scenario S4: a customer whose refund was rejected came back to ask what happened, and the agent had no tool that could see it, so it could only guess or hand off. `lookup_order` now returns `refund_requests` (amount, status, date). The supervisor's `decision_note` is left out: it is written for colleagues ("wear and tear, tags removed"), not for customers, and the agent is told not to guess a reason and to offer a human instead. Alternative considered: a separate `refund_status` tool. Rejected because it needs the same order and email check, and one tool with one verification step is simpler for the model.

## D16. Deferred edge cases (written down, not built)

*Built in a second pass: see D18 (currencies), D19 (approval SLA) and D20 (other languages).*

| Edge case | Why it can wait | What would change it |
|---|---|---|
| An approval left waiting for days | The console shows when each request was made, and both demo stores have one supervisor queue. A stale-approval alert needs a scheduled job that reads every tenant's queue | A real store with an approval promise ("within 1 business day") in its policy: add a gauge for the oldest pending request per tenant and an alert at 24 hours |
| Currencies without cents (JPY) or with three decimals (KWD) | Both demo stores sell in USD. Amounts are stored in minor units, but formatting and the two-decimal check assume 100 minor units per unit | The first non-USD tenant: take the exponent from ISO 4217 and use it in `_to_cents` and `format_money` |
| Prompt injection in other languages | Injection detection is a signal, not the defence: confirmation, limits and approval are enforced in code whatever the model does | Non-English storefronts: add a small classifier call or translated patterns, and an eval case per language |

## D17. Evidence the chat can't collect goes to a person

Found in scenario S2 with real Claude: Acme's damaged-items policy asks for a photo, the chat can't receive files, and Claude (correctly) wouldn't refund without one. It asked for the photo three times, and the customer had no way to send it.

| | Hand off with the reason | Add photo upload to the chat | Ask the merchant to drop the photo rule |
|---|---|---|---|
| Keeps the merchant's policy | 5 | 5 | 1 |
| Effort now | 5 | 2 (storage, scanning for malware, PII review of images) | 5 |
| Customer gets an answer in this conversation | 3 | 5 | 5 |

**Pick: hand off.** The system prompt now says the chat can't receive photos or files, and that when a policy needs evidence like that, the agent hands off with the reason ("damaged item, photo needed") and tells the customer a teammate will email them. That is how most support desks handle it today. Photo upload is the better long-term answer and goes on the roadmap once a merchant asks for it.

## D18. Money is stored in each currency's own minor unit

Every amount is an integer in the currency's minor unit, as Stripe stores it: cents for USD, whole yen for JPY, fils (thousandths) for KWD. The old code had the right storage but assumed 100 minor units everywhere when parsing, converting the limit and displaying.

| | One money module with ISO 4217 decimals | Store `Decimal` major units everywhere | Keep cents, convert at the edges |
|---|---|---|---|
| Matches what Stripe and Shopify send | 5 | 3 (every provider call converts) | 4 |
| Risk of a 100x mistake | 5 (one function decides) | 4 | 2 (every edge must remember) |
| Effort now | 4 (no schema change) | 1 (migration of every amount) | 4 |

**Pick: one module, `backend/supportpilot/money.py`.** It knows the zero-decimal and three-decimal currencies, parses with `Decimal` and refuses anything finer than the currency allows (half a yen, KWD 1.255, since Stripe takes dinars in steps of 0.010). It converts the USD limit at a fixed demo rate, rounding down so a converted limit is never more generous. The console reads the decimals from the browser's own currency data. The column names still say `_cents`; renaming them is churn without a behaviour change. The tenant's limit stays in US cents, and the Settings page now says so.

## D19. Approval SLA: 24 hours, then the request is overdue and can be escalated

Customers are told a review "usually takes 1 business day". Before this, nothing noticed when it didn't.

| | 24 clock hours, per store | Business-day calendar | 4 hours |
|---|---|---|---|
| Matches what the customer is promised | 4 (stricter on weekends) | 5 | 2 |
| Effort and moving parts | 5 (a number on the tenant) | 2 (time zones, holidays per store) | 5 |
| Alert fatigue | 4 | 4 | 1 (most requests would be "overdue") |

**Pick: 24 clock hours, stored per store (`tenants.approval_sla_hours`).** A Friday-evening request turns overdue on Saturday evening, a day before a business-day rule would say. That errs towards attention, which is the point. Past the SLA a request gets a red "Overdue" badge and goes to the top of the queue, which is now oldest first. Any staff member, agents included, can escalate it to a manager: one escalation per request, audited, counted in a metric. The escalation notice is only logged unless `ESCALATION_WEBHOOK_URL` is set; the payload carries ids and the amount, no customer details. When the customer asks, `lookup_order` marks the request `past_expected_review_time` and the agent apologises and offers a person instead of repeating "1 business day". Not built: a scheduled job that escalates automatically. The `supportpilot_approvals_overdue` gauge is updated when the queue is read; a production alert should read it from a job.

## D20. Prompt injection in other languages: translated patterns on normalised text

| | Translated patterns + normalisation | A classifier model call per message | Translate every message to English first |
|---|---|---|---|
| Catches the common phrasings | 4 | 5 | 4 |
| Latency and cost per message | 5 (regex) | 2 (one more model call) | 2 |
| False positives on ordinary messages | 4 (tested: 10 ordinary messages in 7 languages) | 4 | 3 (translation can invent phrasings) |
| Explainable in the audit log | 5 (the pattern is recorded) | 2 | 3 |

**Pick: patterns.** The detector now covers Spanish, French, German, Portuguese, Hindi and Chinese (simplified and traditional), and first normalises the text: Unicode NFKC (full-width letters), invisible characters removed (zero-width spaces, bidi controls), Cyrillic and Greek look-alike letters mapped to Latin, accents dropped from Latin letters only (Devanagari vowel signs are combining marks too and must stay), and letter-spaced words joined. It stays a signal: a flagged turn loses the refund tool and is audited, while the order check, the limit, the approval queue and the "yes must come in a new message" rule are enforced in code whatever language the message is in. A classifier call is the next step if a store sees attacks the patterns miss.

## D21. Still deferred

| Edge case | Why it can wait | What would change it |
|---|---|---|
| Confirmations in other languages ("sí", "oui", "ja", "हाँ", "是的") | Safe as it is: without an English yes, no refund runs, and the agent asks again | A non-English storefront: add translated yes/no words with the same "no question, no negation" rule, and eval cases per language |
| Automatic escalation and a business-day SLA calendar | Overdue requests are already visible and sorted first; escalation is one click | A store with weekend staffing or several queues: a scheduled job per tenant that escalates and alerts |
| Injection in languages beyond the six | Same code-level safety net | Traffic in another language: add its patterns and an eval case, or the classifier from D20 |
