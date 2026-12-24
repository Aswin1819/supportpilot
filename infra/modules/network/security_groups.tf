# Least-privilege security groups. The allowed paths are:
#
#   internet --443/80--> ALB --service port--> each ECS service
#   selected services (api, mcp) --5432--> RDS
#   ECS services --443--> internet via NAT (Claude API, Stripe, Shopify, IdP, ECR, Secrets Manager)
#
# Note: when Terraform creates an aws_security_group it removes AWS's default
# "allow all egress" rule, so every egress path below is explicit.
#
# Rules are separate aws_vpc_security_group_*_rule resources (the current
# recommended style) instead of inline blocks, so each rule can change on its own.

resource "aws_security_group" "alb" {
  name        = "${var.name}-alb"
  description = "Public ALB: HTTPS/HTTP from the internet, forwards to ECS services only"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name}-alb" }
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTPS from anywhere"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTP from anywhere (only redirected to HTTPS)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

# ---------------------------------------------------------------- ECS services

resource "aws_security_group" "service" {
  for_each = var.service_ports

  name        = "${var.name}-${each.key}"
  description = "ECS service ${each.key}: ingress only from the ALB on ${each.value}"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name}-${each.key}" }
}

resource "aws_vpc_security_group_ingress_rule" "service_from_alb" {
  for_each = var.service_ports

  security_group_id            = aws_security_group.service[each.key].id
  description                  = "From ALB"
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

# The ALB may only talk to the service ports, not to anything else in the VPC.
resource "aws_vpc_security_group_egress_rule" "alb_to_service" {
  for_each = var.service_ports

  security_group_id            = aws_security_group.alb.id
  description                  = "To ${each.key} tasks"
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
}

# HTTPS out is needed for third-party APIs and for AWS APIs (ECR, Secrets
# Manager, CloudWatch Logs). It cannot be narrowed by IP because those
# endpoints have no fixed addresses. To tighten further, add VPC interface
# endpoints for the AWS APIs and an egress proxy or AWS Network Firewall
# with a domain allow-list for the third parties.
resource "aws_vpc_security_group_egress_rule" "service_https" {
  for_each = var.service_ports

  security_group_id = aws_security_group.service[each.key].id
  description       = "HTTPS to external APIs and AWS APIs via NAT"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# ---------------------------------------------------------------- RDS

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "RDS Postgres: 5432 only from the services that need the database"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name}-db" }
  # No egress rules: the database never starts outbound connections.
}

resource "aws_vpc_security_group_ingress_rule" "db_from_service" {
  for_each = toset(var.db_client_services)

  security_group_id            = aws_security_group.db.id
  description                  = "Postgres from ${each.key}"
  referenced_security_group_id = aws_security_group.service[each.key].id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "service_to_db" {
  for_each = toset(var.db_client_services)

  security_group_id            = aws_security_group.service[each.key].id
  description                  = "Postgres to RDS"
  referenced_security_group_id = aws_security_group.db.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}
