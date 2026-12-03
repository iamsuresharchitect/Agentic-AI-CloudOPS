import boto3
import pytest
from moto import mock_aws

from cloudops.aws.sessions import SessionFactory, UnknownAccountError
from tests.conftest import BUILD_ACCT


@pytest.fixture
def factory(settings):
    with mock_aws():
        f = SessionFactory(settings, boto3.Session(region_name="us-east-1"))
        calls = []
        real = f._sts.assume_role

        def spy(**kw):
            calls.append(kw)
            return real(**kw)

        f._sts.assume_role = spy
        f.calls = calls
        yield f


def test_read_client_assumes_read_role(factory):
    factory.read_client("ec2", BUILD_ACCT, "us-east-1")
    assert factory.calls[-1]["RoleArn"] == f"arn:aws:iam::{BUILD_ACCT}:role/CloudOpsAgentReadOnly"
    assert factory.calls[-1]["RoleSessionName"] == "cloudops-read"


def test_unknown_account_rejected(factory):
    with pytest.raises(UnknownAccountError):
        factory.read_client("ec2", "999999999999", "us-east-1")


def test_fix_client_assumes_fix_role_with_incident_session_name(factory):
    factory.fix_client("ec2", BUILD_ACCT, "us-east-1", "INC0010001")
    assert factory.calls[-1]["RoleArn"] == f"arn:aws:iam::{BUILD_ACCT}:role/CloudOpsAgentFix"
    assert factory.calls[-1]["RoleSessionName"] == "cloudops-fix-INC0010001"


def test_session_name_sanitised_and_bounded(factory):
    factory.fix_client("ec2", BUILD_ACCT, "us-east-1", "bad id/with spaces" + "x" * 80)
    name = factory.calls[-1]["RoleSessionName"]
    assert len(name) <= 64 and " " not in name and "/" not in name


def test_read_credentials_cached_per_account(factory):
    factory.read_client("ec2", BUILD_ACCT, "us-east-1")
    factory.read_client("rds", BUILD_ACCT, "ap-southeast-1")
    assert len(factory.calls) == 1


def test_returned_client_targets_requested_region(factory):
    assert factory.read_client("ec2", BUILD_ACCT, "ap-southeast-1").meta.region_name == "ap-southeast-1"
