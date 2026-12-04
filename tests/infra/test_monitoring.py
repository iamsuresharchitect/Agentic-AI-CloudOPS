import re

from tests.infra.conftest import TF

A = TF / "agent"


def mon():
    return (A / "monitoring.tf").read_text(encoding="utf-8")


def test_alert_topic_and_optional_email_subscription():
    t = mon()
    assert 'resource "aws_sns_topic" "alerts"' in t and 'name = "cloudops-alerts"' in t
    assert re.search(r'resource "aws_sns_topic_subscription" "email" \{\s*count\s*= var.alert_email == "" \? 0 : 1', t)
    assert 'variable "alert_email"' in (A / "variables.tf").read_text(encoding="utf-8")


def test_workflow_failures_alarm():
    t = mon()
    for metric in ("ExecutionsFailed", "ExecutionsTimedOut", "ExecutionsAborted"):
        assert metric in t
    assert "aws_sfn_state_machine.workflow.arn" in t


def test_lambda_errors_and_throttles_alarms_cover_every_function():
    t = mon()
    assert 'resource "aws_cloudwatch_metric_alarm" "lambda_errors"' in t
    assert 'resource "aws_cloudwatch_metric_alarm" "lambda_throttles"' in t
    assert "for_each = aws_lambda_function.fn" in t or "aws_lambda_function.fn" in t


def test_bedrock_throttling_alarm_uses_configured_model():
    t = mon()
    assert "InvocationThrottles" in t and "local.model_id" in t


def test_every_alarm_notifies_the_topic():
    t = mon()
    alarms = re.findall(r'resource "aws_cloudwatch_metric_alarm" "(\w+)" \{(.*?)\n\}', t, re.S)
    assert len(alarms) >= 4
    assert all("alarm_actions" in body and "aws_sns_topic.alerts.arn" in body for _, body in alarms)


def test_dashboard_exists():
    assert 'resource "aws_cloudwatch_dashboard" "agent"' in mon()


def test_lambda_logs_have_retention():
    t = mon()
    lam = (A / "lambda.tf").read_text(encoding="utf-8")
    assert 'resource "aws_cloudwatch_log_group" "fn"' in t and "retention_in_days = var.log_retention_days" in t
    assert "logging_config" in lam and "aws_cloudwatch_log_group.fn[each.key].name" in lam
