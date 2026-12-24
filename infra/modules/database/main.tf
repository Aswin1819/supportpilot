# RDS for PostgreSQL 16 in the private subnets.
#
# Credentials:
#   * Master user: manage_master_user_password = true makes RDS generate the
#     password and keep it in a Secrets Manager secret it owns and can rotate.
#     Terraform never sees the value. Only the migration task reads it.
#   * App user (supportpilot_app): created by migrations, password in the
#     APP_DB_PASSWORD secret (modules/secrets). The API connects as this role so
#     Postgres row-level security policies apply per tenant.

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_db_parameter_group" "this" {
  name_prefix = "${var.name}-pg16-"
  family      = "postgres16"
  description = "SupportPilot Postgres 16 parameters"

  # Refuse any connection that does not use TLS. (The PG16 default is already 1;
  # setting it explicitly protects against someone changing it later.)
  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }

  # Log statements slower than 500 ms. Helps catch missing indexes without
  # logging every query (which could include customer PII in literals).
  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }

  # A name_prefix plus create_before_destroy lets Terraform replace the group
  # without first detaching it from a running instance.
  lifecycle {
    create_before_destroy = true
  }
}

# Pre-create the log group RDS exports into, so it gets our retention and KMS
# key instead of "never expire, unencrypted".
resource "aws_cloudwatch_log_group" "postgresql" {
  name              = "/aws/rds/instance/${var.name}/postgresql"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.log_kms_key_arn
}

resource "aws_db_instance" "this" {
  identifier = var.name

  engine                     = "postgres"
  engine_version             = var.engine_version # "16" = latest 16.x minor
  auto_minor_version_upgrade = true
  instance_class             = var.instance_class

  db_name  = var.db_name
  username = var.master_username

  manage_master_user_password   = true
  master_user_secret_kms_key_id = var.kms_key_arn

  allocated_storage     = var.allocated_storage
  max_allocated_storage = var.max_allocated_storage # storage autoscaling ceiling
  storage_type          = "gp3"
  storage_encrypted     = true
  kms_key_id            = var.kms_key_arn

  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [var.security_group_id]
  publicly_accessible    = false
  parameter_group_name   = aws_db_parameter_group.this.name

  multi_az = var.multi_az

  backup_retention_period = var.backup_retention_days
  backup_window           = "03:00-04:00"         # UTC
  maintenance_window      = "sun:04:30-sun:05:30" # UTC, after the backup window
  copy_tags_to_snapshot   = true

  deletion_protection       = var.deletion_protection
  skip_final_snapshot       = false
  final_snapshot_identifier = "${var.name}-final"

  performance_insights_enabled          = true
  performance_insights_kms_key_id       = var.kms_key_arn
  performance_insights_retention_period = 7 # days; 7 is the free tier

  enabled_cloudwatch_logs_exports = ["postgresql"]

  # Changes wait for the maintenance window unless you set this per-apply.
  apply_immediately = false

  depends_on = [aws_cloudwatch_log_group.postgresql]
}
