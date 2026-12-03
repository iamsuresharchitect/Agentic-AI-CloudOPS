import boto3
import pytest
from moto import mock_aws

from cloudops.store import StateStore


@pytest.fixture
def store():
    with mock_aws():
        yield make_store()


def make_store():
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    ddb.create_table(TableName="t", KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
                     AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}], BillingMode="PAY_PER_REQUEST")
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="cloudops-test")
    return StateStore("t", "cloudops-test")


def test_start_if_absent_only_once(store):
    assert store.start_if_absent("s1", "INC1", "exec-1") is True
    assert store.start_if_absent("s1", "INC1", "exec-2") is False
    assert store.get("s1").execution_name == "exec-1"


def test_take_wait_is_single_use(store):
    store.start_if_absent("s1", "INC1", "e")
    store.set_wait("s1", "approval", "tok", proposal_id="p1", action_hash="h1", proposal=[{"a": 1}], proposal_sys_id="pf")
    assert store.take_wait("s1", "approval", proposal_id="p1", action_hash="h1").task_token == "tok"
    assert store.take_wait("s1", "approval", proposal_id="p1", action_hash="h1") is None


def test_take_wait_requires_matching_proposal_and_hash(store):
    store.start_if_absent("s1", "INC1", "e")
    store.set_wait("s1", "approval", "tok", proposal_id="p2", action_hash="h2", proposal=[], proposal_sys_id="pf")
    assert store.take_wait("s1", "approval", proposal_id="p1", action_hash="h2") is None
    assert store.take_wait("s1", "approval", proposal_id="p2", action_hash="hX") is None
    assert store.take_wait("s1", "clarification") is None
    assert store.get("s1").proposal_id == "p2"  # proposal itself is kept for execute


def test_consume_rate_limit(store):
    assert [store.consume_rate("arn:x", "2026-12-01", 3) for _ in range(4)] == [True, True, True, False]
    assert store.consume_rate("arn:x", "2026-12-02", 3) is True


def test_transcript_round_trip(store):
    key = store.put_transcript("s1", "exec-1", {"messages": []})
    assert key.startswith("s3://cloudops-test/transcripts/s1/exec-1")


def test_update_and_finish(store):
    store.start_if_absent("s1", "INC1", "e")
    store.update("s1", attempts=2, last_result={"x": 1})
    store.finish("s1", "done")
    st = store.get("s1")
    assert st.attempts == 2 and st.last_result == {"x": 1} and st.status == "done"
