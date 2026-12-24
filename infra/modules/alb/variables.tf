variable "name" {
  description = "ALB name (max 32 characters; target groups append -<service>)."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "security_group_id" {
  type = string
}

variable "certificate_arn" {
  description = "ACM certificate ARN for the HTTPS listener (must be in the same region)."
  type        = string
}

variable "services" {
  description = "Target groups to create, keyed by service name."
  type = map(object({
    port              = number
    health_check_path = string
  }))
}

variable "default_service" {
  description = "Service (key of var.services) that receives requests no rule matches."
  type        = string
}

variable "path_routes" {
  description = "Path-based routes keyed by service name. Priorities must be unique and > 1."
  type = map(object({
    priority = number
    paths    = list(string)
  }))
}

variable "host_headers" {
  description = "If not empty, path routes only match these Host headers."
  type        = list(string)
  default     = []
}

variable "idle_timeout_seconds" {
  type    = number
  default = 300
}

variable "deletion_protection" {
  type    = bool
  default = true
}
