"""Check that the ServiceNow side of the CloudOps agent is installed (read-only).

Usage: python scripts/snow_smoke.py --instance https://devXXXX.service-now.com --user admin --password ...
"""
from __future__ import annotations

import argparse
import sys

import httpx

GROUP = "TechOPS Server Engineer Team"
CHECKS: list[tuple[str, str, str]] = [
    ("Table u_cloudops_proposed_fix", "sys_db_object", "name=u_cloudops_proposed_fix"),
    ("Incident field u_application", "sys_dictionary", "name=incident^element=u_application"),
    ("Incident field u_environment", "sys_dictionary", "name=incident^element=u_environment"),
    *[(f"Property {p}", "sys_properties", f"name={p}") for p in (
        "x_cloudops.intake_url", "x_cloudops.approval_url", "x_cloudops.hmac_secret", "x_cloudops.techops_group",
        "x_cloudops.trigger_category")],
    ("Script include CloudOpsAgentApi", "sys_script_include", "name=CloudOpsAgentApi"),
    ("Business rule CloudOps incident outbound", "sys_script", "name=CloudOps incident outbound"),
    ("UI action: Approve fix", "sys_ui_action", "table=incident^name=Approve fix"),
    ("UI action: Reject fix", "sys_ui_action", "table=incident^name=Reject fix"),
    ("Integration user cloudops.agent", "sys_user", "user_name=cloudops.agent"),
    (f"Group {GROUP}", "sys_user_group", f"name={GROUP}"),
]


def run_checks(http: httpx.Client) -> list[tuple[str, bool]]:
    results = []
    for label, table, query in CHECKS:
        r = http.get(f"/api/now/table/{table}", params={"sysparm_query": query, "sysparm_limit": "1",
                                                         "sysparm_fields": "sys_id"})
        r.raise_for_status()
        results.append((label, bool(r.json().get("result"))))
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    a = ap.parse_args()
    with httpx.Client(base_url=a.instance.rstrip("/"), auth=(a.user, a.password), timeout=30,
                      headers={"Accept": "application/json"}) as http:
        results = run_checks(http)
    for label, ok in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {label}")
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
