# One ECR repository per container image.
#
# IMMUTABLE tags: once `api:3f9c2e1` is pushed it can never be overwritten. A task
# definition that names a tag therefore always runs the same bytes, and rolling
# back means pointing at the previous tag. The CI pipeline tags images with the
# git SHA.

resource "aws_ecr_repository" "this" {
  for_each = toset(var.repositories)

  name                 = "${var.name_prefix}/${each.key}"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true # basic CVE scan of OS packages on every push
  }

  # AES256 (S3-style server-side encryption) is enough for images, which hold
  # no customer data. Switching to KMS would add a key grant to every pull.
  encryption_configuration {
    encryption_type = "AES256"
  }
}

# Keep storage bounded: delete untagged layers quickly, keep the last N tagged
# images (enough history to roll back several releases).
resource "aws_ecr_lifecycle_policy" "this" {
  for_each = aws_ecr_repository.this

  repository = each.value.name
  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Expire untagged images after 7 days"
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = 7
        }
        action = { type = "expire" }
      },
      {
        # A tagStatus "any" rule must have the highest rulePriority number.
        rulePriority = 2
        description  = "Keep only the most recent ${var.max_image_count} images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = var.max_image_count
        }
        action = { type = "expire" }
      }
    ]
  })
}
