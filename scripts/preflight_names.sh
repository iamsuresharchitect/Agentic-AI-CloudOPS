#!/usr/bin/env bash
# Read-only check, run BEFORE the first deploy: lists any existing AWS resource with the exact name
# this solution would create (other deployments such as cloudops-poc-* do not match).
#     bash scripts/preflight_names.sh <home-region> [other regions...]
#     bash scripts/preflight_names.sh ap-south-1 ap-southeast-1 us-east-1 eu-central-1
# "CLEAR" for every line means nothing clashes. Terraform never takes over an existing resource:
# a clash makes the deploy fail with "already exists", but it is better to know first.
set -u
home="${1:?usage: preflight_names.sh <home-region> [other regions...]}"
acct=$(aws sts get-caller-identity --query Account --output text) || exit 1
found=0
report() {  # $1 = label, $2 = command output (empty means clear)
  if [ -n "$2" ] && [ "$2" != "None" ]; then echo "CLASH  $1: $2"; found=1; else echo "CLEAR  $1"; fi
}
q() { aws "$@" --output text 2>/dev/null | tr '\t\n' '  ' | sed 's/ *$//'; }

echo "Account $acct, home region $home"
# Global
report "IAM roles" "$(q iam list-roles --query "Roles[?contains(['CloudOpsAgentRole','CloudOpsExecutorRole','CloudOpsWorkflowRole','CloudOpsAgentReadOnly','CloudOpsAgentFix'],RoleName)].RoleName")"
report "S3 buckets" "$(q s3api list-buckets --query "Buckets[?Name=='cloudops-tfstate-$acct-$home' || Name=='cloudops-transcripts-$acct-$home'].Name")"
# Home region (the agent stack)
r="--region $home"
fns="'cloudops-intake','cloudops-approval-callback','cloudops-investigate','cloudops-ask-caller','cloudops-request-approval','cloudops-mark-expired','cloudops-closeout','cloudops-execution-failed','cloudops-execute'"
docs="'CloudOps-Diag-TopProcesses','CloudOps-Diag-DiskUsage','CloudOps-Diag-ServiceStatus','CloudOps-Diag-RecentSystemLogs','CloudOps-Diag-Connectivity','CloudOps-Fix-CleanupDisk','CloudOps-Fix-ExtendFilesystem','CloudOps-Fix-RestartService'"
report "Lambda functions"           "$(q lambda list-functions $r --query "Functions[?contains([$fns],FunctionName)].FunctionName")"
report "State machine cloudops-incident" "$(q stepfunctions list-state-machines $r --query "stateMachines[?name=='cloudops-incident'].name")"
report "DynamoDB cloudops-incidents" "$(q dynamodb list-tables $r --query "TableNames[?@=='cloudops-incidents']")"
report "API Gateway cloudops-agent" "$(q apigateway get-rest-apis $r --query "items[?name=='cloudops-agent'].id")"
report "WAF cloudops-api"           "$(q wafv2 list-web-acls --scope REGIONAL $r --query "WebACLs[?Name=='cloudops-api'].Name")"
report "Secrets cloudops/servicenow, cloudops/hmac" "$(q secretsmanager list-secrets $r --query "SecretList[?Name=='cloudops/servicenow' || Name=='cloudops/hmac'].Name")"
report "SSM parameter /cloudops/execution_enabled" "$(q ssm get-parameters --names /cloudops/execution_enabled $r --query "Parameters[].Name")"
report "SNS topic cloudops-alerts"  "$(q sns list-topics $r --query "Topics[?ends_with(TopicArn,':cloudops-alerts')].TopicArn")"
report "Dashboard cloudops-agent"   "$(q cloudwatch list-dashboards $r --dashboard-name-prefix cloudops-agent --query "DashboardEntries[?DashboardName=='cloudops-agent'].DashboardName")"
report "Alarms"                     "$(q cloudwatch describe-alarms $r --alarm-names cloudops-workflow-failures cloudops-lambda-errors cloudops-lambda-throttles cloudops-bedrock-throttles --query "MetricAlarms[].AlarmName")"
report "Log groups /cloudops/lambda/*" "$(q logs describe-log-groups $r --log-group-name-prefix /cloudops/lambda/ --query "logGroups[].logGroupName")"
report "EventBridge rule cloudops-workflow-ended" "$(q events list-rules $r --name-prefix cloudops-workflow-ended --query "Rules[?Name=='cloudops-workflow-ended'].Name")"
# Every managed region (the SSM documents)
for reg in "$@"; do
  report "SSM documents in $reg" "$(q ssm list-documents --region "$reg" --filters Key=Owner,Values=Self --query "DocumentIdentifiers[?contains([$docs],Name)].Name")"
done
echo
if [ $found -eq 0 ]; then echo "No clashes: safe to deploy."
else echo "Clashes found: these names already exist in this account. Do not deploy until you know which deployment owns them."; exit 2; fi
