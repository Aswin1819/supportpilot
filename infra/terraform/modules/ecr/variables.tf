variable "name_prefix" {
  description = "Repository name prefix, e.g. supportpilot-staging -> supportpilot-staging/api."
  type        = string
}

variable "repositories" {
  description = "Short names of the repositories to create."
  type        = list(string)
}

variable "max_image_count" {
  description = "How many images to keep per repository."
  type        = number
  default     = 30
}
