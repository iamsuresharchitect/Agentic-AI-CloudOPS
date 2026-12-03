import pytest

from cloudops.actions.catalogue import ActionContext
from cloudops.models import ProposedAction, ResourceRef
from tests.conftest import BUILD_ACCT
from tests.tools.conftest import FakeSSM, aws, make_instance  # noqa: F401  (re-export fixtures)

R = "us-east-1"


@pytest.fixture
def ssm_fake(aws, monkeypatch):
    """FakeSSM for both read and fix clients."""
    ssm = FakeSSM()
    real_read, real_fix = aws.read_client, aws.fix_client
    monkeypatch.setattr(aws, "read_client", lambda s, a, r: ssm if s == "ssm" else real_read(s, a, r))
    monkeypatch.setattr(aws, "fix_client", lambda s, a, r, i: ssm if s == "ssm" else real_fix(s, a, r, i))
    return ssm


@pytest.fixture
def actx(aws, settings):
    return ActionContext(factory=aws, settings=settings, incident_sys_id="INC0010001",
                         verify_window_seconds=5, poll_seconds=0, recheck_seconds=0)


def ec2_ref(instance_id, account=BUILD_ACCT, region=R):
    return ResourceRef(account_id=account, region=region, service="ec2",
                       arn=f"arn:aws:ec2:{region}:{account}:instance/{instance_id}")


def proposed(action_id, params, target=None):
    return ProposedAction(action_id=action_id, target=target or ec2_ref("i-0123456789abcdef0"), params=params)


def diag_output(status_line):
    return {"Status": "Success", "StandardOutputContent": status_line + "\n", "StandardErrorContent": ""}
