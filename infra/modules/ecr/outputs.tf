output "repository_urls" {
  description = "Map of short name to repository URL (push target)."
  value       = { for k, r in aws_ecr_repository.this : k => r.repository_url }
}

output "repository_arns" {
  description = "Map of short name to repository ARN (for IAM policies)."
  value       = { for k, r in aws_ecr_repository.this : k => r.arn }
}
