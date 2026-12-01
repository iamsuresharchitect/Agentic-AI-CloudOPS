import json

import boto3
import pytest
from moto import mock_aws

from cloudops.agent.brain import ScriptedBrain
from cloudops.aws.sessions import SessionFactory
from cloudops.handlers import common
from cloudops.models import AgentResult
from cloudops.security import sign
from cloudops.store import StateStore
from tests.handlers.fakes import FakeSfn, FakeSnowClient, incident

SECRET = b"hmac-secret"
TECHOPS = "TechOPS Server Engineer Team"


class Env:
    pass


@pytest.fixture
def env(settings):
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName=settings.state_table, KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                         AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
                         BillingMode="PAY_PER_REQUEST")
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=settings.transcript_bucket)
        ssm = boto3.client("ssm", region_name="us-east-1")
        ssm.put_parameter(Name="/cloudops/execution_enabled", Value="true", Type="String")
        e = Env()
        e.settings, e.snow, e.sfn, e.ssm = settings, FakeSnowClient(), FakeSfn(), ssm
        e.store = StateStore(settings.state_table, settings.transcript_bucket)
        e.factory = SessionFactory(settings, boto3.Session(region_name="us-east-1"))
        e.snow.incidents["abc"] = incident()
        e.snow.members[TECHOPS] = {"eng-1"}
        e.snow.users["eng-1"] = "jane.engineer"
        e.brain_result = None
        e.deps = common.Deps(settings=settings, store=e.store, snow=e.snow, sfn=e.sfn, ssm=e.ssm, factory=e.factory,
                             brain=lambda: ScriptedBrain([], e.brain_result), hmac_secret=SECRET,
                             state_machine_arn="arn:aws:states:us-east-1:111111111111:stateMachine:cloudops",
                             poll_seconds=0, verify_window_seconds=1, recheck_seconds=0)
        common.set_deps(e.deps)
        yield e
        common.set_deps(None)


def signed(payload: dict, secret=SECRET, now=None) -> dict:
    body = json.dumps(payload)
    ts, sig = sign(body.encode(), secret, now=now)
    return {"headers": {"X-CloudOps-Timestamp": ts, "X-CloudOps-Signature": sig}, "body": body,
            "isBase64Encoded": False}


def result(**over) -> AgentResult:
    d = dict(summary="s", environment="Build", resources=[], checks=[], root_cause="rc", confidence="high",
             outcome="no_issue_found")
    d.update(over)
    return AgentResult(**d)
