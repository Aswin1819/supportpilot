# ECS cluster for the Fargate services. A cluster is only a logical grouping
# with no servers. Fargate runs each task on AWS-managed capacity.

resource "aws_ecs_cluster" "this" {
  name = var.name

  # Container Insights gives per-service CPU/memory/network metrics, which the
  # api autoscaling policy and the runbook dashboards rely on.
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_ecs_cluster_capacity_providers" "this" {
  cluster_name = aws_ecs_cluster.this.name

  # FARGATE_SPOT is about 70% cheaper but AWS can reclaim tasks at short
  # notice. It is available for staging experiments. The default stays
  # on-demand FARGATE.
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]

  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
    base              = 1
  }
}
