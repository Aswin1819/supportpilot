# SupportPilot runbook

Audience: the on-call engineer for a customer deployment (AWS, `infra/terraform/`). Commands assume the staging names from `infra/terraform/envs/staging`; substitute the environment. **None of this has been run against a real AWS account.** The Terraform has only been `validate`d.

## Service map

| Component | Where | Health | Notes |
|---|---|---|---|
| api (FastAPI, :8104) | ECS service `supportpilot-staging-api` | `GET /healthz` (liveness), `GET /readyz` (DB + LLM client) | Autoscaled on CPU |
| mcp (:8204, `/mcp`) | ECS service `…-mcp` | `GET /healthz` | Bearer token or OAuth required |
| web (Next.js, :3104) | ECS service `…-web` | `GET /` | Static + client OIDC |
| Postgres 16 | RDS, private subnets, KMS, `rds.force_ssl=1` | RDS console / `pg_isready` | App connects as `supportpilot_app` (RLS enforced) |
| Secrets | Secrets Manager: `ANTHROPIC_API_KEY`, `STRIPE_SECRET_KEY`, `SHOPIFY_ACCESS_TOKEN`, `PII_VAULT_KEY`, `APP_DB_PASSWORD` | | Injected into tasks as env vars at start |
| IdP | Customer's (Okta / Entra ID) | issuer `/.well-known/openid-configuration` | Keycloak is local dev only |
| Third parties | Shopify Admin API, Stripe, Anthropic | `supportpilot_circuit_open{service}` | Retries + breaker built in |

## Deploy

1. A PR merges to `main` and CI is green: lint, pytest (tenant isolation, redaction, resilience, auth), the **eval gate**, web build, `terraform validate`.
2. The deploy workflow (manually approved GitHub environment `staging`/`prod`) assumes the GitHub OIDC role. No long-lived AWS keys.
3. Build and push images with immutable tags (`git sha`) to ECR: `api`, `mcp`, `web`.
4. **Migrate first:** run the one-off `migrate` task (`python -m supportpilot.migrate`). Migrations are additive (expand → deploy → contract), so the running version keeps working.
   ```bash
   aws ecs run-task --cluster supportpilot-staging --task-definition supportpilot-staging-migrate \
     --launch-type FARGATE --network-configuration 'awsvpcConfiguration={subnets=[<private>],securityGroups=[<api-sg>]}'
   ```
5. Register new task definitions with the new image tag and `aws ecs update-service --force-new-deployment`. ECS does a rolling deploy; the **deployment circuit breaker rolls back automatically** if new tasks fail health checks.
6. Verify: `/readyz` 200; `supportpilot_agent_turns_total` is increasing; no `AutoRefundAboveTenantLimit` / `UpstreamCircuitOpen` alerts; one synthetic chat (tracking question on a test order) passes.

## Rollback

- **App:** point the service back at the previous task definition revision:
  ```bash
  aws ecs update-service --cluster supportpilot-staging --service supportpilot-staging-api \
    --task-definition supportpilot-staging-api:<previous-revision>
  ```
  Same for `mcp` / `web`. Expect about 2–5 minutes. Because migrations are expand-only, the old code runs on the new schema.
- **Kill switch for money movement** (no deploy needed): an admin sets the tenant's `auto_refund_limit_cents` to `0` in Console → Settings (or `PUT /v1/settings`). Every refund then goes to the approval queue. Customers can still track orders and ask policy questions.
- **LLM kill switch:** set `LLM_PROVIDER=fake` on the api service and redeploy. The deterministic agent handles tracking, policy and refunds with the same guardrails, but less fluently. Use it during an Anthropic outage or a model-behaviour incident.
- **Database:** RDS point-in-time restore to a new instance, then repoint `DB_HOST`. Last resort: refunds already issued at Stripe are *not* undone by a DB restore. Reconcile with the query in POSTMORTEM.md.

## Rotate keys and secrets

General pattern: write a new version in Secrets Manager → force a new deployment (tasks read secrets at start) → verify → revoke the old secret at the provider.

| Secret | Rotate | Revoke old |
|---|---|---|
| `ANTHROPIC_API_KEY` | Create a new key in the Anthropic Console; `aws secretsmanager put-secret-value --secret-id …/ANTHROPIC_API_KEY --secret-string <new>`; force new deployment | Delete the old key in the Console once `supportpilot_llm_latency_seconds_count` keeps increasing |
| `STRIPE_SECRET_KEY` | Stripe dashboard → roll key (Stripe keeps the old one valid for a grace period you choose); put the new value; redeploy | Let the grace period expire |
| `SHOPIFY_ACCESS_TOKEN` | Reinstall or rotate the custom app's Admin API token; put; redeploy | Uninstall the old token |
| `APP_DB_PASSWORD` | `ALTER ROLE supportpilot_app PASSWORD '<new>'` via the migrate task (or the RDS rotation Lambda if enabled); put; redeploy | Automatic |
| RDS master | Managed by RDS (`manage_master_user_password`); rotate in the console | Automatic |
| `PII_VAULT_KEY` | **Re-encryption needed.** Deploy with a `MultiFernet([new, old])` (decrypt old, encrypt new), run a re-encrypt job over `pii_vault`, then remove the old key | After re-encryption |
| `MCP_BEARER_TOKEN` | Issue a new token to MCP clients, deploy with it, then retire the old one | |
| OIDC signing keys | Owned by the customer's IdP. The API fetches the JWKS and caches it for 5 minutes, so rotation needs no action | |

## On-call checks (daily or at the start of a shift)

1. **Money:** `AutoRefundAboveTenantLimit` silent; approval queue age (`GET /v1/approvals?status=pending`, oldest < 1 business day); `supportpilot_refunds_total{path="failed"}` flat.
2. **Third parties:** `supportpilot_circuit_open` all 0; `rate(supportpilot_upstream_retries_total[1h])` near baseline; Stripe and Shopify status pages.
3. **Agent quality:** escalation rate (`EscalationRateHigh`), `tool_limit` outcomes, `prompt_injection` guardrail spikes; skim 5 random conversations in Console → Conversations (they are PII-redacted).
4. **LLM:** p95 of `supportpilot_llm_latency_seconds`; token spend vs budget (`supportpilot_llm_tokens_total`); cache read share.
5. **Security:** CloudWatch for 401/403 spikes on `/v1/*`; WAF blocked-request trend; no plaintext PII in a sample of logs (`grep -E '@|\+1[0-9]{10}'` should only show `[EMAIL]` / `[PHONE]`).

## Alerts → first response

### Money-movement alerts
`AutoRefundAboveTenantLimit` (page): 1) set the affected tenant's limit to 0 (kill switch above); 2) roll back the last deploy; 3) list affected refunds with the SQL in POSTMORTEM.md; 4) tell the customer's support lead, who decides on customer outreach. Do **not** reverse refunds unilaterally.

### Third-party outage
`UpstreamCircuitOpen{service="stripe"|"shopify"}`: the agent already fails fast and offers a human handoff. Check the provider's status page. If the outage is long, post a banner via the web app config and watch the handoff queue grow. Nothing to restart: the breaker half-opens every 30 s.

### LLM outage or bad behaviour
Errors in `llm` spans or an eval regression on the real model: switch to `LLM_PROVIDER=fake` (above), open an incident, and run `python evals/run_evals.py --provider anthropic` against staging before switching back.

Locally (`LLM_PROVIDER=claude_code`), the chat API returns 503 "The assistant is unavailable" with the cause when the Claude Code login has expired or the call budget (`CLAUDE_CODE_MAX_CALLS`) is used up. Fix: run `claude` and sign in again, or set `CLAUDE_CODE_OAUTH_TOKEN`; then restart the API. A step takes 10–40 s, because each one starts a CLI process. That is expected locally and is the reason deployments use `anthropic`.

### Elevated 5xx on api
Check `/readyz` (DB?), RDS connections (each in-flight turn holds one pooled connection, see DECISIONS D8), recent deploys. Scale out: `aws ecs update-service --desired-count N`.

## Local equivalents

- Start: `python scripts/dev.py` (Postgres :5504, API :8104, MCP :8204, IdP :8304) + `cd web && npm run dev`
- Logs: `.data/logs/*.log` (JSON, redacted). Metrics: `curl localhost:8104/metrics`
- MCP check: `python scripts/mcp_smoke.py`
- Model: `LLM_PROVIDER=claude_code` (default, your Claude login) or `fake` (offline). Small real eval: `python evals/run_evals.py --provider claude_code --subset real`
- Docker: `docker compose up --build`. Needs about 4 GB of free RAM; not yet verified on this machine (see README).
