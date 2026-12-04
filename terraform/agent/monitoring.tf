# Monitoring for the agent itself: alarms -> SNS (email), a dashboard, and log retention.

resource "aws_sns_topic" "alerts" {
  name = "cloudops-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/cloudops/lambda/${replace(each.key, "_", "-")}"
  retention_in_days = var.log_retention_days
}

locals {
  fn_names = { for k, f in aws_lambda_function.fn : k => f.function_name }
}

resource "aws_cloudwatch_metric_alarm" "workflow_failures" {
  alarm_name          = "cloudops-workflow-failures"
  alarm_description   = "A CloudOps incident workflow failed, timed out or was aborted. The ticket was handed to TechOPS; check Step Functions."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  metric_query {
    id          = "total"
    expression  = "failed + timedout + aborted"
    label       = "Workflow failures"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = { failed = "ExecutionsFailed", timedout = "ExecutionsTimedOut", aborted = "ExecutionsAborted" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/States"
        metric_name = metric_query.value
        dimensions  = { StateMachineArn = aws_sfn_state_machine.workflow.arn }
        period      = 300
        stat        = "Sum"
      }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  alarm_name          = "cloudops-lambda-errors"
  alarm_description   = "One or more CloudOps agent Lambda functions returned errors. Check /cloudops/lambda/* logs."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  metric_query {
    id          = "total"
    expression  = "SUM(METRICS())"
    label       = "Lambda errors (all agent functions)"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = local.fn_names
    content {
      id = "e_${metric_query.key}"
      metric {
        namespace   = "AWS/Lambda"
        metric_name = "Errors"
        dimensions  = { FunctionName = metric_query.value }
        period      = 300
        stat        = "Sum"
      }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "lambda_throttles" {
  alarm_name          = "cloudops-lambda-throttles"
  alarm_description   = "CloudOps agent Lambda functions were throttled (account concurrency limit)."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  metric_query {
    id          = "total"
    expression  = "SUM(METRICS())"
    label       = "Lambda throttles (all agent functions)"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = local.fn_names
    content {
      id = "t_${metric_query.key}"
      metric {
        namespace   = "AWS/Lambda"
        metric_name = "Throttles"
        dimensions  = { FunctionName = metric_query.value }
        period      = 300
        stat        = "Sum"
      }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "bedrock_throttles" {
  alarm_name          = "cloudops-bedrock-throttles"
  alarm_description   = "Amazon Bedrock throttled the agent's model; investigations may hand over. Check Bedrock quotas."
  namespace           = "AWS/Bedrock"
  metric_name         = "InvocationThrottles"
  dimensions          = { ModelId = local.model_id }
  statistic           = "Sum"
  period              = 300
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_dashboard" "agent" {
  dashboard_name = "cloudops-agent"
  dashboard_body = jsonencode({
    widgets = [
      {
        type = "metric", x = 0, y = 0, width = 12, height = 6
        properties = {
          title = "Incident workflows", region = var.region, stat = "Sum", period = 300
          metrics = [for m in ["ExecutionsStarted", "ExecutionsSucceeded", "ExecutionsFailed", "ExecutionsTimedOut"] :
          ["AWS/States", m, "StateMachineArn", aws_sfn_state_machine.workflow.arn]]
        }
      },
      {
        type = "metric", x = 12, y = 0, width = 12, height = 6
        properties = {
          title   = "Lambda errors", region = var.region, stat = "Sum", period = 300
          metrics = [for k, n in local.fn_names : ["AWS/Lambda", "Errors", "FunctionName", n]]
        }
      },
      {
        type = "metric", x = 0, y = 6, width = 12, height = 6
        properties = {
          title = "Nova (Bedrock) calls, throttles, latency", region = var.region, period = 300
          metrics = [
            ["AWS/Bedrock", "Invocations", "ModelId", local.model_id, { stat = "Sum" }],
            ["AWS/Bedrock", "InvocationThrottles", "ModelId", local.model_id, { stat = "Sum" }],
            ["AWS/Bedrock", "InvocationLatency", "ModelId", local.model_id, { stat = "p90", yAxis = "right" }]
          ]
        }
      },
      {
        type = "metric", x = 12, y = 6, width = 12, height = 6
        properties = {
          title = "API firewall (ServiceNow only)", region = var.region, stat = "Sum", period = 300
          metrics = [
            ["AWS/WAFV2", "AllowedRequests", "WebACL", aws_wafv2_web_acl.api.name, "Region", var.region, "Rule", "ALL"],
            ["AWS/WAFV2", "BlockedRequests", "WebACL", aws_wafv2_web_acl.api.name, "Region", var.region, "Rule", "ALL"]
          ]
        }
      },
      {
        type = "metric", x = 0, y = 12, width = 24, height = 6
        properties = {
          title   = "Investigation duration (p90, ms)", region = var.region, stat = "p90", period = 300
          metrics = [["AWS/Lambda", "Duration", "FunctionName", local.fn_names["investigate"]]]
        }
      }
    ]
  })
}
