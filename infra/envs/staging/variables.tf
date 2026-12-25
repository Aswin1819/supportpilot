# ---------------------------------------------------------------- general

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "project" {
  type    = string
  default = "supportpilot"
}

variable "environment" {
  type    = string
  default = "staging"
}

variable "owner" {
  description = "Team or person accountable for these resources (default_tags Owner)."
  type        = string
}

variable "data_classification" {
  description = "Highest class of data this environment holds. Staging may hold real-looking PII, so treat it as confidential."
  type        = string
  default     = "confidential"

  validation {
    condition     = contains(["public", "internal", "confidential", "restricted"], var.data_classification)
    error_message = "data_classification must be public, internal, confidential or restricted."
  }
}

# ---------------------------------------------------------------- network

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "azs" {
  type    = list(string)
  default = ["us-east-1a", "us-east-1b"]
}

variable "single_nat_gateway" {
  description = "One shared NAT gateway (cheaper). Set false for one NAT per AZ."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- edge

variable "acm_certificate_arn" {
  description = "ACM certificate for the HTTPS listener (same region as the ALB)."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:acm:", var.acm_certificate_arn))
    error_message = "acm_certificate_arn must be an ACM certificate ARN."
  }
}

variable "public_base_url" {
  description = "Public HTTPS origin of the app, e.g. https://staging.supportpilot.example."
  type        = string

  validation {
    condition     = startswith(var.public_base_url, "https://")
    error_message = "public_base_url must start with https://."
  }
}

variable "alb_host_headers" {
  description = "Optional Host headers that path routes must match. Empty = any host."
  type        = list(string)
  default     = []
}

variable "enable_waf" {
  type    = bool
  default = true
}

variable "waf_rate_limit_per_5min" {
  type    = number
  default = 1000
}

variable "alb_deletion_protection" {
  type    = bool
  default = true
}

# ---------------------------------------------------------------- identity (customer IdP)

variable "oidc_issuer_url" {
  description = "OIDC issuer of the customer's IdP, e.g. https://acme.okta.com/oauth2/default or https://login.microsoftonline.com/<tenant>/v2.0. (Keycloak is local dev only.)"
  type        = string

  validation {
    condition     = startswith(var.oidc_issuer_url, "https://")
    error_message = "oidc_issuer_url must be an https:// URL."
  }
}

variable "oidc_audience" {
  description = "Expected `aud` claim in ID/access tokens (the client ID or API identifier registered in the IdP)."
  type        = string
}

# ---------------------------------------------------------------- database

variable "db_instance_class" {
  type    = string
  default = "db.t4g.medium"
}

variable "db_multi_az" {
  type    = bool
  default = false
}

variable "db_backup_retention_days" {
  type    = number
  default = 7
}

variable "db_deletion_protection" {
  type    = bool
  default = true
}

variable "app_db_password_version" {
  description = "Increase by one to generate a new password for supportpilot_app."
  type        = number
  default     = 1
}

variable "db_rotation_lambda_arn" {
  description = "Rotation Lambda for APP_DB_PASSWORD. null = rotation not scheduled (see README)."
  type        = string
  default     = null
}

# ---------------------------------------------------------------- containers

variable "image_tag" {
  description = "Image tag used when Terraform creates a task definition. After bootstrap, CI deploys new tags."
  type        = string
  default     = "bootstrap"
}

variable "api_autoscaling" {
  type = object({
    min_capacity       = number
    max_capacity       = number
    cpu_target_percent = number
  })
  default = {
    min_capacity       = 1
    max_capacity       = 4
    cpu_target_percent = 60
  }
}

variable "migrate_command" {
  description = "Command the one-off migration task runs inside the api image."
  type        = list(string)
  default     = ["python", "-m", "supportpilot.migrate"]
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "enable_execute_command" {
  description = "Allow `aws ecs execute-command` shells into tasks. Keep off except while debugging."
  type        = bool
  default     = false
}

# ---------------------------------------------------------------- CI/CD

variable "github_repo" {
  description = "owner/repo whose Actions may deploy, e.g. my-org/supportpilot."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repo))
    error_message = "github_repo must look like owner/repo."
  }
}

variable "github_environment" {
  description = "GitHub Actions environment the deploy job must use."
  type        = string
  default     = "staging"
}

variable "create_github_oidc_provider" {
  description = "Create the account-wide GitHub OIDC provider (false if it already exists)."
  type        = bool
  default     = true
}

variable "existing_github_oidc_provider_arn" {
  type    = string
  default = null
}

variable "mcp_tenant" {
  description = "Tenant slug the MCP server acts for (one tenant per MCP deployment)."
  type        = string
  default     = "acme"
}
