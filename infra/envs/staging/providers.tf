provider "aws" {
  region = var.aws_region

  # Every taggable resource gets these tags automatically. They are used for
  # cost allocation and for finding everything that holds confidential data.
  default_tags {
    tags = {
      Project            = var.project
      Environment        = var.environment
      Owner              = var.owner
      DataClassification = var.data_classification
      ManagedBy          = "terraform"
    }
  }
}
