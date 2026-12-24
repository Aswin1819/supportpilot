variable "name" {
  description = "DB instance identifier and resource name prefix."
  type        = string
}

variable "subnet_ids" {
  description = "Private subnet IDs (at least 2 AZs, required by RDS even for single-AZ)."
  type        = list(string)
}

variable "security_group_id" {
  description = "Security group that allows 5432 only from the app services."
  type        = string
}

variable "kms_key_arn" {
  description = "CMK for storage, Performance Insights and the master user secret."
  type        = string
}

variable "log_kms_key_arn" {
  description = "CMK for the exported Postgres log group."
  type        = string
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "engine_version" {
  type    = string
  default = "16"
}

variable "instance_class" {
  description = "Instance class. Before choosing a smaller class, check that it supports Performance Insights in AWS's support table."
  type        = string
  default     = "db.t4g.medium"
}

variable "db_name" {
  type    = string
  default = "supportpilot"
}

variable "master_username" {
  description = "Master (admin) username. Only migrations use it; the app uses supportpilot_app."
  type        = string
  default     = "supportpilot_admin"
}

variable "allocated_storage" {
  type    = number
  default = 20
}

variable "max_allocated_storage" {
  type    = number
  default = 100
}

variable "multi_az" {
  description = "Standby replica in a second AZ. false for staging to halve cost; true for production."
  type        = bool
  default     = false
}

variable "backup_retention_days" {
  type    = number
  default = 7
}

variable "deletion_protection" {
  type    = bool
  default = true
}
