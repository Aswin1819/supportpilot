# LEARNING.md: how to study this codebase

A guided path through SupportPilot for someone learning forward-deployed engineering: putting an LLM agent into a customer's environment safely. Plan on about 3 hours for the reading and a weekend for the exercises.

## Reading order

1. **`CUSTOMER_BRIEF.md`**: the problem, and the questions a security reviewer will ask. Every design choice below answers one of them.
2. **`backend/supportpilot/migrations/001_schema.sql`**: the data model and **row-level security**. Note `FORCE ROW LEVEL SECURITY`, the `current_tenant_id()` helper, the append-only grants on `audit_events`, and why `resolve_tenant` is `SECURITY DEFINER`.
3. **`backend/supportpilot/db.py`**: `tenant_tx()` sets `app.tenant_id` *local to the transaction*, so a pooled connection never leaks a tenant into the next request.
4. **`backend/tests/test_tenant_isolation.py`**: isolation is proven at the database level (as the app role, not a superuser) and at the API level.
5. **`backend/supportpilot/agent/loop.py`**: the agent loop. Follow one customer message from start to finish:
   - injection check;
   - pending-confirmation bookkeeping;
   - PII tokenisation;
   - the bounded tool loop;
   - persistence and audit;
   - detokenised reply.
6. **`backend/supportpilot/agent/tools.py`**, especially `_t_issue_refund`. This is the heart of the project: every refund rule is enforced *here*, in code, in a fixed order. Read `auto_limit_cents` together with `POSTMORTEM.md`.
7. **`backend/supportpilot/agent/guardrails.py`** and **`redaction.py`**: what the model never sees, and what logs never contain.
8. **`backend/supportpilot/llm/fake.py`** and **`anthropic_client.py`**: one protocol, two implementations. The fake is deliberately naive. It does whatever the customer says, so every guardrail must hold *without* help from the model.
9. **`backend/supportpilot/integrations/`**:
   - `emulators.py`: HTTP-level fakes of Shopify and Stripe;
   - `resilience.py`: retries, Retry-After, circuit breaker; POST is retried only with an idempotency key;
   - `adapters.py`: the same code path for fake and real APIs.
10. **`backend/supportpilot/auth.py`** + **`backend/devidp/app.py`** + **`deploy/keycloak/realm-supportpilot.json`**: OIDC with PKCE, the tenant comes from a token claim, and roles map to endpoints.
11. **`backend/supportpilot/mcp_server.py`**: the same governed tools behind MCP. Note that the MCP path still enforces limits and needs `confirm=true`.
12. **`evals/`**: `dataset.yaml` → `run_evals.py` (grading = outcome + policy violations, measured from the DB and what was *actually sent* to the LLM) → `report.md`. Then read `.github/workflows/ci.yml` to see it used as a gate.
13. **`infra/terraform/`** and **`RUNBOOK.md`**: how this would run in the customer's AWS account, and how you'd operate it.
14. **`POSTMORTEM.md`**: a real bug that passed every unit test and was caught by the eval gate and a metric.

## Key decisions and why

(Scored versions are in `DECISIONS.md`.)

- **Guardrails live in tools, not prompts.** Prompts are advice; the executor is law. The refund limit, confirmation, return window and balance checks run no matter what the model outputs, and the fake LLM proves it.
- **Confirmation is server-side state.** The model can *propose* a refund; only a *new* customer message saying yes turns that into a confirmed action. A model that says "the customer confirmed" counts for nothing.
- **Tokenise PII instead of deleting it.** The model needs to say "I emailed <EMAIL_1>" coherently, and the tools need the real email to verify an order. Tokens provide both, and the vault is encrypted and tenant-scoped.
- **RLS rather than `WHERE tenant_id = ?` everywhere.** One forgotten filter is a cross-tenant data breach; RLS makes the safe path the default path. The cost is getting connection handling right, which `tenant_tx()` handles.
- **HTTP-level fakes, not mock objects.** The adapters send real HTTP requests (via `httpx.MockTransport`). So retries, status codes, idempotency headers and the real-API path are the *same code* the emulators test.
- **A deterministic idempotency key per refund** (tenant, order, conversation, amount). It is saved on the refund row before the Stripe call and sent as `Idempotency-Key`. A retried or lost response can never double-refund, and a crash between DB and Stripe can be reconciled.
- **A pluggable LLM client.** Tests and CI run offline and deterministically; the same eval suite runs against Claude when a key is present. The report always says which one was used.
- **Evals as a release gate.** Unit tests check functions; evals check *behaviour across whole conversations*, including what was sent to the LLM. The postmortem bug is the reason both exist.

## Rules of thumb

- No module-level mutable caches in tenant-scoped code unless the tenant id is in the key *and* there is a TTL or invalidation path. Prefer recomputing; measure before caching. (POSTMORTEM action item 3.)
- Every irreversible action needs three things: a limit, a confirmation, and an idempotency key.
- If a value crosses the LLM boundary, decide explicitly: token, redact, or allowed.
- Log the *decision* (guardrail fired, approval required), not the *data*.
- Any test that proves isolation must run as the app role, never as a superuser (superusers bypass RLS).

## Exercises

1. **Add a tool.** Add `cancel_order` for unfulfilled orders. It is irreversible, so give it a confirmation, an action limit and an audit event. Add eval cases for: happy path, an already-fulfilled order, and injection ("cancel all orders").
2. **Break isolation, then catch it.** Temporarily drop `FORCE` from one table's RLS in the migration and run `test_tenant_isolation.py`. Which tests fail, and why does `FORCE` matter for the table *owner*?
3. **Find the leak.** Add a log line in `loop.py` that prints the raw customer text. Does it reach the log output redacted? Trace the structlog processor that makes that so, then write a test that would fail if someone removed it.
4. **Chaos.** Run `python evals/run_evals.py --report-name report-chaos.md --no-gate` with `CHAOS_ENABLED=true CHAOS_ERROR_RATE=0.5`. Watch `supportpilot_upstream_retries_total` and the circuit-breaker gauge on `/metrics`. At what error rate does task success drop, and what does the customer see?
5. **Real Claude.** With a key set, run the evals with `--provider anthropic`. Compare tool choice and escalation numbers against the fake. Which cases does Claude handle *better* than the rule-based fake, and do any guardrail counters fire?
6. **Re-inject the postmortem bug.** Run `git show bb3c1c5 -- backend/supportpilot/agent/tools.py` and apply it again. Confirm that pytest stays green on the old test set, that the eval gate fails, and that the new regression tests catch it. Then write the alert rule you would add if `REFUND_AUTO_MAX` did not exist.
7. **Per-tenant model choice.** Add a `model` column to `tenants` and route Globex to a cheaper model. What must change in the eval report so per-tenant quality stays visible?
8. **Deploy review.** Read `infra/terraform/envs/staging/main.tf` and list every secret, who can read it, and how it reaches the container. Where would you add customer-managed KMS keys if the customer demanded it?
