variable "name" {
  description = "Name prefix for all resources, e.g. supportpilot-staging."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC. Subnets are /24s carved from it."
  type        = string
}

variable "azs" {
  description = "Availability zones to spread subnets across (exactly 2 for this design)."
  type        = list(string)

  validation {
    condition     = length(var.azs) == 2
    error_message = "This design uses exactly 2 availability zones."
  }
}

variable "single_nat_gateway" {
  description = "true = one shared NAT gateway (cheaper, single-AZ egress). false = one per AZ."
  type        = bool
  default     = true
}

variable "service_ports" {
  description = "Map of ECS service name to container port. One security group is created per service."
  type        = map(number)
}

variable "db_client_services" {
  description = "Service names (keys of service_ports) that may connect to Postgres."
  type        = list(string)
}

variable "enable_flow_logs" {
  description = "Send VPC flow logs to CloudWatch Logs."
  type        = bool
  default     = true
}

variable "log_kms_key_arn" {
  description = "KMS key ARN used to encrypt the flow log group."
  type        = string
}

variable "log_retention_days" {
  description = "Retention for the flow log group."
  type        = number
  default     = 30
}
