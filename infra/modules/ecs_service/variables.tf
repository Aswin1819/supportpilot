variable "name" {
  description = "Short workload name, e.g. api. Also the container name."
  type        = string
}

variable "name_prefix" {
  description = "Prefix for IAM roles, task family and log group, e.g. supportpilot-staging."
  type        = string
}

variable "create_service" {
  description = "false = task definition only (for one-off tasks such as migrations)."
  type        = bool
  default     = true
}

variable "cluster_arn" {
  type    = string
  default = null
}

variable "cluster_name" {
  type    = string
  default = null
}

variable "image" {
  description = "Full image reference, <repo-url>:<immutable-tag>."
  type        = string
}

variable "ecr_repository_arn" {
  description = "Repository the execution role may pull from."
  type        = string
}

variable "command" {
  description = "Override the image CMD (used by the migration task)."
  type        = list(string)
  default     = null
}

variable "container_port" {
  type    = number
  default = null
}

variable "cpu" {
  description = "Fargate CPU units (256 = 0.25 vCPU)."
  type        = number
}

variable "memory" {
  description = "Fargate memory in MiB (must be a valid pairing with cpu)."
  type        = number
}

variable "cpu_architecture" {
  description = "X86_64 or ARM64 (ARM64/Graviton is about 20% cheaper if the images are built for it)."
  type        = string
  default     = "X86_64"
}

variable "desired_count" {
  type    = number
  default = 1
}

variable "subnet_ids" {
  type    = list(string)
  default = []
}

variable "security_group_ids" {
  type    = list(string)
  default = []
}

variable "target_group_arn" {
  description = "ALB target group to register tasks in. null = not behind the ALB."
  type        = string
  default     = null
}

variable "environment" {
  description = "NON-secret environment variables. Never put credentials here; use var.secrets."
  type        = map(string)
  default     = {}
}

variable "secrets" {
  description = <<-EOT
    Env var name => Secrets Manager secret. json_key picks one field from a JSON
    secret (e.g. "password"); leave it out for plain-string secrets.
  EOT
  type = map(object({
    arn      = string
    json_key = optional(string)
  }))
  default = {}
}

variable "secrets_kms_key_arns" {
  description = "KMS keys that encrypt the referenced secrets (the execution role gets kms:Decrypt via Secrets Manager only)."
  type        = list(string)
  default     = []
}

variable "health_check_command" {
  description = "Container-level health check, e.g. [\"CMD-SHELL\", \"curl -f http://127.0.0.1:8104/healthz || exit 1\"]. null = none."
  type        = list(string)
  default     = null
}

variable "log_kms_key_arn" {
  type = string
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "task_role_policy_json" {
  description = "Optional IAM policy JSON for the application's own AWS permissions."
  type        = string
  default     = null
}

variable "enable_execute_command" {
  type    = bool
  default = false
}

variable "autoscaling" {
  description = "CPU target-tracking autoscaling settings. null = fixed desired_count."
  type = object({
    min_capacity       = number
    max_capacity       = number
    cpu_target_percent = number
  })
  default = null
}
