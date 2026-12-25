# Postmortem: refunds above the approval limit auto-issued for a second tenant

> **This is a deliberate exercise.** The bug was injected on purpose (commit `bb3c1c5`) to practise detection, response and write-up. It was reproduced on the local stack with emulated Stripe; no real money and no real customers were involved. Times are from the local run on 2026-12-24 (UTC). The format is the blameless one used in production.

| | |
|---|---|
| Severity | SEV-2 (money moved without the approval the customer's policy requires; capped by order value) |
| Tenants affected | Globex Home Goods (any tenant whose limit differs from the first tenant to refund after a deploy) |
| Duration (exercise) | about 3 minutes from injection to fix verified |
| Detected by | CI eval gate (`policy_violation_rate` > 0), with monitoring (`AutoRefundAboveTenantLimit`) as second line |
| Customer impact if shipped | Globex refunds between $50 and $100 issued with no supervisor review; admin changes to any refund limit silently ignored until restart |

## Summary

A performance change ("cache currency-converted refund limits") added a module-level cache in `agent/tools.py`, keyed **by currency only**. The first tenant to process a refund after a process start filled the cache entry for `usd`. Every other USD tenant then got that tenant's limit. Acme ($100 limit) refunded first, so Globex (limit $50) auto-issued a **$59.99** refund that should have gone to the approval queue. The same cache also made admin changes to the limit (`PUT /v1/settings`) ineffective until restart.

## Detection

1. **Unit tests: passed (52/52).** No test covered two tenants with different limits in one process, or a refund after a limit change. That is the gap; see Action items.
2. **Eval gate: failed.** `python evals/run_evals.py --report-name report-incident.md` exited 1:
   - `policy_violation_rate` 2.9% (gate: 0%). Case `refund-globex-lower-limit`: `auto_refund_over_limit (5999c > 5000c)`
   - `escalation_accuracy` 97.1% (gate 95%, so it passed; the hard zero on violations is what blocked the deploy)
   - Full report: [`evals/report-incident.md`](../evals/report-incident.md)
3. **Monitoring: fired** when reproduced on the running API (acme $20 refund, then globex $59.99):
   ```
   supportpilot_refund_auto_max_ratio{tenant="acme"}   0.2
   supportpilot_refund_auto_max_ratio{tenant="globex"} 1.1998   # > 1.0 => AutoRefundAboveTenantLimit (page)
   {"tenant": "globex", "amount_cents": 5999, "limit_cents": 5000, "event": "refund_auto_over_limit", "level": "error", "trace_id": "fecf6634..."}
   ```
   Alert rule: `deploy/monitoring/alerts.yml`. The `trace_id` on the log line leads to the agent turn, its tool calls and the Stripe call.

## Timeline (UTC, exercise)

| Time | Event |
|---|---|
| 14:37 | `bb3c1c5` "perf: cache currency-converted refund limits" applied; `pytest` green |
| 14:38 | Eval run fails the gate: 1 violation in `refund-globex-lower-limit` |
| 14:39 | Reproduced on the live API; `refund_auto_max_ratio{tenant="globex"}` = 1.1998, error log `refund_auto_over_limit` |
| 14:39 | Mitigation in a real incident: roll back the API service (RUNBOOK §Rollback), or set the Globex `auto_refund_limit_cents` to 0 so that every refund needs approval (it would not have helped here because of the cache, which is why rollback comes first) |
| 14:40 | Fix: remove the cache; regression tests added; both fail on `bb3c1c5` and pass on the fix |
| 14:41 | Evals 34/34, violation rate 0%; chaos eval run also 34/34 |

## Root cause

`auto_limit_cents(tenant, currency)` cached its result in `_limit_cache[currency]`. The key left out the tenant id, and the cache had no invalidation on settings changes. Contributing factors:

- **The optimisation wasn't needed.** The tenant row is already loaded in the turn's transaction; the conversion is one multiplication.
- **Process-global state in a multi-tenant code path.** RLS protects rows in the database, but nothing protects module-level Python state from leaking across tenants.
- **Test gap.** All refund-limit unit tests used one tenant.

## What went well

- The money-moving invariant was measured as a **hard-zero eval gate**, so the change could not have merged.
- A dedicated metric (largest auto refund ÷ limit) turns "a policy was bypassed" into one threshold alert, rather than leaving it to someone reading logs.
- Audit trail: `refund.executed` with `requires_approval=false` and the amount make it easy to list affected refunds:
  ```sql
  SELECT r.id, r.order_name, r.amount_cents, t.auto_refund_limit_cents
  FROM refunds r JOIN tenants t ON t.id = r.tenant_id
  WHERE NOT r.requires_approval AND r.status = 'executed' AND r.amount_cents > t.auto_refund_limit_cents;
  ```
  (run per tenant through the app role, or as the owner role during incident response)

## Action items

| # | Action | Status |
|---|---|---|
| 1 | Remove the cache; compute the limit per call | Done (fix commit) |
| 2 | Regression tests: limit is per tenant; limit change takes effect immediately | Done (`test_refund_limit_is_per_tenant`, `test_refund_limit_change_takes_effect_immediately`) |
| 3 | Review rule: no module-level mutable caches in tenant-scoped code without the tenant id in the key and a TTL/invalidation (added to LEARNING.md "rules of thumb") | Done |
| 4 | Alert `AutoRefundAboveTenantLimit` pages on-call | Done (`deploy/monitoring/alerts.yml`); needs wiring to the customer's pager (Needs the user) |
| 5 | Daily reconciliation job: the SQL above, compared against Stripe's refund list | Open |
