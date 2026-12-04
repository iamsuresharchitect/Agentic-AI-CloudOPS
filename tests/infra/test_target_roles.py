from tests.infra.conftest import TF

T = TF / "target" / "policies"
VARS = {"agent_account_id": "111111111111", "agent_role_name": "CloudOpsAgentRole",
        "executor_role_name": "CloudOpsExecutorRole", "account_id": "222222222222"}


def _actions(s):
    return s["Action"] if isinstance(s["Action"], list) else [s["Action"]]


def _resources(s):
    return s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]]


def _send_command_resources(doc):
    return [r for s in doc["Statement"] if s["Effect"] == "Allow" and "ssm:SendCommand" in _actions(s)
            for r in _resources(s)]


def test_fix_role_trusts_only_executor(render_json):
    doc = render_json(T / "fix-trust.json.tftpl", VARS)
    assert [s["Principal"]["AWS"] for s in doc["Statement"]] == ["arn:aws:iam::111111111111:role/CloudOpsExecutorRole"]


def test_read_role_trusts_agent_and_executor(render_json):
    doc = render_json(T / "readonly-trust.json.tftpl", VARS)
    assert doc["Statement"][0]["Principal"]["AWS"] == [
        "arn:aws:iam::111111111111:role/CloudOpsAgentRole", "arn:aws:iam::111111111111:role/CloudOpsExecutorRole"]


def test_read_role_cannot_run_fix_documents(render_json):
    res = _send_command_resources(render_json(T / "readonly-guardrails.json.tftpl", VARS))
    assert res and all("CloudOps-Fix" not in r for r in res) and any("document/CloudOps-Diag-*" in r for r in res)


def test_fix_role_runs_only_fix_documents(render_json):
    docs = [r for r in _send_command_resources(render_json(T / "fix-catalogue.json.tftpl", VARS)) if ":document/" in r]
    assert docs == ["arn:aws:ssm:*:222222222222:document/CloudOps-Fix-*"]


def test_read_role_denies_data_reads(render_json):
    doc = render_json(T / "readonly-guardrails.json.tftpl", VARS)
    denies = {a for s in doc["Statement"] if s["Effect"] == "Deny" for a in _actions(s)}
    assert {"s3:GetObject", "secretsmanager:GetSecretValue", "ssm:GetParameter*"} <= denies


def test_fix_role_has_no_wildcard_or_destructive_actions(render_json):
    for s in render_json(T / "fix-catalogue.json.tftpl", VARS)["Statement"]:
        assert all("*" not in a for a in _actions(s))
        assert not any(a.startswith(("iam:", "ec2:Terminate", "rds:Delete", "s3:")) for a in _actions(s))


def test_roles_have_fixed_names_and_readonly_managed_policy():
    text = (TF / "target" / "main.tf").read_text(encoding="utf-8")
    assert 'name                 = "CloudOpsAgentReadOnly"' in text and 'name                 = "CloudOpsAgentFix"' in text
    assert 'policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"' in text


def test_fix_role_can_remove_lambda_reserved_concurrency(render_json):
    acts = {a for s in render_json(T / "fix-catalogue.json.tftpl", VARS)["Statement"] for a in _actions(s)}
    assert "lambda:DeleteFunctionConcurrency" in acts


def _managed_condition(s):
    cond = s.get("Condition", {})
    return any(v.get(k) == "true" for v in cond.values() for k in v
               if k in ("aws:ResourceTag/cloudops:managed", "ssm:resourceTag/cloudops:managed"))


def test_every_fix_write_requires_the_opt_in_tag(render_json):
    reads = {"ssm:GetCommandInvocation"}
    for s in render_json(T / "fix-catalogue.json.tftpl", VARS)["Statement"]:
        if s["Effect"] != "Allow" or set(_actions(s)) <= reads:
            continue
        resources = _resources(s)
        if all(":document/" in r for r in resources):
            continue  # documents themselves carry no tag; the instance statement below is tag-limited
        assert _managed_condition(s), s.get("Sid")


def test_fix_documents_and_instances_are_separate_statements(render_json):
    for s in render_json(T / "fix-catalogue.json.tftpl", VARS)["Statement"]:
        if "ssm:SendCommand" in _actions(s):
            res = _resources(s)
            assert all(":document/" in r for r in res) or all(":instance/" in r for r in res), s.get("Sid")
