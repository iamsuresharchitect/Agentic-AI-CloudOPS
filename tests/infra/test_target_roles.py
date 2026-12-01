import pytest

from tests.cfn import load


@pytest.fixture(scope="module")
def roles():
    return load("infra/target/roles.yaml")["Resources"]


def _role(roles, name):
    return next(r["Properties"] for r in roles.values()
                if r["Type"] == "AWS::IAM::Role" and r["Properties"]["RoleName"] == name)


def _principals(props):
    return [s["Principal"]["AWS"] for s in props["AssumeRolePolicyDocument"]["Statement"]]


def _statements(props):
    return [s for p in props.get("Policies", []) for s in p["PolicyDocument"]["Statement"]]


def test_fix_role_trusts_only_executor(roles):
    assert _principals(_role(roles, "CloudOpsAgentFix")) == [
        {"Fn::Sub": "arn:aws:iam::${AgentAccountId}:role/${ExecutorRoleName}"}]


def test_read_role_trusts_agent_and_executor(roles):
    p = _principals(_role(roles, "CloudOpsAgentReadOnly"))
    assert p == [[{"Fn::Sub": "arn:aws:iam::${AgentAccountId}:role/${AgentRoleName}"},
                  {"Fn::Sub": "arn:aws:iam::${AgentAccountId}:role/${ExecutorRoleName}"}]]


def _send_command_resources(props):
    out = []
    for s in _statements(props):
        acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        if s["Effect"] == "Allow" and "ssm:SendCommand" in acts:
            out += s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]]
    return [str(r) for r in out]


def test_read_role_cannot_run_fix_documents(roles):
    res = _send_command_resources(_role(roles, "CloudOpsAgentReadOnly"))
    assert res and all("CloudOps-Fix" not in r for r in res) and any("CloudOps-Diag-*" in r for r in res)


def test_fix_role_runs_only_fix_documents(roles):
    res = _send_command_resources(_role(roles, "CloudOpsAgentFix"))
    docs = [r for r in res if ":document/" in r]
    assert docs and all("CloudOps-Fix-*" in r for r in docs)


def test_read_role_denies_data_reads(roles):
    denies = [a for s in _statements(_role(roles, "CloudOpsAgentReadOnly")) if s["Effect"] == "Deny"
              for a in (s["Action"] if isinstance(s["Action"], list) else [s["Action"]])]
    assert {"s3:GetObject", "secretsmanager:GetSecretValue", "ssm:GetParameter*"} <= set(denies)


def test_fix_role_has_no_wildcard_actions(roles):
    for s in _statements(_role(roles, "CloudOpsAgentFix")):
        acts = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        assert all("*" not in a for a in acts)
        assert not any(a.startswith(("iam:", "ec2:Terminate", "rds:Delete", "s3:")) for a in acts)
