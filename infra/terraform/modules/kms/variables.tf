variable "name" {
  description = "Alias name (without the alias/ prefix)."
  type        = string
}

variable "description" {
  description = "What this key protects."
  type        = string
}

variable "allow_cloudwatch_logs" {
  description = "Add a key policy statement so CloudWatch Logs can encrypt log groups with this key."
  type        = bool
  default     = false
}

variable "deletion_window_in_days" {
  description = "Waiting period before a scheduled key deletion takes effect (7-30)."
  type        = number
  default     = 30
}
