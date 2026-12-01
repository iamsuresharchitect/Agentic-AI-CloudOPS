#!/usr/bin/env bash
# Deploy CloudOps target roles (once per account) and SSM documents (per region).
# Usage: deploy_targets.sh <aws-profile> <agent-account-id> <allowed-services-csv> <region> [<region> ...]
set -euo pipefail
profile=$1; agent=$2; services=$3; shift 3
here="$(cd "$(dirname "$0")/.." && pwd)"
aws cloudformation deploy --profile "$profile" --region "$1" --stack-name cloudops-agent-roles \
  --template-file "$here/target/roles.yaml" --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides "AgentAccountId=$agent"
for region in "$@"; do
  aws cloudformation deploy --profile "$profile" --region "$region" --stack-name cloudops-agent-ssm \
    --template-file "$here/target/ssm-documents.yaml" --parameter-overrides "AllowedServices=$services"
done
