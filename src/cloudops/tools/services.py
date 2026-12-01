"""Read-only ECS, RDS, Lambda and Bedrock tools."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from botocore.exceptions import ClientError

from cloudops.aws.sessions import SessionFactory

GB = 1024 ** 3


def _metric(f, account_id, region, namespace, name, dims, stat="Sum", hours=1):
    """Aggregate a metric over the last `hours`: Sum→total, Maximum→max, Average→mean, latest for others."""
    cw = f.read_client("cloudwatch", account_id, region)
    end = datetime.now(timezone.utc)
    pts = sorted(cw.get_metric_statistics(
        Namespace=namespace, MetricName=name, Dimensions=[{"Name": k, "Value": v} for k, v in dims.items()],
        StartTime=end - timedelta(hours=hours), EndTime=end, Period=60, Statistics=[stat])["Datapoints"],
        key=lambda p: p["Timestamp"])
    vals = [p[stat] for p in pts]
    if not vals:
        return 0.0 if stat == "Sum" else None
    if stat == "Sum":
        return sum(vals)
    if stat == "Maximum":
        return max(vals)
    if stat == "Average":
        return sum(vals) / len(vals)
    return vals[-1]


def _p95(f, account_id, region, namespace, name, dims):
    cw = f.read_client("cloudwatch", account_id, region)
    end = datetime.now(timezone.utc)
    try:
        pts = cw.get_metric_statistics(
            Namespace=namespace, MetricName=name, Dimensions=[{"Name": k, "Value": v} for k, v in dims.items()],
            StartTime=end - timedelta(hours=1), EndTime=end, Period=3600, ExtendedStatistics=["p95"])["Datapoints"]
    except (ClientError, NotImplementedError):
        return None
    vals = [p.get("ExtendedStatistics", {}).get("p95") for p in pts]
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def ecs_service_status(f: SessionFactory, account_id: str, region: str, cluster: str, service: str) -> dict:
    ecs = f.read_client("ecs", account_id, region)
    svc = ecs.describe_services(cluster=cluster, services=[service])["services"][0]
    stopped_arns = ecs.list_tasks(cluster=cluster, serviceName=service, desiredStatus="STOPPED").get("taskArns", [])[:10]
    stopped = ecs.describe_tasks(cluster=cluster, tasks=stopped_arns)["tasks"] if stopped_arns else []
    return {
        "cluster": cluster, "service": service,
        "running": svc.get("runningCount", 0), "desired": svc.get("desiredCount", 0),
        "pending": svc.get("pendingCount", 0),
        "deployments": [{"id": d.get("id"), "status": d.get("status"), "rollout_state": d.get("rolloutState"),
                         "task_definition": d.get("taskDefinition"), "created": str(d.get("createdAt"))}
                        for d in svc.get("deployments", [])],
        "events": [{"time": str(e.get("createdAt")), "message": e.get("message")} for e in svc.get("events", [])[:20]],
        "stopped_tasks": [{"task_arn": t["taskArn"], "stopped_reason": t.get("stoppedReason"),
                           "exit_codes": [c.get("exitCode") for c in t.get("containers", [])],
                           "stopped_at": str(t.get("stoppedAt"))} for t in stopped],
    }


def rds_status(f: SessionFactory, account_id: str, region: str, db_identifier: str) -> dict:
    rds = f.read_client("rds", account_id, region)
    db = rds.describe_db_instances(DBInstanceIdentifier=db_identifier)["DBInstances"][0]
    dims = {"DBInstanceIdentifier": db_identifier}
    free = _metric(f, account_id, region, "AWS/RDS", "FreeStorageSpace", dims, stat="Minimum")
    try:
        start = datetime.now(timezone.utc) - timedelta(hours=24)
        events = rds.describe_events(SourceIdentifier=db_identifier, SourceType="db-instance",
                                     StartTime=start)["Events"]
        recent = [{"time": str(e.get("Date")), "message": e.get("Message")} for e in events[-20:]]
    except (ClientError, NotImplementedError):
        recent = []
    return {
        "db_identifier": db_identifier, "status": db["DBInstanceStatus"], "engine": db.get("Engine"),
        "instance_class": db.get("DBInstanceClass"), "multi_az": db.get("MultiAZ", False),
        "allocated_gb": db.get("AllocatedStorage"),
        "free_storage_gb": round(free / GB, 3) if free is not None else None,
        "cpu_avg_1h": _metric(f, account_id, region, "AWS/RDS", "CPUUtilization", dims, stat="Average"),
        "connections_max_1h": _metric(f, account_id, region, "AWS/RDS", "DatabaseConnections", dims, stat="Maximum"),
        "recent_events": recent,
    }


def lambda_status(f: SessionFactory, account_id: str, region: str, function_name: str) -> dict:
    lam = f.read_client("lambda", account_id, region)
    cfg = lam.get_function_configuration(FunctionName=function_name)
    try:
        reserved = lam.get_function_concurrency(FunctionName=function_name).get("ReservedConcurrentExecutions")
    except (ClientError, NotImplementedError):
        reserved = None
    dims = {"FunctionName": function_name}
    return {
        "function_name": function_name, "runtime": cfg.get("Runtime"), "memory_mb": cfg.get("MemorySize"),
        "timeout_s": cfg.get("Timeout"), "reserved_concurrency": reserved, "last_modified": cfg.get("LastModified"),
        "errors_1h": _metric(f, account_id, region, "AWS/Lambda", "Errors", dims),
        "throttles_1h": _metric(f, account_id, region, "AWS/Lambda", "Throttles", dims),
        "invocations_1h": _metric(f, account_id, region, "AWS/Lambda", "Invocations", dims),
        "duration_p95_ms_1h": _p95(f, account_id, region, "AWS/Lambda", "Duration", dims),
    }


def bedrock_usage(f: SessionFactory, account_id: str, region: str, model_id: str | None) -> dict:
    dims = {"ModelId": model_id} if model_id else {}
    m = lambda name: _metric(f, account_id, region, "AWS/Bedrock", name, dims)  # noqa: E731
    return {
        "model_id": model_id, "invocations_1h": m("Invocations"), "throttles_1h": m("InvocationThrottles"),
        "client_errors_1h": m("InvocationClientErrors"), "server_errors_1h": m("InvocationServerErrors"),
        "note": "Quota increases need a person (Service Quotas request); the agent only diagnoses Bedrock issues.",
    }
