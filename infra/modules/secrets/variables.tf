variable "name_prefix" {
  description = "Secret name prefix, e.g. supportpilot-staging -> supportpilot-staging/ANTHROPIC_API_KEY."
  type        = string
}

variable "kms_key_arn" {
  description = "Customer-managed KMS key that encrypts every secret."
  type        = string
}

variable "external_secret_names" {
  description = "Secrets whose values are set out-of-band (Terraform creates no version)."
  type        = list(string)
  default     = ["ANTHROPIC_API_KEY", "STRIPE_SECRET_KEY", "SHOPIFY_ACCESS_TOKEN", "PII_VAULT_KEY", "MCP_BEARER_TOKEN"]
}

variable "recovery_window_in_days" {
  description = "Days a deleted secret can still be restored (0 = delete immediately; avoid)."
  type        = number
  default     = 7
}

variable "app_db_username" {
  description = "Postgres role the application connects as (created by migrations, not a superuser)."
  type        = string
  default     = "supportpilot_app"
}

variable "app_db_password_version" {
  description = "Increase by one to make Terraform generate and store a new app DB password."
  type        = number
  default     = 1
}

variable "db_host" {
  description = "RDS endpoint address, stored in the app DB secret for rotation Lambdas."
  type        = string
}

variable "db_port" {
  type    = number
  default = 5432
}

variable "db_name" {
  type = string
}

variable "db_rotation_lambda_arn" {
  description = "ARN of a Secrets Manager rotation Lambda for APP_DB_PASSWORD. null = no rotation schedule."
  type        = string
  default     = null
}

variable "db_rotation_days" {
  description = "Rotation interval when db_rotation_lambda_arn is set."
  type        = number
  default     = 30
}
