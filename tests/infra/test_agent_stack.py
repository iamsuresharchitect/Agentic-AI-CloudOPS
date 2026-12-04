import re

import pytest

from tests.infra.conftest import TF

A = TF / "agent"
FN = {k: f"arn:aws:lambda:ap-south-1:111111111111:function:cloudops-{k}" for k in (
    "intake", "approval_callback", "investigate", "ask_caller", "request_approval", "mark_expired", "closeout",
    "execution_failed", "execute")}
MODES = ["resolve", "handover", "rejected", "expired_final", "verify_failed", "blocked", "exec_failed", "no_answer",
         "yielded", "error"]  # mirrors closeout_modes in terraform/agent/main.tf


def tf(name):
    return (A / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def asl(render_json):
    return render_json(A / "state_machine.asl.json.tftpl", {
        "fn": FN, "approval_ttl_seconds": 14400, "clarification_timeout_seconds": 7200, "closeout_modes": MODES})


# ---------- workflow ----------

def test_workflow_graph_is_valid(asl):
    states = asl["States"]
    targets = {asl["StartAt"]}
    for s in states.values():
        targets |= {s.get("Next"), s.get("Default")} | {c["Next"] for c in s.get("Choices", []) + s.get("Catch", [])}
    targets.discard(None)
    assert targets <= set(states), targets - set(states)
    assert set(states) - targets == set(), "unreachable states"


def test_execute_is_never_retried(asl):
    assert "Retry" not in asl["States"]["Execute"]
    assert asl["States"]["Execute"]["Resource"] == FN["execute"]


def test_approval_waits_for_token_with_ttl(asl):
    s = asl["States"]["RequestApproval"]
    assert s["Resource"] == "arn:aws:states:::lambda:invoke.waitForTaskToken" and s["TimeoutSeconds"] == 14400
    assert {tuple(c["ErrorEquals"]): c["Next"] for c in s["Catch"]}[("States.Timeout",)] == "ReInvestigateOnce?"


def test_unanswered_question_closes_out_with_reason(asl):
    s = asl["States"]["AskCaller"]
    assert s["TimeoutSeconds"] == 7200
    assert {tuple(c["ErrorEquals"]): c["Next"] for c in s["Catch"]}[("States.Timeout",)] == "Closeout_no_answer"


def test_blocked_execution_has_its_own_closeout(asl):
    c = asl["States"]["Verified?"]
    assert {x["Next"] for x in c["Choices"]} | {c["Default"]} == {"Closeout_resolve", "Closeout_blocked",
                                                                   "Closeout_exec_failed", "Closeout_verify_failed"}


def test_closeouts_retry_and_carry_mode(asl):
    for mode in MODES:
        s = asl["States"][f"Closeout_{mode}"]
        assert s["Parameters"]["mode"] == mode and s.get("End") is True
        assert any("States.ALL" in r["ErrorEquals"] for r in s["Retry"])
    assert asl["States"]["Closeout_error"]["Parameters"]["error.$"] == "$.error"


def test_yield_is_caught_on_every_working_task(asl):
    for name in ("Investigate", "AskCaller", "RequestApproval", "MarkExpired", "Execute"):
        assert any(c["ErrorEquals"] == ["Yielded"] for c in asl["States"][name]["Catch"]), name


# ---------- IAM / roles ----------

def test_only_execute_lambda_uses_executor_role():
    block = re.search(r"functions = \{(.*?)\n  \}", tf("main.tf"), re.S).group(1)
    executor = re.findall(r'(\w+)\s*=\s*\{\s*role = "executor"', block)
    assert executor == ["execute"]
    assert 'each.value.role == "executor" ? aws_iam_role.executor.arn : aws_iam_role.agent.arn' in tf("lambda.tf")


def test_bedrock_only_in_agent_policy_and_agent_cannot_assume_fix_role():
    agent, executor = (A / "policies/agent.json.tftpl").read_text(), (A / "policies/executor.json.tftpl").read_text()
    assert "bedrock:InvokeModel" in agent and "bedrock" not in executor
    assert "fix_role_arns" not in agent and "fix_role_arns" in executor


def test_kill_switch_defaults_off_and_is_not_reverted_by_terraform():
    block = re.search(r'resource "aws_ssm_parameter" "kill_switch" \{(.*?)\n\}', tf("main.tf"), re.S).group(1)
    assert 'value       = "false"' in block and "ignore_changes = [value]" in block


def test_state_machine_arn_not_a_reference_to_avoid_cycles():
    assert 'state_machine_arn = "arn:aws:states:${var.region}' in tf("main.tf")


# ---------- edge ----------

def test_waf_blocks_by_default_and_allows_servicenow_only():
    api = tf("api.tf")
    assert re.search(r"default_action \{\s*block \{\}", api)
    assert "addresses          = var.servicenow_egress_cidrs" in api
    assert "aws_wafv2_web_acl_association" in api


def test_api_has_intake_and_approval_routes():
    assert 'routes = { intake = "intake", approval = "approval_callback" }' in tf("api.tf")


def test_failed_executions_are_handed_over():
    wf = tf("workflow.tf")
    assert 'status          = ["FAILED", "TIMED_OUT", "ABORTED"]' in wf
    assert 'aws_lambda_function.fn["execution_failed"].arn' in wf


def test_transcripts_private_encrypted_and_tls_only():
    main = tf("main.tf")
    for needle in ("block_public_acls       = true", 'sse_algorithm = "AES256"', '"aws:SecureTransport" = "false"'):
        assert needle in main


def test_exec_failed_has_its_own_closeout(render_json):
    asl = render_json(A / "state_machine.asl.json.tftpl", {
        "fn": FN, "approval_ttl_seconds": 14400, "clarification_timeout_seconds": 7200,
        "closeout_modes": MODES + ["exec_failed"]})
    c = asl["States"]["Verified?"]
    assert {x["Next"] for x in c["Choices"]} | {c["Default"]} == {
        "Closeout_resolve", "Closeout_blocked", "Closeout_exec_failed", "Closeout_verify_failed"}
    assert '"exec_failed"' in tf("main.tf")


def test_agent_role_cannot_touch_rate_limit_items(render_json):
    doc = render_json(A / "policies/agent.json.tftpl", {
        "table_arn": "arn:t", "bucket_arn": "arn:b", "secret_arns": ["s"], "readonly_role_arns": ["r"],
        "bedrock_arns": ["m"], "state_machine_arn": "sm"})
    state = next(s for s in doc["Statement"] if s["Sid"] == "State")
    assert state["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"] == ["inc#*"]
