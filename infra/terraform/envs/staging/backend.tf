# Remote state in S3, using *partial configuration*: the block is empty here and
# the real settings come from a git-ignored backend.hcl file:
#
#   terraform init -backend-config=backend.hcl
#
# For offline validation, skip the backend entirely:
#
#   terraform init -backend=false
#
# State bucket requirements (create it once, by hand or in a separate
# "bootstrap" stack, never in this stack):
#   * SSE-KMS default encryption with a CMK, plus `encrypt = true` here
#   * Block Public Access on, versioning on (lets you recover a corrupted state)
#   * Bucket policy that denies non-TLS access and allows only the deploy
#     operators' roles. State holds DB endpoints, ARNs and any non-ephemeral
#     generated secrets.
#
# Locking: Terraform >= 1.10 can lock with a lock object in S3 itself
# (`use_lockfile = true`). The older way, a DynamoDB table with a string
# partition key named "LockID" passed as `dynamodb_table`, still works but
# HashiCorp has deprecated it. See backend.hcl.example for both.

terraform {
  backend "s3" {}
}
