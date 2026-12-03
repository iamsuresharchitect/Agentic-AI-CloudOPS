import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from cloudops.tools.services import bedrock_usage, ecs_service_status, lambda_status, rds_status
from tests.conftest import BUILD_ACCT
from tests.tools.conftest import stub_service

R = "us-east-1"


def put_metric(aws, ns, name, dims, value, minutes_ago=10):
    aws.read_client("cloudwatch", BUILD_ACCT, R).put_metric_data(Namespace=ns, MetricData=[{
        "MetricName": name, "Dimensions": [{"Name": k, "Value": v} for k, v in dims.items()],
        "Timestamp": datetime.now(timezone.utc) - timedelta(minutes=minutes_ago), "Value": value}])


def test_ecs_service_status_keys(aws):
    ecs = aws.read_client("ecs", BUILD_ACCT, R)
    ecs.create_cluster(clusterName="c1")
    ecs.register_task_definition(family="web", containerDefinitions=[{"name": "web", "image": "nginx", "memory": 128}])
    ecs.create_service(cluster="c1", serviceName="web", taskDefinition="web", desiredCount=2)
    out = ecs_service_status(aws, BUILD_ACCT, R, "c1", "web")
    for k in ("running", "desired", "pending", "deployments", "events", "stopped_tasks"):
        assert k in out
    assert out["desired"] == 2


def test_ecs_stopped_task_reason_surfaces_oom(aws, monkeypatch):
    st = stub_service(monkeypatch, aws, "ecs")
    st.add_response("describe_services", {"services": [{
        "serviceName": "web", "runningCount": 0, "desiredCount": 2, "pendingCount": 0,
        "deployments": [{"id": "d1", "status": "PRIMARY", "rolloutState": "IN_PROGRESS",
                         "createdAt": datetime.now(timezone.utc)}],
        "events": [{"message": "service web has started 1 tasks", "createdAt": datetime.now(timezone.utc)}]}]})
    st.add_response("list_tasks", {"taskArns": ["arn:aws:ecs:us-east-1:111111111111:task/c1/t1"]})
    st.add_response("describe_tasks", {"tasks": [{
        "taskArn": "arn:aws:ecs:us-east-1:111111111111:task/c1/t1",
        "stoppedReason": "OutOfMemoryError: Container killed due to memory usage",
        "containers": [{"name": "web", "exitCode": 137}], "stoppedAt": datetime.now(timezone.utc)}]})
    out = ecs_service_status(aws, BUILD_ACCT, R, "c1", "web")
    assert "OutOfMemory" in out["stopped_tasks"][0]["stopped_reason"]
    assert out["stopped_tasks"][0]["exit_codes"] == [137]


def test_rds_free_storage_from_metric(aws):
    aws.read_client("rds", BUILD_ACCT, R).create_db_instance(
        DBInstanceIdentifier="db1", DBInstanceClass="db.t3.micro", Engine="postgres",
        MasterUsername="u", MasterUserPassword="password123", AllocatedStorage=20)
    put_metric(aws, "AWS/RDS", "FreeStorageSpace", {"DBInstanceIdentifier": "db1"}, 1.5 * 1024 ** 3)
    out = rds_status(aws, BUILD_ACCT, R, "db1")
    assert out["free_storage_gb"] == pytest.approx(1.5)
    assert out["allocated_gb"] == 20 and out["status"] == "available"


def _zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.py", "def handler(e, c):\n    return 1\n")
    return buf.getvalue()


def test_lambda_throttles_counted(aws):
    iam = aws.read_client("iam", BUILD_ACCT, R)
    role = iam.create_role(RoleName="fn", AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": []}))["Role"]["Arn"]
    aws.read_client("lambda", BUILD_ACCT, R).create_function(
        FunctionName="orders", Runtime="python3.12", Role=role, Handler="index.handler",
        Code={"ZipFile": _zip()}, Timeout=30, MemorySize=256)
    put_metric(aws, "AWS/Lambda", "Throttles", {"FunctionName": "orders"}, 7)
    put_metric(aws, "AWS/Lambda", "Throttles", {"FunctionName": "orders"}, 5, minutes_ago=20)
    out = lambda_status(aws, BUILD_ACCT, R, "orders")
    assert out["throttles_1h"] == 12 and out["timeout_s"] == 30 and out["memory_mb"] == 256
    assert out["reserved_concurrency"] is None


def test_bedrock_usage_counts_throttles(aws):
    put_metric(aws, "AWS/Bedrock", "InvocationThrottles", {"ModelId": "m1"}, 4)
    out = bedrock_usage(aws, BUILD_ACCT, R, "m1")
    assert out["throttles_1h"] == 4 and out["invocations_1h"] == 0
