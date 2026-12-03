"""Show what the agent recorded for one incident (state, findings, proposal, execution).

Usage:  python scripts/show_incident.py INC0010001 [region]
Uses the current AWS credentials (e.g. $env:AWS_PROFILE).
"""
from __future__ import annotations

import json
import sys

import boto3
from boto3.dynamodb.conditions import Attr


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    number = sys.argv[1]
    region = sys.argv[2] if len(sys.argv) > 2 else None
    table = boto3.resource("dynamodb", region_name=region).Table("cloudops-incidents")
    items, kw = [], {"FilterExpression": Attr("number").eq(number)}
    while True:
        page = table.scan(**kw)
        items += page.get("Items", [])
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    if not items:
        print(f"No agent record for {number}.")
        return 1
    d = items[0]
    r = d.get("last_result") or {}
    print(f"{number}: state={d.get('status')} yielded={d.get('yielded')} attempts={d.get('attempts')}")
    print(f"outcome={r.get('outcome')} confidence={r.get('confidence')} category={r.get('justification_category')}")
    print(f"root cause: {r.get('root_cause')}")
    if r.get("justification"):
        print(f"justification: {r['justification']}")
    for c in r.get("checks", []):
        print(f"  [{c.get('result', '').upper()}] {c.get('name')}: {c.get('evidence')}")
    for a in r.get("proposed_actions", []):
        print(f"proposed: {a['action_id']} on {a['target']['arn']} params={json.dumps(a.get('params'), default=str)}")
    for e in d.get("execution") or []:
        print(f"executed: {json.dumps(e, default=str)}")
    if r.get("next_steps"):
        print("next steps: " + "; ".join(r["next_steps"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
