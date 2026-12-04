terraform {
  required_version = ">= 1.10"
  backend "s3" {} # settings in backend.hcl (see backend.hcl.example)
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

provider "aws" {
  region = var.region
}
