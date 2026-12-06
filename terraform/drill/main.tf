# CloudOps agent fault-drill resources — Build (sandbox) account ONLY. See docs/fault-drills.md.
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
    tags = { Application = "cloudops-drill", Environment = "Build", "cloudops:managed" = "true" }
  }
}

variable "region" {
  type = string
}

variable "vpc_id" {
  description = "Leave empty to use the account's default VPC."
  type        = string
  default     = ""
}

variable "subnet_ids" {
  description = "Two subnets with outbound access (internet, NAT or VPC endpoints for SSM). Leave empty to use two default subnets of the default VPC."
  type        = list(string)
  default     = []
}

# ---------- Network: given VPC/subnets, or the default VPC ----------

data "aws_vpc" "default" {
  count   = var.vpc_id == "" ? 1 : 0
  default = true
}

data "aws_subnets" "default" {
  count = length(var.subnet_ids) == 0 ? 1 : 0
  filter {
    name   = "vpc-id"
    values = [var.vpc_id != "" ? var.vpc_id : data.aws_vpc.default[0].id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

locals {
  vpc_id     = var.vpc_id != "" ? var.vpc_id : data.aws_vpc.default[0].id
  subnet_ids = length(var.subnet_ids) > 0 ? var.subnet_ids : slice(sort(data.aws_subnets.default[0].ids), 0, 2)
}

resource "random_password" "db" {
  length  = 24
  special = false # throwaway drill database; kept only in local Terraform state
}

data "aws_ssm_parameter" "linux_ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_ssm_parameter" "windows_ami" {
  name = "/aws/service/ami-windows-latest/Windows_Server-2022-English-Full-Base"
}

# ---------- instances (SSM-managed) ----------

resource "aws_iam_role" "instance" {
  name = "cloudops-drill-instance"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "instance" {
  for_each   = toset(["AmazonSSMManagedInstanceCore", "CloudWatchAgentServerPolicy"])
  role       = aws_iam_role.instance.name
  policy_arn = "arn:aws:iam::aws:policy/${each.key}"
}

resource "aws_iam_instance_profile" "instance" {
  name = "cloudops-drill-instance"
  role = aws_iam_role.instance.name
}

resource "aws_security_group" "drill" {
  name        = "cloudops-drill"
  description = "cloudops drill (no inbound; SSM only)"
  vpc_id      = local.vpc_id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "linux_web" {
  ami                    = data.aws_ssm_parameter.linux_ami.value
  instance_type          = "t3.small"
  subnet_id              = local.subnet_ids[0]
  vpc_security_group_ids = [aws_security_group.drill.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  root_block_device {
    tags = { "cloudops:managed" = "true" } # lets ec2.extend_volume grow the root volume
  }
  user_data = "#!/bin/bash\ndnf install -y nginx\nsystemctl enable --now nginx\n"
  tags      = { Name = "cloudops-drill-linux-web", Services = "nginx" }
}

resource "aws_instance" "windows_web" {
  ami                    = data.aws_ssm_parameter.windows_ami.value
  instance_type          = "t3.small" # Free Tier-eligible; enough for IIS in a drill
  subnet_id              = local.subnet_ids[1]
  vpc_security_group_ids = [aws_security_group.drill.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  root_block_device {
    tags = { "cloudops:managed" = "true" } # lets ec2.extend_volume grow the root volume
  }
  user_data = "<powershell>\nInstall-WindowsFeature -Name Web-Server\nSet-Service W3SVC -StartupType Automatic\nStart-Service W3SVC\n</powershell>"
  tags      = { Name = "cloudops-drill-windows-web", Services = "W3SVC" }
}

# ---------- RDS (single-AZ) ----------

resource "aws_db_subnet_group" "drill" {
  name       = "cloudops-drill"
  subnet_ids = local.subnet_ids
}

resource "aws_db_instance" "drill" {
  identifier             = "cloudops-drill-db"
  engine                 = "postgres"
  instance_class         = "db.t3.micro"
  allocated_storage      = 20
  multi_az               = false
  username               = "drill"
  password               = random_password.db.result
  db_subnet_group_name   = aws_db_subnet_group.drill.name
  vpc_security_group_ids = [aws_security_group.drill.id]
  publicly_accessible    = false
  skip_final_snapshot    = true
}

# ---------- ECS Fargate service ----------

resource "aws_ecs_cluster" "drill" {
  name = "cloudops-drill"
}

resource "aws_iam_role" "task_execution" {
  name = "cloudops-drill-task-execution"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "task_execution" {
  role       = aws_iam_role.task_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_ecs_task_definition" "web" {
  family                   = "cloudops-drill-web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.task_execution.arn
  container_definitions    = jsonencode([{ name = "web", image = "public.ecr.aws/nginx/nginx:stable", essential = true }])
}

resource "aws_ecs_service" "web" {
  name            = "cloudops-drill-web"
  cluster         = aws_ecs_cluster.drill.id
  task_definition = aws_ecs_task_definition.web.arn
  launch_type     = "FARGATE"
  desired_count   = 1
  propagate_tags  = "SERVICE"
  network_configuration {
    subnets          = local.subnet_ids
    security_groups  = [aws_security_group.drill.id]
    assign_public_ip = true # default-VPC subnets have no NAT; needed to pull the public image
  }
  lifecycle {
    ignore_changes = [task_definition, desired_count] # drills change these on purpose
  }
}

# ---------- Lambda ----------

resource "aws_iam_role" "fn" {
  name = "cloudops-drill-orders"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "fn" {
  role       = aws_iam_role.fn.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "archive_file" "orders" {
  type        = "zip"
  output_path = "${path.module}/.build/orders.zip"
  source {
    filename = "index.py"
    content  = <<-PY
      import os, time
      def handler(event, context):
          mode = os.environ.get("DRILL_MODE", "ok")
          if mode == "bug":
              return {"total": event["items"]}   # KeyError: application bug drill
          if mode == "slow":
              time.sleep(5)                       # exceeds the 3s timeout
          return {"ok": True}
    PY
  }
}

resource "aws_lambda_function" "orders" {
  function_name    = "cloudops-drill-orders"
  role             = aws_iam_role.fn.arn
  runtime          = "python3.12"
  handler          = "index.handler"
  filename         = data.archive_file.orders.output_path
  source_code_hash = data.archive_file.orders.output_base64sha256
  timeout          = 3
  memory_size      = 128
  environment {
    variables = { DRILL_MODE = "ok" }
  }
  lifecycle {
    ignore_changes = [environment, timeout, memory_size] # drills change these on purpose
  }
}

output "linux_instance_id" {
  value = aws_instance.linux_web.id
}

output "windows_instance_id" {
  value = aws_instance.windows_web.id
}
