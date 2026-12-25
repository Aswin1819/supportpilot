variable "name" {
  type = string
}

variable "alb_arn" {
  description = "ALB to protect."
  type        = string
}

variable "rate_limit_per_5min" {
  description = "Max requests per client IP in any 5-minute window before WAF blocks it."
  type        = number
  default     = 1000
}
