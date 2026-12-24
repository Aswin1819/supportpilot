# One Fargate workload: task definition, IAM roles, log group, and
# (if create_service = true) a long-running ECS service with optional CPU
# autoscaling. With create_service = false you get only a task definition, used
# for one-off tasks such as database migrations (`aws ecs run-task`).

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  region     = data.aws_region.current.region
  partition  = data.aws_partition.current.partition
  full_name  = "${var.name_prefix}-${var.name}"

  # IAM needs the bare secret ARNs. The container definition may need
  # "<arn>:<json-key>::" to pick one field out of a JSON secret.
  secret_arns = distinct([for s in values(var.secrets) : s.arn])

  container_definition = merge(
    {
      name      = var.name
      image     = var.image
      essential = true

      portMappings = var.container_port == null ? [] : [{
        name          = "http"
        containerPort = var.container_port
        protocol      = "tcp"
      }]

      # Plain, NON-secret configuration only (hostnames, ports, issuer URLs).
      environment = [for k, v in var.environment : { name = k, value = v }]

      # Secrets: ECS (using the *execution* role) fetches each value from
      # Secrets Manager when the task starts and injects it as an env var. The
      # value never appears in the task definition, the console or state.
      secrets = [for k, s in var.secrets : {
        name      = k
        valueFrom = s.json_key == null ? s.arn : "${s.arn}:${s.json_key}::"
      }]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.this.name
          awslogs-region        = local.region
          awslogs-stream-prefix = var.name
        }
      }

      # Run a tiny init process as PID 1 so signals (SIGTERM on deploy) reach
      # the app and zombie processes are reaped.
      linuxParameters = { initProcessEnabled = true }
    },
    var.health_check_command == null ? {} : {
      healthCheck = {
        command     = var.health_check_command
        interval    = 15
        timeout     = 5
        retries     = 3
        startPeriod = 30
      }
    },
    var.command == null ? {} : { command = var.command },
  )
}

resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name_prefix}/${var.name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = var.log_kms_key_arn
}

# ---------------------------------------------------------------- IAM
#
# Two roles with different jobs:
#   execution role: used by the ECS *agent* before the app starts. It pulls the
#                   image, writes logs, reads secrets. The app code cannot use it.
#   task role:      the identity the *application* code gets for AWS API calls.
#                   It is empty by default because the app calls Claude/Stripe/
#                   Shopify over HTTPS with API keys, not AWS APIs.

data "aws_iam_policy_document" "assume_ecs_tasks" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    # Confused-deputy protection: only ECS acting for *this* account may assume it.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:ecs:${local.region}:${local.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${local.full_name}-exec"
  assume_role_policy = data.aws_iam_policy_document.assume_ecs_tasks.json
}

# Written out instead of attaching the AWS-managed
# AmazonECSTaskExecutionRolePolicy, which allows pulling from *every*
# repository and writing to *every* log group.
data "aws_iam_policy_document" "execution" {
  statement {
    sid       = "EcrAuthToken"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # this API has no resource-level permissions
  }

  statement {
    sid       = "PullOwnImage"
    actions   = ["ecr:BatchCheckLayerAvailability", "ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage"]
    resources = [var.ecr_repository_arn]
  }

  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.this.arn}:*"]
  }

  dynamic "statement" {
    for_each = length(local.secret_arns) > 0 ? [1] : []
    content {
      sid       = "ReadOwnSecrets"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = local.secret_arns
    }
  }

  # Secrets are encrypted with our CMK, so reading them also needs Decrypt.
  # The ViaService condition means the role can only decrypt *through* Secrets
  # Manager, not call KMS directly on arbitrary ciphertext.
  dynamic "statement" {
    for_each = length(local.secret_arns) > 0 ? [1] : []
    content {
      sid       = "DecryptSecretsViaSecretsManager"
      actions   = ["kms:Decrypt"]
      resources = var.secrets_kms_key_arns
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${local.region}.amazonaws.com"]
      }
    }
  }
}

resource "aws_iam_role_policy" "execution" {
  name   = "execution"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution.json
}

resource "aws_iam_role" "task" {
  name               = "${local.full_name}-task"
  assume_role_policy = data.aws_iam_policy_document.assume_ecs_tasks.json
}

# Extra app permissions, passed in by the caller (e.g. bedrock:InvokeModel if
# Claude is later called through Amazon Bedrock).
resource "aws_iam_role_policy" "task_extra" {
  count = var.task_role_policy_json == null ? 0 : 1

  name   = "app"
  role   = aws_iam_role.task.id
  policy = var.task_role_policy_json
}

# ECS Exec (interactive shell into a running task) needs SSM messages on the
# *task* role. Off by default; turn on temporarily for debugging.
data "aws_iam_policy_document" "exec_command" {
  statement {
    actions = [
      "ssmmessages:CreateControlChannel",
      "ssmmessages:CreateDataChannel",
      "ssmmessages:OpenControlChannel",
      "ssmmessages:OpenDataChannel",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "exec_command" {
  count = var.enable_execute_command ? 1 : 0

  name   = "ecs-exec"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.exec_command.json
}

# ---------------------------------------------------------------- task definition

resource "aws_ecs_task_definition" "this" {
  family                   = local.full_name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc" # each task gets its own ENI + security group
  cpu                      = var.cpu
  memory                   = var.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  container_definitions = jsonencode([local.container_definition])

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = var.cpu_architecture
  }
}

# ---------------------------------------------------------------- service

resource "aws_ecs_service" "this" {
  count = var.create_service ? 1 : 0

  name            = var.name
  cluster         = var.cluster_arn
  task_definition = aws_ecs_task_definition.this.arn
  desired_count   = var.desired_count
  launch_type     = "FARGATE"

  enable_execute_command  = var.enable_execute_command
  propagate_tags          = "SERVICE"
  enable_ecs_managed_tags = true

  # Rolling deploy: start new tasks before stopping old ones (up to 2x
  # capacity), never drop below 100% healthy.
  deployment_minimum_healthy_percent = 100
  deployment_maximum_percent         = 200

  # If new tasks keep failing to start or failing health checks, ECS stops the
  # deployment and rolls back to the last steady task definition automatically.
  # This is the first rollback step in the runbook; manual rollback means
  # re-deploying the previous image tag.
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  # Time a new task gets to boot before failed ALB health checks count.
  health_check_grace_period_seconds = var.target_group_arn == null ? null : 60

  network_configuration {
    subnets          = var.subnet_ids
    security_groups  = var.security_group_ids
    assign_public_ip = false # private subnets; outbound goes through NAT
  }

  dynamic "load_balancer" {
    for_each = var.target_group_arn == null ? [] : [var.target_group_arn]
    content {
      target_group_arn = load_balancer.value
      container_name   = var.name
      container_port   = var.container_port
    }
  }

  lifecycle {
    # CI owns deployments: it registers a new task definition revision with
    # the new image tag and points the service at it. Without ignore_changes
    # the next `terraform apply` would roll the service back to Terraform's
    # revision. Terraform-side changes (new env var, new secret) still create a
    # new revision, and CI's next deploy copies from the latest revision.
    #
    # desired_count is ignored because the autoscaler changes it.
    ignore_changes = [task_definition, desired_count]
  }
}

# ---------------------------------------------------------------- autoscaling

resource "aws_appautoscaling_target" "this" {
  count = var.create_service && var.autoscaling != null ? 1 : 0

  service_namespace  = "ecs"
  resource_id        = "service/${var.cluster_name}/${aws_ecs_service.this[0].name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = var.autoscaling.min_capacity
  max_capacity       = var.autoscaling.max_capacity
}

resource "aws_appautoscaling_policy" "cpu" {
  count = var.create_service && var.autoscaling != null ? 1 : 0

  name               = "${local.full_name}-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.this[0].service_namespace
  resource_id        = aws_appautoscaling_target.this[0].resource_id
  scalable_dimension = aws_appautoscaling_target.this[0].scalable_dimension

  target_tracking_scaling_policy_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
    target_value = var.autoscaling.cpu_target_percent

    # Scale out fast, scale in slowly. LLM calls make CPU spiky, and flapping
    # would restart tasks mid-conversation.
    scale_out_cooldown = 60
    scale_in_cooldown  = 300
  }
}
