variable "role_name" {
  type = string
}

variable "github_repo" {
  description = "owner/repo allowed to assume the role."
  type        = string
}

variable "github_environment" {
  description = "GitHub Actions environment that must be set on the job (e.g. staging)."
  type        = string
}

variable "create_oidc_provider" {
  description = "Create the account-wide GitHub OIDC provider. false if it already exists."
  type        = bool
  default     = true
}

variable "existing_oidc_provider_arn" {
  description = "ARN of an existing GitHub OIDC provider (used when create_oidc_provider = false)."
  type        = string
  default     = null
}

variable "ecr_repository_arns" {
  type = list(string)
}

variable "ecs_cluster_arn" {
  type = string
}

variable "ecs_cluster_name" {
  type = string
}

variable "ecs_service_arns" {
  type = list(string)
}

variable "run_task_families" {
  description = "Task definition families CI may start with ecs:RunTask (e.g. the migration task)."
  type        = list(string)
  default     = []
}

variable "pass_role_arns" {
  description = "Execution and task role ARNs that CI may pass to ECS."
  type        = list(string)
}
