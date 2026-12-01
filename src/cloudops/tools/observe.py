"""Read-only observability tools: CloudWatch metrics, alarms, logs, AWS Health, recent changes."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from botocore.exceptions import ClientError

from cloudops.aws.sessions import SessionFactory

MAX_LOG_ROWS = 100


def _now() -> datetime:
    return datetime.now(timezone.utc)


def cloudwatch_metrics(f: SessionFactory, account_id: str, region: str, namespace: str, metric_name: str,
                       dimensions: dict[str, str], stat: str = "Average", period_minutes: int = 5,
                       lookback_hours: int = 3) -> dict:
    cw = f.read_client("cloudwatch", account_id, region)
    end = _now()
    resp = cw.get_metric_statistics(
        Namespace=namespace, MetricName=metric_name,
        Dimensions=[{"Name": k, "Value": v} for k, v in dimensions.items()],
        StartTime=end - timedelta(hours=lookback_hours), EndTime=end,
        Period=period_minutes * 60, Statistics=[stat])
    points = sorted(({"timestamp": p["Timestamp"].isoformat(), "value": p[stat]} for p in resp["Datapoints"]),
                    key=lambda p: p["timestamp"])
    values = [p["value"] for p in points]
    return {
        "namespace": namespace, "metric": metric_name, "stat": stat, "datapoints": points,
        "min": min(values) if values else None, "max": max(values) if values else None,
        "avg": sum(values) / len(values) if values else None, "latest": values[-1] if values else None,
    }


def cloudwatch_alarms(f: SessionFactory, account_id: str, region: str, resource_id: str) -> dict:
    cw = f.read_client("cloudwatch", account_id, region)
    alarms = []
    for page in cw.get_paginator("describe_alarms").paginate():
        for a in page["MetricAlarms"]:
            if any(d["Value"] == resource_id for d in a.get("Dimensions", [])):
                alarms.append({"name": a["AlarmName"], "state": a["StateValue"], "reason": a.get("StateReason"),
                               "metric": a.get("MetricName"), "threshold": a.get("Threshold")})
    return {"resource_id": resource_id, "alarms": alarms}


def logs_query(f: SessionFactory, account_id: str, region: str, log_group: str, query: str,
               lookback_minutes: int = 60) -> dict:
    logs = f.read_client("logs", account_id, region)
    end = _now()
    qid = logs.start_query(logGroupName=log_group, queryString=query,
                           startTime=int((end - timedelta(minutes=lookback_minutes)).timestamp()),
                           endTime=int(end.timestamp()), limit=MAX_LOG_ROWS)["queryId"]
    deadline = time.monotonic() + 30
    while True:
        res = logs.get_query_results(queryId=qid)
        if res["status"] in ("Complete", "Failed", "Cancelled", "Timeout") or time.monotonic() > deadline:
            break
        time.sleep(1)
    rows = [{c["field"]: c["value"] for c in row if not c["field"].startswith("@ptr")}
            for row in res.get("results", [])[:MAX_LOG_ROWS]]
    return {"log_group": log_group, "status": res["status"], "rows": rows}


def health_events(f: SessionFactory, account_id: str, region: str) -> dict:
    health = f.read_client("health", account_id, "us-east-1")
    try:
        events = health.describe_events(filter={"regions": [region], "eventStatusCodes": ["open", "upcoming"]})["events"]
    except ClientError as e:
        if e.response["Error"]["Code"] == "SubscriptionRequiredException":
            return {"events": [], "note": "AWS Health API not available on this support plan"}
        raise
    return {"events": [{"service": e.get("service"), "type": e.get("eventTypeCode"), "status": e.get("statusCode"),
                        "start": str(e.get("startTime"))} for e in events]}


def recent_changes(f: SessionFactory, account_id: str, region: str, resource_id: str | None,
                   lookback_hours: int = 24) -> dict:
    end = _now()
    start = end - timedelta(hours=lookback_hours)
    out: dict = {"cloudtrail": [], "deployments": [], "errors": []}
    ct = f.read_client("cloudtrail", account_id, region)
    attrs = ([{"AttributeKey": "ResourceName", "AttributeValue": resource_id}] if resource_id
             else [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}])
    try:
        events = ct.lookup_events(LookupAttributes=attrs, StartTime=start, EndTime=end, MaxResults=50)["Events"]
        out["cloudtrail"] = [{"event": e["EventName"], "time": str(e["EventTime"]), "user": e.get("Username"),
                              "resources": [r.get("ResourceName") for r in e.get("Resources", [])]}
                             for e in events if str(e.get("ReadOnly", "false")).lower() == "false"]
    except ClientError as e:
        out["errors"].append(f"cloudtrail: {e.response['Error']['Code']}")
    try:
        cd = f.read_client("codedeploy", account_id, region)
        ids = cd.list_deployments(createTimeRange={"start": start, "end": end}).get("deployments", [])[:20]
        if ids:
            for d in cd.batch_get_deployments(deploymentIds=ids)["deploymentsInfo"]:
                out["deployments"].append({"id": d["deploymentId"], "application": d.get("applicationName"),
                                           "group": d.get("deploymentGroupName"), "status": d.get("status"),
                                           "created": str(d.get("createTime"))})
    except ClientError as e:
        out["errors"].append(f"codedeploy: {e.response['Error']['Code']}")
    except Exception as e:  # moto / regions without CodeDeploy
        out["errors"].append(f"codedeploy: {type(e).__name__}")
    return out
