import io
import json
import zipfile

import pytest
from pydantic import ValidationError

from cloudops.actions.catalogue import CATALOGUE, get_action, validate_proposal
from cloudops.actions.ec2 import NoParams
from cloudops.actions.services import (CountParams, ConcurrencyParams, MemoryParams, StorageParams,
                                       TimeoutParams)
from cloudops.models import ProposedAction, ResourceRef
from tests.actions.conftest import BUILD_ACCT, R


def ref(service, arn):
    return ResourceRef(account_id=BUILD_ACCT, region=R, service=service, arn=arn)


@pytest.fixture
def ecs_svc(aws):
    ecs = aws.read_client("ecs", BUILD_ACCT, R)
    ecs.create_cluster(clusterName="c1")
    ecs.register_task_definition(family="web", containerDefinitions=[{"name": "web", "image": "nginx", "memory": 128}])
    arn = ecs.create_service(cluster="c1", serviceName="web", taskDefinition="web", desiredCount=2)["service"]["serviceArn"]
    return ref("ecs", arn)


def _db(aws, name="db1", multi_az=False, size=100):
    db = aws.read_client("rds", BUILD_ACCT, R).create_db_instance(
        DBInstanceIdentifier=name, DBInstanceClass="db.t3.micro", Engine="postgres", MasterUsername="u",
        MasterUserPassword="password123", AllocatedStorage=size, MultiAZ=multi_az)["DBInstance"]
    return ref("rds", db["DBInstanceArn"])


def _fn(aws):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.py", "def handler(e, c):\n    return 1\n")
    role = aws.read_client("iam", BUILD_ACCT, R).create_role(
        RoleName="fn", AssumeRolePolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": []}))["Role"]["Arn"]
    arn = aws.read_client("lambda", BUILD_ACCT, R).create_function(
        FunctionName="orders", Runtime="python3.12", Role=role, Handler="index.handler",
        Code={"ZipFile": buf.getvalue()}, Timeout=30, MemorySize=256)["FunctionArn"]
    return ref("lambda", arn)


def test_service_actions_registered():
    assert {"ecs.force_new_deployment", "ecs.set_desired_count", "rds.reboot", "rds.failover",
            "rds.increase_storage", "lambda.set_reserved_concurrency", "lambda.set_timeout",
            "lambda.set_memory"} <= set(CATALOGUE)


# ECS
def test_force_new_deployment_execute_and_verify(aws, actx, ecs_svc, monkeypatch):
    spec = get_action("ecs.force_new_deployment")
    assert spec.precheck(actx, ecs_svc, NoParams()).ok
    assert spec.execute(actx, ecs_svc, NoParams()).ok
    import cloudops.actions.services as s
    monkeypatch.setattr(s, "_ecs_service", lambda ctx, ref: {
        "desiredCount": 2, "runningCount": 2, "deployments": [{"status": "PRIMARY", "rolloutState": "COMPLETED"}]})
    assert spec.verify(actx, ecs_svc, NoParams()).ok


def test_ecs_verify_fails_while_rollout_in_progress(aws, actx, ecs_svc):
    actx.verify_window_seconds = 0
    v = get_action("ecs.force_new_deployment").verify(actx, ecs_svc, NoParams())
    assert not v.ok and "running=0" in v.evidence


def test_desired_count_bounded_by_precheck(aws, actx, ecs_svc):
    assert not get_action("ecs.set_desired_count").precheck(actx, ecs_svc, CountParams(desired_count=10)).ok


def test_desired_count_execute(aws, actx, ecs_svc):
    spec = get_action("ecs.set_desired_count")
    p = CountParams(desired_count=4)
    assert spec.precheck(actx, ecs_svc, p).ok and spec.execute(actx, ecs_svc, p).ok
    svc = aws.read_client("ecs", BUILD_ACCT, R).describe_services(cluster="c1", services=["web"])["services"][0]
    assert svc["desiredCount"] == 4


def test_desired_count_must_be_positive(settings, ecs_svc):
    with pytest.raises(ValidationError):
        validate_proposal(ProposedAction(action_id="ecs.set_desired_count", target=ecs_svc,
                                         params={"desired_count": 0}), settings)


# RDS
def test_failover_blocked_for_single_az(aws, actx):
    assert not get_action("rds.failover").precheck(actx, _db(aws), NoParams()).ok


def test_rds_reboot_execute_and_verify(aws, actx):
    db = _db(aws)
    spec = get_action("rds.reboot")
    assert spec.precheck(actx, db, NoParams()).ok and spec.execute(actx, db, NoParams()).ok
    assert spec.verify(actx, db, NoParams()).ok


def test_storage_increase_bounded(aws, actx):
    r = get_action("rds.increase_storage").precheck(actx, _db(aws, size=100), StorageParams(new_allocated_gb=1000))
    assert not r.ok and "1.5x" in r.reason


def test_storage_increase_execute(aws, actx):
    db = _db(aws, size=100)
    spec, p = get_action("rds.increase_storage"), StorageParams(new_allocated_gb=150)
    assert spec.precheck(actx, db, p).ok and spec.execute(actx, db, p).ok
    assert spec.verify(actx, db, p).ok


# Lambda
def test_lambda_timeout_bounds(settings):
    with pytest.raises(ValidationError):
        TimeoutParams(seconds=901)
    with pytest.raises(ValidationError):
        MemoryParams(mb=64)
    with pytest.raises(ValidationError):
        ConcurrencyParams(value=0)


def test_lambda_set_timeout_execute_and_verify(aws, actx):
    fn = _fn(aws)
    spec, p = get_action("lambda.set_timeout"), TimeoutParams(seconds=120)
    assert spec.precheck(actx, fn, p).ok and spec.execute(actx, fn, p).ok
    assert aws.read_client("lambda", BUILD_ACCT, R).get_function_configuration(FunctionName="orders")["Timeout"] == 120
    assert spec.verify(actx, fn, p).ok


def test_lambda_timeout_precheck_blocks_no_change(aws, actx):
    assert not get_action("lambda.set_timeout").precheck(actx, _fn(aws), TimeoutParams(seconds=30)).ok


def test_lambda_set_memory_execute(aws, actx):
    fn = _fn(aws)
    assert get_action("lambda.set_memory").execute(actx, fn, MemoryParams(mb=512)).ok


def test_lambda_reserved_concurrency_execute(aws, actx):
    fn = _fn(aws)
    spec, p = get_action("lambda.set_reserved_concurrency"), ConcurrencyParams(value=50)
    assert spec.execute(actx, fn, p).ok
    assert spec.verify(actx, fn, p).ok


def test_remove_reserved_concurrency_registered_with_no_params():
    from cloudops.actions.catalogue import CATALOGUE
    spec = CATALOGUE["lambda.remove_reserved_concurrency"]
    assert list(spec.params_model.model_fields) == [] and spec.service == "lambda"


def test_remove_reserved_concurrency_precheck_blocks_when_no_reservation(aws, actx):
    fn = _fn(aws)
    r = get_action("lambda.remove_reserved_concurrency").precheck(actx, fn, NoParams())
    assert not r.ok and "no reserved concurrency" in r.reason


def test_remove_reserved_concurrency_execute_and_verify(aws, actx):
    fn = _fn(aws)
    aws.read_client("lambda", BUILD_ACCT, R).put_function_concurrency(FunctionName="orders", ReservedConcurrentExecutions=0)
    spec = get_action("lambda.remove_reserved_concurrency")
    assert spec.precheck(actx, fn, NoParams()).ok
    assert spec.execute(actx, fn, NoParams()).ok
    conc = aws.read_client("lambda", BUILD_ACCT, R).get_function_concurrency(FunctionName="orders")
    assert conc.get("ReservedConcurrentExecutions") is None
    assert spec.verify(actx, fn, NoParams()).ok


def test_set_reserved_concurrency_precheck_respects_account_minimum(aws, actx, monkeypatch):
    import cloudops.actions.services as s
    fn = _fn(aws)
    monkeypatch.setattr(s, "_account_unreserved", lambda ctx, ref: 10)  # new/free-tier account: 10 total, 10 minimum
    r = get_action("lambda.set_reserved_concurrency").precheck(actx, fn, ConcurrencyParams(value=10))
    assert not r.ok and "below the AWS minimum of 10" in r.reason and "remove_reserved_concurrency" in r.reason
