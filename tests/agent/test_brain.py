import json

import boto3
import pytest
from botocore.stub import Stubber

from cloudops.actions.catalogue import CATALOGUE
from cloudops.agent.brain import NovaBrain, ScriptedBrain, submit_result_schema
from cloudops.models import AgentResult, Incident
from cloudops.tools.registry import ToolContext
from cloudops.tools.resolve import ResolveResult
from tests.conftest import BUILD_ACCT, PROD_ACCT
from tests.tools.conftest import aws, fake_ssm, make_instance  # noqa: F401

INC = Incident(sys_id="abc123", number="INC0010001", short_description="billing website down",
               description="Users get 502 since 9am", application="billing", environment="Build")
TARGET = {"account_id": BUILD_ACCT, "region": "us-east-1", "service": "ec2",
          "arn": f"arn:aws:ec2:us-east-1:{BUILD_ACCT}:instance/i-0123456789abcdef0"}


def good_result(**over):
    r = {"summary": "web instance stopped", "environment": "Build", "resources": [TARGET],
         "checks": [{"name": "ec2 state", "evidence": "state=stopped", "result": "problem"}],
         "root_cause": "instance stopped by schedule", "confidence": "high", "outcome": "fix_proposed",
         "proposed_actions": [{"action_id": "ec2.start", "target": TARGET, "params": {}}]}
    r.update(over)
    return r


def msg(*blocks, stop="tool_use"):
    return {"output": {"message": {"role": "assistant", "content": list(blocks)}}, "stopReason": stop,
            "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}, "metrics": {"latencyMs": 1}}


def tool(tid, name, inp):
    return {"toolUse": {"toolUseId": tid, "name": name, "input": inp}}


class Recorder:
    def __init__(self, client):
        self.requests = []
        client.meta.events.register("provide-client-params.bedrock-runtime.Converse", self._cap)

    def _cap(self, params, **kw):
        self.requests.append(json.loads(json.dumps(params, default=str)))


@pytest.fixture
def ctx(aws, settings):
    return ToolContext(factory=aws, settings=settings, allowed_accounts={BUILD_ACCT})


@pytest.fixture
def bedrock():
    client = boto3.client("bedrock-runtime", region_name="us-east-1")
    st = Stubber(client)
    rec = Recorder(client)
    st.activate()
    return client, st, rec


def run(settings, ctx, bedrock, responses):
    client, st, rec = bedrock
    for r in responses:
        st.add_response("converse", r)
    brain = NovaBrain(settings, client=client)
    result, transcript = brain.investigate(INC, ResolveResult(), ctx)
    return result, transcript, rec


def test_loop_executes_tools_and_returns_submitted_result(settings, ctx, bedrock, aws, fake_ssm):
    iid = make_instance(aws, BUILD_ACCT, "us-east-1")["InstanceId"]
    r, t, rec = run(settings, ctx, bedrock, [
        msg(tool("t1", "ec2_describe", {"account_id": BUILD_ACCT, "region": "us-east-1", "instance_id": iid})),
        msg(tool("t2", "submit_result", good_result()))])
    assert r.outcome == "fix_proposed" and t.tool_calls == 1
    tool_result = rec.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert tool_result["toolUseId"] == "t1" and iid in tool_result["content"][0]["text"]


def test_all_tool_results_returned_in_one_user_message(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [
        msg(tool("a", "read_playbook", {"playbook_id": "ec2-instance-down"}),
            tool("b", "read_playbook", {"playbook_id": "ec2-high-cpu"})),
        msg(tool("c", "submit_result", good_result()))])
    last = rec.requests[1]["messages"][-1]
    assert last["role"] == "user" and sum("toolResult" in b for b in last["content"]) == 2


def test_non_catalogue_action_is_rejected_then_corrected(settings, ctx, bedrock):
    bad = good_result(proposed_actions=[{"action_id": "ec2.terminate", "target": TARGET, "params": {}}])
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("x", "submit_result", bad)),
                                             msg(tool("y", "submit_result", good_result()))])
    err = rec.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert err["status"] == "error" and "unknown action" in err["content"][0]["text"]
    assert all(a.action_id in CATALOGUE for a in r.proposed_actions)


def test_proposal_for_account_outside_scope_rejected(settings, ctx, bedrock):
    prod_target = {**TARGET, "account_id": PROD_ACCT, "arn": TARGET["arn"].replace(BUILD_ACCT, PROD_ACCT)}
    bad = good_result(proposed_actions=[{"action_id": "ec2.start", "target": prod_target, "params": {}}])
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("x", "submit_result", bad)),
                                             msg(tool("y", "submit_result", good_result()))])
    assert "not allowed" in rec.requests[1]["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]


def test_three_invalid_submissions_hand_over(settings, ctx, bedrock):
    bad = good_result(outcome="cannot_fix", proposed_actions=[])
    r, t, rec = run(settings, ctx, bedrock, [msg(tool(f"x{i}", "submit_result", bad)) for i in range(3)])
    assert r.outcome == "cannot_fix" and r.justification_category == "root_cause_unknown"


def test_end_turn_without_submit_gets_one_reminder_then_guard(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [msg({"text": "I think it is fine."}, stop="end_turn"),
                                             msg({"text": "Still fine."}, stop="end_turn")])
    assert len(rec.requests) == 2 and "submit_result" in rec.requests[1]["messages"][-1]["content"][0]["text"]
    assert r.justification_category == "root_cause_unknown"


def test_turn_limit_yields_cannot_fix(settings, ctx, bedrock):
    settings.max_agent_turns = 2
    loop = msg(tool("p", "read_playbook", {"playbook_id": "ec2-instance-down"}))
    r, t, rec = run(settings, ctx, bedrock, [loop, loop])
    assert r.outcome == "cannot_fix" and r.justification_category == "root_cause_unknown"
    assert "turn limit" in r.justification


def test_content_filtered_yields_handover(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [msg({"text": ""}, stop="content_filtered")])
    assert r.outcome == "cannot_fix" and "content_filtered" in r.justification


def test_throttling_yields_handover(settings, ctx, bedrock):
    client, st, rec = bedrock
    st.add_client_error("converse", service_error_code="ThrottlingException")
    r, t = NovaBrain(settings, client=client).investigate(INC, ResolveResult(), ctx)
    assert r.outcome == "cannot_fix" and "ThrottlingException" in r.justification


def test_unknown_tool_returns_error_not_crash(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("z", "terminate_instances", {})),
                                             msg(tool("y", "submit_result", good_result()))])
    assert rec.requests[1]["messages"][-1]["content"][0]["toolResult"]["status"] == "error"


def test_request_shape(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("y", "submit_result", good_result()))])
    req = rec.requests[0]
    assert req["modelId"] == settings.model_id
    assert req["toolConfig"]["toolChoice"] == {"auto": {}}
    assert req["inferenceConfig"]["temperature"] == 0
    assert req["system"][-1] == {"cachePoint": {"type": "default"}}
    names = {tl["toolSpec"]["name"] for tl in req["toolConfig"]["tools"]}
    assert {"submit_result", "ec2_describe", "read_playbook"} <= names
    assert "<ticket>" in req["messages"][0]["content"][0]["text"]


def test_no_cache_point_when_disabled(settings, ctx, bedrock):
    settings.prompt_cache = False
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("y", "submit_result", good_result()))])
    assert all("cachePoint" not in b for b in rec.requests[0]["system"])


def test_tool_schemas_have_no_type_lists_for_nova(settings, ctx, bedrock):
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("y", "submit_result", good_result()))])
    assert '"type": [' not in json.dumps(rec.requests[0]["toolConfig"])


def test_submit_result_schema_is_flat_with_action_enum():
    s = submit_result_schema()
    assert "$ref" not in json.dumps(s) and "$defs" not in s
    enum = s["properties"]["proposed_actions"]["items"]["properties"]["action_id"]["enum"]
    assert set(enum) == set(CATALOGUE)


def test_vague_ticket_without_environment_produces_needs_info(settings, ctx):  # Review Focus 1
    vague = Incident(sys_id="v1", number="INC0010002", short_description="server slow")
    result = AgentResult(summary="unclear", confidence="low", outcome="needs_info",
                         question="Which application and environment (Build, Dev, QA or Prod) is slow?")
    r, t = ScriptedBrain([("resolve_resources", {"identifiers": ["server"]})], result).investigate(
        vague, ResolveResult(), ctx)
    assert r.outcome == "needs_info" and r.question and t.tool_calls == 1


def test_budget_nudge_sent_as_turns_run_low(settings, ctx, bedrock):
    settings.max_agent_turns = 4
    loop = msg(tool("p", "read_playbook", {"playbook_id": "ec2-instance-down"}))
    r, t, rec = run(settings, ctx, bedrock, [loop, loop, msg(tool("y", "submit_result", good_result()))])
    texts = [b.get("text", "") for req in rec.requests for b in req["messages"][-1]["content"] if "text" in b]
    assert any("turns left" in x and "submit_result" in x for x in texts)
    assert r.outcome == "fix_proposed"


def test_default_turn_limit_is_20(settings):
    assert settings.max_agent_turns == 20


def test_system_prompt_tells_agent_to_conclude():
    from cloudops.agent.prompts import build_system_prompt
    p = build_system_prompt()
    assert "As soon as" in p and "read_playbook" in p and "submit_result" in p


def test_prompt_says_ticket_wording_never_overrides_evidence():
    from cloudops.agent.prompts import build_system_prompt
    p = build_system_prompt()
    assert "regardless of the ticket wording" in p


def test_final_turns_force_submit_result(settings, ctx, bedrock):
    settings.max_agent_turns = 4
    loop = msg(tool("p", "read_playbook", {"playbook_id": "ec2-instance-down"}))
    r, t, rec = run(settings, ctx, bedrock, [loop, loop, msg(tool("y", "submit_result", good_result()))])
    choices = [req["toolConfig"]["toolChoice"] for req in rec.requests]
    assert choices[0] == {"auto": {}}
    assert choices[-1] == {"tool": {"name": "submit_result"}}
    assert r.outcome == "fix_proposed"


def test_sweep_results_are_given_to_the_model_first(settings, ctx, bedrock):
    from cloudops.sweep import SweepFinding
    ctx.sweep = [SweepFinding(resource_arn=TARGET["arn"], check="service nginx", result="problem", evidence="stopped")]
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("y", "submit_result", good_result()))])
    first = rec.requests[0]["messages"][0]["content"][0]["text"]
    assert '<tool_output name="health_sweep">' in first and "service nginx" in first


def test_no_issue_found_rejected_when_sweep_found_a_problem(settings, ctx, bedrock):
    from cloudops.sweep import SweepFinding
    ctx.sweep = [SweepFinding(resource_arn=TARGET["arn"], check="service nginx", result="problem", evidence="stopped")]
    healthy = good_result(outcome="no_issue_found", proposed_actions=[], checks=[])
    r, t, rec = run(settings, ctx, bedrock, [msg(tool("x", "submit_result", healthy)),
                                             msg(tool("y", "submit_result", good_result()))])
    err = rec.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert err["status"] == "error" and "health sweep" in err["content"][0]["text"]
    assert r.outcome == "fix_proposed"


def test_prompt_lists_action_parameters_and_allowed_values():
    from cloudops.agent.prompts import build_system_prompt
    from cloudops.config import Settings
    p = build_system_prompt(Settings.model_validate({
        "accounts": {"Build": "111111111111"}, "snow_instance_url": "x", "snow_secret_arn": "x",
        "hmac_secret_arn": "x", "state_table": "x", "transcript_bucket": "x", "allowed_services": ["nginx", "W3SVC"]}))
    assert "ec2.restart_service" in p and "service_name" in p and "nginx" in p
    assert "instance_type" in p and "new_size_gb" in p
