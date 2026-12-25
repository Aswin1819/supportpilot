# Secrets Manager secrets for SupportPilot.
#
# Two kinds of secret:
#
# 1. External secrets (ANTHROPIC_API_KEY, STRIPE_SECRET_KEY, SHOPIFY_ACCESS_TOKEN,
#    PII_VAULT_KEY). Terraform creates only the empty "container". It never
#    creates a secret *version*, so the value is never in code, tfvars, plan
#    output or state. An operator sets the value out-of-band once:
#
#      aws secretsmanager put-secret-value \
#        --secret-id supportpilot-staging/ANTHROPIC_API_KEY --secret-string 'sk-ant-...'
#
#    Until a value exists, ECS tasks that reference the secret fail to start.
#    That failure is deliberate: it is loud and safe.
#
# 2. APP_DB_PASSWORD, the password for the non-superuser Postgres role
#    `supportpilot_app` that the app uses so row-level security applies (the RDS
#    master user owns the tables and would bypass RLS). Terraform generates it
#    with an *ephemeral* random_password and writes it with a *write-only*
#    argument (secret_string_wo). Neither is ever saved to state or plan files.
#    The migration task reads the same secret and runs
#    `CREATE/ALTER ROLE supportpilot_app PASSWORD ...`.
#
#    If you swap this for a classic `resource "random_password"`, the generated
#    value lands in terraform.tfstate in plain text. The state bucket must be
#    encrypted and access-restricted in any case (see README).

resource "aws_secretsmanager_secret" "external" {
  for_each = toset(var.external_secret_names)

  name                    = "${var.name_prefix}/${each.key}"
  description             = "SupportPilot ${each.key}. Value is set out-of-band, never by Terraform."
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = var.recovery_window_in_days
}

# ---------------------------------------------------------------- APP_DB_PASSWORD

# Ephemeral resources (Terraform >= 1.10) produce a value during plan/apply
# and then forget it. Their values may only flow into ephemeral contexts such
# as write-only arguments.
ephemeral "random_password" "app_db" {
  length = 48
  # Alphanumeric only. At 48 characters that is still ~285 bits of entropy, and
  # it avoids quoting/URL-encoding bugs in connection strings.
  special = false
}

resource "aws_secretsmanager_secret" "app_db_password" {
  name                    = "${var.name_prefix}/APP_DB_PASSWORD"
  description             = "Credentials for the RLS-bound Postgres role ${var.app_db_username}."
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = var.recovery_window_in_days
}

resource "aws_secretsmanager_secret_version" "app_db_password" {
  secret_id = aws_secretsmanager_secret.app_db_password.id

  # The JSON layout matches what the AWS-provided RDS rotation Lambdas expect
  # (engine/host/port/dbname/username/password), so rotation can be enabled
  # later without changing the format. ECS reads just the password key with
  # valueFrom = "<arn>:password::".
  secret_string_wo = jsonencode({
    engine   = "postgres"
    host     = var.db_host
    port     = var.db_port
    dbname   = var.db_name
    username = var.app_db_username
    password = ephemeral.random_password.app_db.result
  })

  # Write-only values are not compared between runs. Terraform writes a new
  # value only when this number changes, so bump app_db_password_version to
  # force a new password (then re-run migrations so Postgres matches).
  secret_string_wo_version = var.app_db_password_version
}

# Optional rotation. Needs a rotation Lambda (for example the AWS
# "SecretsManagerRDSPostgreSQLRotationSingleUser" serverless app) deployed in
# the private subnets with access to the DB security group. It stays off until
# that Lambda exists; see README "Rotation".
resource "aws_secretsmanager_secret_rotation" "app_db_password" {
  count = var.db_rotation_lambda_arn == null ? 0 : 1

  secret_id           = aws_secretsmanager_secret.app_db_password.id
  rotation_lambda_arn = var.db_rotation_lambda_arn

  rotation_rules {
    automatically_after_days = var.db_rotation_days
  }
}
