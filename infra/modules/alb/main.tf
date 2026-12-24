# Public Application Load Balancer.
#
# Routing on the HTTPS listener (lower priority number = evaluated first):
#
#   priority 1   /metrics, /metrics/*  -> fixed 404. Prometheus metrics are for
#                                         internal scraping only, never public.
#   priority 100+ path routes           -> e.g. /v1/* -> api, /mcp* -> mcp
#   default                             -> web (Next.js)
#
# HTTP (80) only redirects to HTTPS.

resource "aws_lb" "this" {
  name               = var.name
  load_balancer_type = "application"
  internal           = false
  security_groups    = [var.security_group_id]
  subnets            = var.public_subnet_ids

  # Drop requests with malformed headers instead of forwarding them
  # (blocks a class of request-smuggling tricks).
  drop_invalid_header_fields = true
  enable_deletion_protection = var.deletion_protection

  # The MCP server can keep streaming (SSE) connections open. 60s (the
  # default) would cut long tool calls, so allow longer idle periods.
  idle_timeout = var.idle_timeout_seconds

  # Access logs need an S3 bucket with a specific bucket policy. Left out to
  # keep staging small; enable with an `access_logs` block for production.
}

resource "aws_lb_target_group" "this" {
  for_each = var.services

  name        = "${var.name}-${each.key}" # max 32 chars
  port        = each.value.port
  protocol    = "HTTP" # TLS ends at the ALB; traffic to tasks stays inside the VPC
  target_type = "ip"   # required for Fargate (awsvpc networking)
  vpc_id      = var.vpc_id

  # Give in-flight requests 30s to finish when a task is stopped during a deploy.
  deregistration_delay = 30

  health_check {
    path                = each.value.health_check_path
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "redirect"
    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.certificate_arn
  # TLS 1.2 and 1.3 only, modern ciphers.
  ssl_policy = "ELBSecurityPolicy-TLS13-1-2-2021-06"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this[var.default_service].arn
  }
}

resource "aws_lb_listener_rule" "block_metrics" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 1

  condition {
    path_pattern {
      values = ["/metrics", "/metrics/*"]
    }
  }

  action {
    type = "fixed-response"
    fixed_response {
      content_type = "text/plain"
      message_body = "Not found"
      status_code  = "404"
    }
  }
}

resource "aws_lb_listener_rule" "route" {
  for_each = var.path_routes

  listener_arn = aws_lb_listener.https.arn
  priority     = each.value.priority

  condition {
    path_pattern {
      values = each.value.paths
    }
  }

  # Optional host-based routing: when host_headers is set, a rule only matches
  # requests for those hostnames (e.g. app.supportpilot.example).
  dynamic "condition" {
    for_each = length(var.host_headers) > 0 ? [1] : []
    content {
      host_header {
        values = var.host_headers
      }
    }
  }

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this[each.key].arn
  }
}
