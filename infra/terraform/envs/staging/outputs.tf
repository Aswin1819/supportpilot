output "alb_dns_name" {
  description = "Point a Route 53 alias (or CNAME) for public_base_url's host at this."
  value       = module.alb.dns_name
}

output "alb_zone_id" {
  value = module.alb.zone_id
}

output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

output "secret_arns" {
  description = "Secrets to populate out-of-band (all except APP_DB_PASSWORD start empty)."
  value       = module.secrets.secret_arns
}

output "db_master_secret_arn" {
  description = "RDS-managed master credentials (used only by the migrate task)."
  value       = module.database.master_user_secret_arn
}

output "db_address" {
  value = module.database.address
}

output "ecs_cluster_name" {
  value = module.ecs_cluster.name
}

output "ecs_service_names" {
  value = {
    api = module.api.service_name
    mcp = module.mcp.service_name
    web = module.web.service_name
  }
}

output "migrate_task_definition_family" {
  value = module.migrate.task_definition_family
}

output "private_subnet_ids" {
  description = "Needed for `aws ecs run-task` (migrations)."
  value       = module.network.private_subnet_ids
}

output "api_security_group_id" {
  description = "Security group to give the migration task (it needs DB access)."
  value       = module.network.service_security_group_ids["api"]
}

output "github_deploy_role_arn" {
  description = "role-to-assume for aws-actions/configure-aws-credentials."
  value       = module.github_oidc.role_arn
}
