#!/usr/bin/env bash
# Store the ServiceNow OAuth client (client credentials grant) in AWS Secrets Manager secret cloudops/servicenow.
# The secret is read at a hidden prompt and passed via a temp file that is deleted immediately.
# Usage: bash scripts/store_snow_secret.sh [region]
set -euo pipefail
REGION="${1:-${AWS_REGION:-ap-south-1}}"
read -rp "Paste the Client ID: " CID
CID="$(echo -n "$CID" | tr -d '[:space:]')"
[[ "$CID" =~ ^[A-Za-z0-9]{20,64}$ ]] || { echo "That does not look like a ServiceNow Client ID. Nothing was stored." >&2; exit 1; }
read -rsp "Paste the Client secret (hidden): " SECRET; echo
[ -n "$SECRET" ] || { echo "Empty secret. Nothing was stored." >&2; exit 1; }
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
CID="$CID" SECRET="$SECRET" python3 -c 'import json,os,sys; json.dump({"client_id": os.environ["CID"], "client_secret": os.environ["SECRET"].strip()}, sys.stdout)' > "$TMP"
unset SECRET
if [ "${DRY_RUN:-}" = "1" ]; then echo "dry run: would store $(python3 -c 'import json,sys; print(sorted(json.load(open(sys.argv[1]))))' "$TMP")"; exit 0; fi
aws secretsmanager put-secret-value --secret-id cloudops/servicenow --secret-string "file://$TMP" --region "$REGION" \
  --query "{Name:Name,VersionId:VersionId}" --output table && echo "Stored."
