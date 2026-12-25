output "secret_arns" {
  description = "Map of secret short name to ARN (all five app secrets)."
  value = merge(
    { for k, s in aws_secretsmanager_secret.external : k => s.arn },
    { APP_DB_PASSWORD = aws_secretsmanager_secret.app_db_password.arn },
  )
}
