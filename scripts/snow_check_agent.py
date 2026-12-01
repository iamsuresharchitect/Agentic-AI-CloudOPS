"""Check that the agent's OAuth client (AWS secret cloudops/servicenow) can reach ServiceNow. Never prints secrets.
Usage: AWS_PROFILE=... python scripts/snow_check_agent.py <instance-url> [region]"""
import json
import sys

import boto3
import httpx

from cloudops.snow.client import ServiceNowClient

url, region = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "ap-south-1")
s = json.loads(boto3.client("secretsmanager", region_name=region).get_secret_value(
    SecretId="cloudops/servicenow")["SecretString"])
snow = ServiceNowClient(url, s["client_id"], s["client_secret"])
try:
    snow._fetch_token()
    print("OAuth token: OK")
except httpx.HTTPStatusError as e:
    sys.exit(f"OAuth token FAILED: HTTP {e.response.status_code}")
checks = [
    ("agent user", "sys_user", "user_name=cloudops.agent", "user_name"),
    ("TechOPS group", "sys_user_group", "name=TechOPS Server Engineer Team", "name"),
    ("read incidents", "incident", "ORDERBYDESCsys_created_on", "number"),
    ("group membership lookup", "sys_user_grmember", "group.name=TechOPS Server Engineer Team", "user"),
]
ok = True
for label, table, query, fields in checks:
    try:
        rows = snow._req("GET", f"/api/now/table/{table}",
                         params={"sysparm_query": query, "sysparm_fields": fields, "sysparm_limit": "1"})["result"]
        print(f"{label}: {'OK' if rows else 'NO ROWS (check setup)'}")
        ok &= bool(rows)
    except httpx.HTTPStatusError as e:
        print(f"{label}: HTTP {e.response.status_code}")
        ok = False
sys.exit(0 if ok else 1)
