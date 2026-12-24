output "role_arn" {
  description = "Set this as role-to-assume in the GitHub workflow."
  value       = aws_iam_role.deploy.arn
}

output "oidc_provider_arn" {
  value = local.oidc_provider_arn
}
