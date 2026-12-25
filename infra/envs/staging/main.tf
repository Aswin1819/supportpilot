# SupportPilot staging environment: wires the modules together.
# Read top to bottom: keys -> network -> registry -> data -> secrets -> edge -> compute -> CI.

locals {
  name = "${var.project}-${var.environment}" # supportpilot-staging

  ports = {
    api = 8104
    mcp = 8204
    web = 3104
  }

  app_db_username = "supportpilot_app"

  # Non-secret settings shared by the backend services.
  common_env = {
    ENVIRONMENT        = var.environment # enables the production-safety checks at startup
    LOG_LEVEL          = "info"
    EXPOSE_AGENT_TRACE = "false" # don't show tool inputs and guardrail details to customers
  }

  oidc_env = {
    OIDC_ISSUER_URL = var.oidc_issuer_url
    OIDC_AUDIENCE   = var.oidc_audience
  }

  # Connection settings for the RLS-bound app role. The password comes from
  # Secrets Manager (see `secrets` below), never from here.
  db_env = {
    DB_HOST        = module.database.address
    DB_PORT        = tostring(module.database.port)
    DB_NAME        = module.database.db_name
    DB_USER        = local.app_db_username
    DB_SSLMODE     = "verify-full" # TLS plus hostname check against the RDS CA bundle
    DB_SSLROOTCERT = "/etc/ssl/certs/rds-global-bundle.pem"
  }

  secret_arns = module.secrets.secret_arns
}

# ---------------------------------------------------------------- KMS
# Two keys keep the blast radius small: the logs key can be used by the CloudWatch
# service principal, while the data key (DB, secrets) cannot. Production could
# split further (one key per secret class).

module "kms_data" {
  source      = "../../modules/kms"
  name        = "${local.name}-data"
  description = "SupportPilot ${var.environment}: RDS storage, Performance Insights, Secrets Manager"
}

module "kms_logs" {
  source                = "../../modules/kms"
  name                  = "${local.name}-logs"
  description           = "SupportPilot ${var.environment}: CloudWatch log groups"
  allow_cloudwatch_logs = true
}

# ---------------------------------------------------------------- network

module "network" {
  source = "../../modules/network"

  name               = local.name
  vpc_cidr           = var.vpc_cidr
  azs                = var.azs
  single_nat_gateway = var.single_nat_gateway

  service_ports = local.ports
  # web (Next.js) talks to the API over HTTPS, never to Postgres directly.
  db_client_services = ["api", "mcp"]

  log_kms_key_arn    = module.kms_logs.key_arn
  log_retention_days = var.log_retention_days
}

# ---------------------------------------------------------------- container registry

module "ecr" {
  source       = "../../modules/ecr"
  name_prefix  = local.name
  repositories = ["api", "mcp", "web"]
}

# ---------------------------------------------------------------- database

module "database" {
  source = "../../modules/database"

  name              = local.name
  subnet_ids        = module.network.private_subnet_ids
  security_group_id = module.network.db_security_group_id
  kms_key_arn       = module.kms_data.key_arn
  log_kms_key_arn   = module.kms_logs.key_arn

  instance_class        = var.db_instance_class
  multi_az              = var.db_multi_az
  backup_retention_days = var.db_backup_retention_days
  deletion_protection   = var.db_deletion_protection
  log_retention_days    = var.log_retention_days
}

# ---------------------------------------------------------------- secrets

module "secrets" {
  source = "../../modules/secrets"

  name_prefix             = local.name
  kms_key_arn             = module.kms_data.key_arn
  app_db_username         = local.app_db_username
  app_db_password_version = var.app_db_password_version
  db_host                 = module.database.address
  db_port                 = module.database.port
  db_name                 = module.database.db_name
  db_rotation_lambda_arn  = var.db_rotation_lambda_arn
}

# ---------------------------------------------------------------- edge: ALB + WAF

module "alb" {
  source = "../../modules/alb"

  name              = local.name
  vpc_id            = module.network.vpc_id
  public_subnet_ids = module.network.public_subnet_ids
  security_group_id = module.network.alb_security_group_id
  certificate_arn   = var.acm_certificate_arn

  services = {
    api = { port = local.ports.api, health_check_path = "/healthz" }
    mcp = { port = local.ports.mcp, health_check_path = "/healthz" }
    web = { port = local.ports.web, health_check_path = "/healthz" }
  }

  default_service = "web"
  path_routes = {
    api = { priority = 100, paths = ["/v1/*"] }
    mcp = { priority = 110, paths = ["/mcp", "/mcp/*"] }
  }
  # /metrics is blocked (404) by a fixed rule inside the module.

  host_headers        = var.alb_host_headers
  deletion_protection = var.alb_deletion_protection
}

module "waf" {
  source = "../../modules/waf"
  count  = var.enable_waf ? 1 : 0

  name                = local.name
  alb_arn             = module.alb.arn
  rate_limit_per_5min = var.waf_rate_limit_per_5min
}

# ---------------------------------------------------------------- compute

module "ecs_cluster" {
  source = "../../modules/ecs_cluster"
  name   = local.name
}

module "api" {
  source = "../../modules/ecs_service"

  name               = "api"
  name_prefix        = local.name
  cluster_arn        = module.ecs_cluster.arn
  cluster_name       = module.ecs_cluster.name
  image              = "${module.ecr.repository_urls["api"]}:${var.image_tag}"
  ecr_repository_arn = module.ecr.repository_arns["api"]

  container_port = local.ports.api
  cpu            = 512  # 0.5 vCPU
  memory         = 1024 # 1 GiB

  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [module.network.service_security_group_ids["api"]]
  target_group_arn   = module.alb.target_group_arns["api"]

  environment = merge(local.common_env, local.oidc_env, local.db_env, {
    PORT         = tostring(local.ports.api)
    LLM_PROVIDER = "anthropic" # API key from Secrets Manager; claude_code is for local development only
  })

  secrets = {
    ANTHROPIC_API_KEY    = { arn = local.secret_arns["ANTHROPIC_API_KEY"] }
    STRIPE_SECRET_KEY    = { arn = local.secret_arns["STRIPE_SECRET_KEY"] }
    SHOPIFY_ACCESS_TOKEN = { arn = local.secret_arns["SHOPIFY_ACCESS_TOKEN"] }
    PII_VAULT_KEY        = { arn = local.secret_arns["PII_VAULT_KEY"] }
    DB_PASSWORD          = { arn = local.secret_arns["APP_DB_PASSWORD"], json_key = "password" }
  }
  secrets_kms_key_arns = [module.kms_data.key_arn]

  # Python slim images have no curl. The stdlib works everywhere.
  health_check_command = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:${local.ports.api}/healthz', timeout=3)\" || exit 1"]

  autoscaling            = var.api_autoscaling
  log_kms_key_arn        = module.kms_logs.key_arn
  log_retention_days     = var.log_retention_days
  enable_execute_command = var.enable_execute_command

  # The service can only attach to a target group that is already attached to
  # a listener, so wait for the ALB module (listeners and rules) first.
  depends_on = [module.alb]
}

module "mcp" {
  source = "../../modules/ecs_service"

  name               = "mcp"
  name_prefix        = local.name
  cluster_arn        = module.ecs_cluster.arn
  cluster_name       = module.ecs_cluster.name
  image              = "${module.ecr.repository_urls["mcp"]}:${var.image_tag}"
  ecr_repository_arn = module.ecr.repository_arns["mcp"]

  container_port = local.ports.mcp
  cpu            = 256 # 0.25 vCPU
  memory         = 512

  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [module.network.service_security_group_ids["mcp"]]
  target_group_arn   = module.alb.target_group_arns["mcp"]

  environment = merge(local.common_env, local.oidc_env, local.db_env, {
    PORT       = tostring(local.ports.mcp)
    MCP_HOST   = "0.0.0.0" # behind the ALB; the bearer token below is required
    MCP_TENANT = var.mcp_tenant
  })

  # The MCP server runs the Shopify/Stripe tools and reads tenant data. It does
  # not call Claude itself, so it does not get ANTHROPIC_API_KEY.
  secrets = {
    STRIPE_SECRET_KEY    = { arn = local.secret_arns["STRIPE_SECRET_KEY"] }
    SHOPIFY_ACCESS_TOKEN = { arn = local.secret_arns["SHOPIFY_ACCESS_TOKEN"] }
    PII_VAULT_KEY        = { arn = local.secret_arns["PII_VAULT_KEY"] }
    MCP_BEARER_TOKEN     = { arn = local.secret_arns["MCP_BEARER_TOKEN"] }
    DB_PASSWORD          = { arn = local.secret_arns["APP_DB_PASSWORD"], json_key = "password" }
  }
  secrets_kms_key_arns = [module.kms_data.key_arn]

  health_check_command = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:${local.ports.mcp}/healthz', timeout=3)\" || exit 1"]

  desired_count          = 1
  log_kms_key_arn        = module.kms_logs.key_arn
  log_retention_days     = var.log_retention_days
  enable_execute_command = var.enable_execute_command

  depends_on = [module.alb]
}

module "web" {
  source = "../../modules/ecs_service"

  name               = "web"
  name_prefix        = local.name
  cluster_arn        = module.ecs_cluster.arn
  cluster_name       = module.ecs_cluster.name
  image              = "${module.ecr.repository_urls["web"]}:${var.image_tag}"
  ecr_repository_arn = module.ecr.repository_arns["web"]

  container_port = local.ports.web
  cpu            = 512
  memory         = 1024

  subnet_ids         = module.network.private_subnet_ids
  security_group_ids = [module.network.service_security_group_ids["web"]]
  target_group_arn   = module.alb.target_group_arns["web"]

  # The web app is an OIDC public client (Authorization Code + PKCE) and needs
  # no client secret, so it gets no secrets. Only public settings.
  environment = merge(local.common_env, local.oidc_env, {
    PORT         = tostring(local.ports.web)
    HOSTNAME     = "0.0.0.0" # Next.js standalone server binds to this
    API_BASE_URL = "${var.public_base_url}/v1"
  })

  health_check_command = ["CMD-SHELL", "node -e \"fetch('http://127.0.0.1:${local.ports.web}/healthz').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))\""]

  desired_count          = 1
  log_kms_key_arn        = module.kms_logs.key_arn
  log_retention_days     = var.log_retention_days
  enable_execute_command = var.enable_execute_command

  depends_on = [module.alb]
}

# One-off migration task (no service). It uses the api image and runs as the
# RDS *master* user, because it creates tables, RLS policies and the
# supportpilot_app role (with the password from APP_DB_PASSWORD). The
# long-running services never receive the master credentials. Run it with
# `aws ecs run-task` (see README) using the api security group and private
# subnets.
module "migrate" {
  source = "../../modules/ecs_service"

  name               = "migrate"
  name_prefix        = local.name
  create_service     = false
  image              = "${module.ecr.repository_urls["api"]}:${var.image_tag}"
  ecr_repository_arn = module.ecr.repository_arns["api"]
  command            = var.migrate_command

  cpu    = 256
  memory = 512

  environment = merge(local.common_env, local.db_env, {
    APP_DB_USER = local.app_db_username
  })

  secrets = {
    DB_ADMIN_USER     = { arn = module.database.master_user_secret_arn, json_key = "username" }
    DB_ADMIN_PASSWORD = { arn = module.database.master_user_secret_arn, json_key = "password" }
    APP_DB_PASSWORD   = { arn = local.secret_arns["APP_DB_PASSWORD"], json_key = "password" }
  }
  # The RDS master secret is encrypted with the same data key (see database module).
  secrets_kms_key_arns = [module.kms_data.key_arn]

  log_kms_key_arn    = module.kms_logs.key_arn
  log_retention_days = var.log_retention_days
}

# ---------------------------------------------------------------- CI/CD deploy role

module "github_oidc" {
  source = "../../modules/github_oidc"

  role_name                  = "${local.name}-github-deploy"
  github_repo                = var.github_repo
  github_environment         = var.github_environment
  create_oidc_provider       = var.create_github_oidc_provider
  existing_oidc_provider_arn = var.existing_github_oidc_provider_arn

  ecr_repository_arns = values(module.ecr.repository_arns)
  ecs_cluster_arn     = module.ecs_cluster.arn
  ecs_cluster_name    = module.ecs_cluster.name
  ecs_service_arns    = [module.api.service_arn, module.mcp.service_arn, module.web.service_arn]
  run_task_families   = [module.migrate.task_definition_family]

  pass_role_arns = [
    module.api.execution_role_arn, module.api.task_role_arn,
    module.mcp.execution_role_arn, module.mcp.task_role_arn,
    module.web.execution_role_arn, module.web.task_role_arn,
    module.migrate.execution_role_arn, module.migrate.task_role_arn,
  ]
}
