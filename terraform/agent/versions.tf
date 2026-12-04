terraform {
  required_version = ">= 1.10"
  backend "s3" {} # settings in backend.hcl (see backend.hcl.example)
  required_providers {
    aws     = { source = "hashicorp/aws", version = "~> 6.0" }
    archive = { source = "hashicorp/archive", version = "~> 2.4" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Application = "cloudops-agent", ManagedBy = "terraform" }
  }
}
