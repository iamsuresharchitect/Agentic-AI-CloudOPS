import re

from tests.infra.conftest import TF


def test_drill_default_tags_build_and_app():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    assert 'tags = { Application = "cloudops-drill", Environment = "Build", "cloudops:managed" = "true" }' in text


def test_drill_instances_ssm_managed_linux_and_windows():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    instances = re.findall(r'resource "aws_instance" "(\w+)" \{(.*?)\n\}', text, re.S)
    assert [n for n, _ in instances] == ["linux_web", "windows_web"]
    assert all("iam_instance_profile   = aws_iam_instance_profile.instance.name" in b for _, b in instances)
    assert sorted(re.search(r'Services = "(\w+)"', b).group(1) for _, b in instances) == ["W3SVC", "nginx"]
    assert "AmazonSSMManagedInstanceCore" in text


def test_drill_resources_cover_every_service_the_agent_fixes():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    for r in ("aws_instance", "aws_db_instance", "aws_ecs_service", "aws_lambda_function"):
        assert f'resource "{r}"' in text


def test_drill_ecs_can_pull_public_image_without_nat_and_no_password_prompt():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    assert "assign_public_ip = true" in text
    assert 'variable "db_password"' not in text and "random_password.db.result" in text


def test_drill_resources_opt_in_to_agent_changes():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    assert '"cloudops:managed" = "true"' in text


def test_drill_uses_default_vpc_when_no_network_given():
    text = (TF / "drill" / "main.tf").read_text(encoding="utf-8")
    assert re.search(r'variable "vpc_id" \{[^}]*default\s*=\s*""', text, re.S)
    assert re.search(r'variable "subnet_ids" \{[^}]*default\s*=\s*\[\]', text, re.S)
    assert 'data "aws_vpc" "default"' in text and "default = true" in text
    assert "default-for-az" in text
    # every resource uses the resolved network, never the raw variables
    body = text.split('variable "subnet_ids"')[1]
    assert "var.vpc_id" not in body.split("locals {", 1)[1].split("}", 1)[1]
    for ref in ("local.vpc_id", "local.subnet_ids[0]", "local.subnet_ids[1]"):
        assert ref in text
    example = (TF / "drill" / "terraform.tfvars.example").read_text(encoding="utf-8")
    assert re.search(r'^#\s*vpc_id', example, re.M) and re.search(r'^#\s*subnet_ids', example, re.M)
