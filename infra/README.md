# SupportPilot infrastructure (Terraform, AWS)

> **Status: this code has never been applied.** It has only been checked with
> `terraform fmt`, `terraform init -backend=false` and `terraform validate`.
> No `plan` against a real account, no `apply`. Expect some first-apply fixes
> (see "Not yet verified" at the end).

This folder holds the infrastructure as code for SupportPilot: a multi-tenant AI
customer-support agent with these parts:

| Component | Runtime | Port |
|---|---|---|
| API (FastAPI, Python) | ECS Fargate | 8104 |
| MCP server (Shopify/Stripe tools) | ECS Fargate | 8204 |
| Web app (Next.js) | ECS Fargate | 3104 |
| Database | RDS PostgreSQL 16, row-level security per tenant | 5432 |

Users sign in through OIDC SSO against the *customer's* IdP (Okta, Entra ID, ...).
Keycloak is used only for local development.

---

## Why AWS (and not GCP)

Scores are 1 (weak) to 5 (strong) **for this product**, not in general.

| Criterion | AWS | GCP | Notes |
|---|---|---|---|
| Fit with target customers (e-commerce enterprises) | **5** | 3 | Most mid-market/enterprise Shopify-Plus/Stripe merchants already run on AWS. Their security reviews, VPC peering/PrivateLink and procurement (Marketplace) are easier there. |
| Secrets + key management maturity | **5** | 4 | Secrets Manager (native RDS rotation, per-secret IAM, CMK encryption) and KMS are well known to auditors. GCP Secret Manager + Cloud KMS are good but integrate less deeply with the DB. |
| Managed Postgres with RLS, PITR, Multi-AZ | **5** | 4 | RDS: managed master secret, force_ssl, Performance Insights. Cloud SQL is comparable, with fewer knobs. |
| Keeping Claude traffic in the customer's cloud | **4** | **4** | Claude is on Amazon Bedrock *and* on Vertex AI, so this is a tie. On AWS the switch is a task-role policy, with no new network path. |
| Simplicity of running containers | 3 | **5** | Cloud Run is simpler than ECS + ALB + target groups. This is GCP's biggest advantage. |
| Cost at staging scale | 3 | **4** | Cloud Run scales to zero; Fargate + NAT + ALB have a fixed floor (~$180+/month). |
| **Total** | **25** | 24 | |

**Decision: AWS.** The scores are close. The deciding factor is the customers:
enterprise e-commerce buyers mostly run on AWS and will review our KMS/Secrets
Manager/RDS posture. Bedrock also lets us offer "Claude traffic never leaves
your AWS region" later without changing the platform. We accept that ECS needs
more setup than Cloud Run.

---

## Architecture

```mermaid
flowchart LR
  user((Browser / widget)) -->|HTTPS 443| waf[WAFv2<br/>rate limit + AWS managed rules]
  agent((MCP client)) -->|HTTPS /mcp| waf
  waf --> alb[ALB<br/>public subnets<br/>80 -> 301 HTTPS]

  subgraph VPC [VPC 10.40.0.0/16, 2 AZs]
    alb -->|/v1/*  :8104| api[ECS api<br/>FastAPI]
    alb -->|/mcp*  :8204| mcp[ECS mcp<br/>MCP server]
    alb -->|default :3104| web[ECS web<br/>Next.js]
    alb -.->|/metrics -> 404| x[blocked]

    api -->|5432 TLS<br/>role supportpilot_app| rds[(RDS Postgres 16<br/>private subnets<br/>KMS CMK, RLS)]
    mcp -->|5432 TLS| rds
    migrate[ECS one-off<br/>migrate task] -->|5432 master user| rds

    api --> nat[NAT gateway]
    mcp --> nat
    web --> nat
  end

  nat -->|443| ext[Claude API<br/>Stripe / Shopify<br/>customer IdP]
  sm[Secrets Manager<br/>+ KMS] -.->|task secrets at start| api
  sm -.-> mcp
  sm -.-> migrate
  ecr[ECR<br/>immutable tags, scan on push] -.->|image pull| api
  gh[GitHub Actions] -->|OIDC, no keys| role[deploy role] --> ecr
  role -->|UpdateService / RunTask| api
```

ASCII summary of the network paths (also what the security groups enforce):

```
internet ──443/80──> ALB ──8104──> api ──5432──> RDS
                         ──8204──> mcp ──5432──> RDS
                         ──3104──> web
api/mcp/web ──443──> NAT ──> Claude, Stripe, Shopify, IdP, AWS APIs
RDS: no egress.  ALB: egress only to the 3 service ports.
```

---

## Layout

```
infra/
├── modules/
│   ├── network/       VPC, 2 public + 2 private subnets, IGW, NAT (single or per-AZ),
│   │                  S3 gateway endpoint, VPC flow logs, all security groups
│   ├── kms/           customer-managed KMS key + alias (optional CloudWatch Logs grant)
│   ├── ecr/           api/mcp/web repos: IMMUTABLE tags, scan-on-push, lifecycle policy
│   ├── database/      RDS Postgres 16: CMK encryption, RDS-managed master secret,
│   │                  rds.force_ssl=1 parameter group, backups, PI, deletion protection
│   ├── secrets/       5 app secrets (4 empty + APP_DB_PASSWORD), optional rotation
│   ├── alb/           ALB, HTTP->HTTPS redirect, HTTPS listener (TLS 1.2/1.3),
│   │                  target groups (/healthz), path/host rules, /metrics blocked
│   ├── waf/           WAFv2 web ACL: per-IP rate limit, Common + KnownBadInputs rule sets
│   ├── ecs_cluster/   Fargate cluster with Container Insights
│   ├── ecs_service/   task definition + execution role + task role + log group +
│   │                  service (circuit breaker + rollback) + optional CPU autoscaling
│   └── github_oidc/   GitHub OIDC provider + least-privilege deploy role
└── envs/
    └── staging/       root module: providers (default_tags), partial S3 backend,
                       variables, wiring, outputs, *.example files
```

To add `envs/production/`, copy `envs/staging/` and change the variables:
`single_nat_gateway = false`, `db_multi_az = true`, a bigger `db_instance_class`
and `api_autoscaling`, and ALB access logs. Use a separate AWS account if you can.

---

## Secrets flow

```
operator (once, out-of-band)                 Terraform
  aws secretsmanager put-secret-value   ┌─  creates empty secret containers (no version)
            │                           │   + APP_DB_PASSWORD via ephemeral password
            ▼                           ▼
   ┌──────────────────────────────────────────────┐
   │ Secrets Manager (encrypted with KMS data CMK)│
   └──────────────────────────────────────────────┘
            │  ECS agent, using the *execution role*
            │  (GetSecretValue on these ARNs only, kms:Decrypt via Secrets Manager only)
            ▼
   container env var (ANTHROPIC_API_KEY, DB_PASSWORD, ...) at task start
```

Rules:

1. **No secret values in code, tfvars or plan output.** `terraform.tfvars` holds
   only non-secret settings. Task definitions use `secrets[].valueFrom = <ARN>`,
   never plaintext `environment`.
2. **External secrets** (`ANTHROPIC_API_KEY`, `STRIPE_SECRET_KEY`,
   `SHOPIFY_ACCESS_TOKEN`, `PII_VAULT_KEY`) are created with **no version**, so
   Terraform never knows the value. Populate them after the first apply:
   ```sh
   # Load the value from your password manager into a variable first, so it
   # never goes into shell history.
   aws secretsmanager put-secret-value \
     --secret-id supportpilot-staging/ANTHROPIC_API_KEY \
     --secret-string "$ANTHROPIC_API_KEY"
   ```
   Until they are set, tasks fail to start. That is intended: it fails loudly
   and safely.
3. **`APP_DB_PASSWORD`** (JSON: engine/host/port/dbname/username/password) is
   generated by an `ephemeral "random_password"` and written through the
   write-only argument `secret_string_wo`, so **it is not stored in state**. To
   get a new password, bump `app_db_password_version` and re-run migrations.
   *If you change this to a classic `resource "random_password"`, the value
   will land in `terraform.tfstate` in plain text.*
4. **RDS master password** is generated and stored by RDS itself
   (`manage_master_user_password = true`). Only the `migrate` task definition
   references it. The api/mcp services connect as `supportpilot_app`, a role
   without superuser or BYPASSRLS, so RLS policies apply to them.
5. **State is still sensitive** (endpoints, ARNs, resource layout). The S3 state
   bucket must use SSE-KMS, versioning, Block Public Access, a TLS-only bucket
   policy and access limited to the operators' roles (see `envs/staging/backend.tf`).

### Rotation

* RDS master secret: RDS can rotate it (managed rotation, default every 7 days).
  Nothing to build.
* `APP_DB_PASSWORD`: the JSON matches the format of the AWS
  `SecretsManagerRDSPostgreSQLRotationSingleUser` Lambda. Deploy that Lambda
  (Serverless Application Repository) in the private subnets with a security
  group that may reach RDS, then set `db_rotation_lambda_arn` to turn on the
  `aws_secretsmanager_secret_rotation` schedule (default 30 days). Running
  tasks keep the old value until they restart, so pair rotation with a forced
  redeploy, or switch to the multi-user rotation strategy.
* Third-party keys (Anthropic, Stripe, Shopify): rotate in the vendor console,
  `put-secret-value`, then `aws ecs update-service --force-new-deployment`.
  `PII_VAULT_KEY` rotation needs an application-level re-encryption job. Record
  the procedure in the runbook before production.

---

## Deployments and rollback

* CI (GitHub Actions) assumes `github_deploy_role_arn` through OIDC. The trust
  policy accepts only `repo:<github_repo>:environment:<github_environment>`.
  There are no long-lived AWS keys.
* CI pushes `api|mcp|web:<git-sha>` (tags are immutable), runs the `migrate`
  task, registers new task definition revisions and calls `UpdateService`.
  Terraform ignores `task_definition` and `desired_count` on the services so it
  does not undo CI deploys or autoscaling.
* **Automatic rollback**: every service has the ECS deployment circuit breaker
  with `rollback = true`. If new tasks fail to start or fail `/healthz`, ECS
  goes back to the last steady revision. **Manual rollback**: redeploy the
  previous git SHA's image tag (it still exists because tags are immutable and
  the lifecycle policy keeps the last 30 images).

Run migrations by hand:

```sh
aws ecs run-task --cluster supportpilot-staging \
  --task-definition supportpilot-staging-migrate --launch-type FARGATE \
  --network-configuration 'awsvpcConfiguration={subnets=[<private_subnet_ids>],securityGroups=[<api_security_group_id>],assignPublicIp=DISABLED}'
```

### First-time bootstrap order (when someone does apply this)

1. Create the state bucket (and lock table if using DynamoDB) in a separate stack.
2. Issue/validate the ACM certificate for the staging hostname.
3. `terraform apply -target=module.ecr`, then push images tagged `bootstrap`
   (or set `image_tag`). Otherwise the services cannot pull an image and the
   circuit breaker will roll them back.
4. Full `terraform apply`. Then populate the four external secrets, run
   `migrate`, and `update-service --force-new-deployment`.
5. Point DNS for `public_base_url` at `alb_dns_name`.

---

## Rough monthly cost (staging, us-east-1, on-demand, low traffic)

| Item | Assumption | ~USD/month |
|---|---|---|
| NAT gateway | 1 gateway + ~50 GB processed | 35–45 |
| ALB | 1 ALB, a few LCUs | 20–25 |
| Fargate | api 0.5vCPU/1GB, web 0.5/1GB, mcp 0.25/0.5GB, 1 task each 24/7 | 45–60 |
| RDS | db.t4g.medium single-AZ, 20 GB gp3, PI 7-day (free tier) | 50–55 |
| Public IPv4 | ALB (2) + NAT EIP | 10–12 |
| WAF | 1 ACL + 3 rules + requests | 8–10 |
| CloudWatch | logs ingest, Container Insights, flow logs | 10–25 |
| KMS + Secrets Manager | 2 CMKs + 6 secrets | 4–5 |
| ECR | a few GB of images | 1–3 |
| **Total** | | **~$185–240** |

Not included: Claude API usage (usually the biggest cost, billed by Anthropic or
Bedrock per token), data transfer out, Route 53. Switching on
`db_multi_az` + per-AZ NAT for production adds about $85/month at the same
sizes.

---

## Validate locally (the only commands run so far)

From the `supportpilot/` folder:

```sh
terraform -chdir=infra fmt -recursive
terraform -chdir=infra/envs/staging init -backend=false
terraform -chdir=infra/envs/staging validate
```

`init -backend=false` downloads the `hashicorp/aws` and `hashicorp/random`
providers from the public registry and touches no AWS account.
Commit `.terraform.lock.hcl`. It was generated on Windows: it has the registry's
`zh:` checksums for all platforms but an `h1:` hash for windows_amd64 only. To
record `h1:` hashes for the CI platforms too, run
`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64 -platform=windows_amd64`
(not yet run).

---

## Not yet verified (needs a real plan/apply in a sandbox account)

* Never planned or applied. `validate` checks syntax, types and references, not
  AWS-side rules (e.g. quotas, which instance classes support Performance
  Insights, valid Fargate CPU/memory pairs per region, ACM certificate status).
* Write-only `secret_string_wo` + ephemeral `random_password` need Terraform
  ≥ 1.11. Older CI runners will fail.
* The app must actually serve `/healthz` on all three services, read
  `DB_PASSWORD` etc. from env, and the default `migrate_command` runs
  `python -m supportpilot.migrate` from the api image (it reads `DB_ADMIN_*` + `APP_DB_PASSWORD`).
* WAF `SizeRestrictions_BODY` is set to count-only. Check that the API enforces
  its own body limits.
* Egress is `443 -> 0.0.0.0/0` from the services. A domain allow-list (Network
  Firewall or an egress proxy) and VPC interface endpoints would tighten this.
* No ALB access logs, no alarms/dashboards, no Route 53 records, no backup
  vault/cross-region copies yet.
