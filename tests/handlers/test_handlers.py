import json

import pytest

from cloudops.handlers import (approval_callback, ask_caller, closeout, execute, intake, investigate,
                               mark_expired, request_approval)
from cloudops.handlers.common import ExecutionDisabled, HashMismatch, Yielded
from cloudops.models import ProposedAction, ResourceRef
from tests.conftest import BUILD_ACCT
from tests.handlers.conftest import result, signed
from tests.tools.conftest import make_instance

R = "us-east-1"


def ec2_ref(iid):
    return ResourceRef(account_id=BUILD_ACCT, region=R, service="ec2",
                       arn=f"arn:aws:ec2:{R}:{BUILD_ACCT}:instance/{iid}")


def fix_result(iid, action="ec2.start", params=None):
    return result(outcome="fix_proposed", resources=[ec2_ref(iid)],
                  proposed_actions=[ProposedAction(action_id=action, target=ec2_ref(iid), params=params or {})])


def start(env):
    assert intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)["statusCode"] == 202
    return {"incident_sys_id": "abc", "execution_name": env.sfn.started[0]["name"]}


def to_approval(env, iid, **kw):
    ev = start(env)
    env.brain_result = fix_result(iid, **kw)
    assert investigate.handler(ev, None)["outcome"] == "fix_proposed"
    request_approval.handler({**ev, "task_token": "tok-approve"}, None)
    st = env.store.get("abc")
    return ev, st


def click(env, st, decision="approved", approver="eng-1", **over):
    body = {"incident_sys_id": "abc", "proposal_sys_id": st.proposal_sys_id, "proposal_id": st.proposal_id,
            "decision": decision, "action_hash": st.action_hash, "approver_sys_id": approver}
    body.update(over)
    return approval_callback.handler(signed(body), None)


# ---------- intake ----------

def test_bad_signature_rejected(env):
    ev = signed({"event": "incident.created", "sys_id": "abc"}, secret=b"wrong")
    assert intake.handler(ev, None)["statusCode"] == 401 and env.sfn.started == []


def test_created_event_starts_execution_and_assigns_agent(env):
    start(env)
    assert len(env.sfn.started) == 1 and env.sfn.started[0]["name"].startswith("inc-INC0010001-")
    assert env.snow.assignments[-1] == ("abc", "cloudops.agent", None)
    assert env.snow.notes[-1].startswith("[CloudOps Agent]")


def test_repeated_create_events_start_one_execution(env):  # Review Focus 2
    for _ in range(5):
        intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)
    assert len(env.sfn.started) == 1


def test_non_trigger_category_ignored(env):
    env.snow.incidents["abc"].category = "Software"
    assert intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)["statusCode"] == 200
    assert env.sfn.started == []


def test_already_assigned_to_human_ignored(env):
    env.snow.incidents["abc"].assigned_to = "eng-1"
    intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)
    assert env.sfn.started == []


def test_caller_reply_resumes_clarification(env):
    ev = start(env)
    env.brain_result = result(outcome="needs_info", confidence="low", question="Which app?")
    investigate.handler(ev, None)
    ask_caller.handler({**ev, "task_token": "tok-q"}, None)
    assert env.snow.comments[-1].endswith("Which app?")
    env.snow.replies["abc"] = "billing in Build"
    intake.handler(signed({"event": "caller.replied", "sys_id": "abc"}), None)
    assert env.sfn.successes[-1] == {"token": "tok-q", "output": json.dumps({"caller_reply": "billing in Build"})}


def test_human_assignment_yields_and_withdraws_pending_proposal(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    to_approval(env, iid)
    env.snow.incidents["abc"].assigned_to = "eng-1"
    intake.handler(signed({"event": "incident.updated", "sys_id": "abc"}), None)
    assert env.store.get("abc").yielded
    assert env.snow.proposals[-1]["status"] == "withdrawn"
    assert env.sfn.failures[-1]["token"] == "tok-approve" and env.sfn.failures[-1]["error"] == "Yielded"


def test_investigate_stops_when_yielded(env):
    ev = start(env)
    env.store.mark_yielded("abc")
    with pytest.raises(Yielded):
        investigate.handler(ev, None)


# ---------- investigate / approval ----------

def test_investigate_posts_findings_and_stores_result(env):
    ev = start(env)
    env.brain_result = result()
    out = investigate.handler(ev, None)
    assert out["outcome"] == "no_issue_found" and out["attempts"] == 1
    assert "Investigation findings" in env.snow.notes[-1] and "s3://" in env.snow.notes[-1]
    assert env.store.get("abc").last_result["outcome"] == "no_issue_found"


def test_request_approval_creates_bound_proposal(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    assert st.wait_kind == "approval" and len(st.action_hash) == 64
    assert env.snow.proposals[-1]["action_hash"] == st.action_hash
    assert "Proposed fix" in env.snow.notes[-1]


def test_approval_resumes_workflow(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    assert click(env, st)["statusCode"] == 200
    out = json.loads(env.sfn.successes[-1]["output"])
    assert out == {"decision": "approved", "approver": "eng-1", "action_hash": st.action_hash}


def test_stale_proposal_approval_rejected(env):  # Review Focus 4
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    assert click(env, st, proposal_id="old-proposal")["statusCode"] == 409
    assert click(env, st, action_hash="0" * 64)["statusCode"] == 409
    assert env.sfn.successes == []


def test_second_click_rejected_after_first(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    assert click(env, st)["statusCode"] == 200
    assert click(env, st)["statusCode"] == 409
    assert len(env.sfn.successes) == 1


def test_non_techops_approver_rejected(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    assert click(env, st, approver="random-user")["statusCode"] == 403
    assert click(env, st)["statusCode"] == 200  # the wait was not consumed by the refused click


def test_mark_expired_sets_proposal_expired(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev, _ = to_approval(env, iid)
    mark_expired.handler(ev, None)
    assert env.snow.proposals[-1]["status"] == "expired" and env.store.get("abc").wait_kind is None


# ---------- execute ----------

def approved(env, iid, **kw):
    """Event shape Execute receives from the state machine: ids + $.approval (the callback's task output)."""
    ev, st = to_approval(env, iid, **kw)
    click(env, st)
    return {**ev, "approval": json.loads(env.sfn.successes[-1]["output"])}


def test_execute_starts_instance_and_resolves_path(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    out = execute.handler(approved(env, iid), None)
    assert out["ok"] is True and env.snow.proposals[-1]["status"] == "executed"
    assert "Executed ec2.start: SUCCEEDED" in env.snow.notes[-1]


def test_execute_refuses_when_kill_switch_off(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev = approved(env, iid)
    env.ssm.put_parameter(Name="/cloudops/execution_enabled", Value="false", Type="String", Overwrite=True)
    with pytest.raises(ExecutionDisabled):
        execute.handler(ev, None)


def test_execute_refuses_on_hash_mismatch(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev = approved(env, iid)
    st = env.store.get("abc")
    tampered = [dict(st.proposal[0], params={"instance_type": "t3.xlarge"})]
    env.store.update("abc", proposal=tampered)
    with pytest.raises(HashMismatch):
        execute.handler(ev, None)


def test_execute_stops_and_reports_when_precheck_fails(env):  # Review Focus 3
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]  # running: ec2.start precheck must block
    out = execute.handler(approved(env, iid), None)
    assert out["ok"] is False and "already running" in env.snow.notes[-1]
    assert env.snow.proposals[-1]["status"] == "withdrawn"


def test_rate_limit_blocks_fourth_action_same_resource_same_day(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    arn = ec2_ref(iid).arn
    from cloudops.handlers.common import today
    for _ in range(3):
        env.store.consume_rate(arn, today(), 3)
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    out = execute.handler(approved(env, iid), None)
    assert out["ok"] is False and "rate limit" in env.snow.notes[-1]


def test_execute_stops_when_yielded(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev = approved(env, iid)
    env.store.mark_yielded("abc")
    with pytest.raises(Yielded):
        execute.handler(ev, None)


# ---------- closeout ----------

def test_closeout_resolve(env):
    ev = start(env)
    env.brain_result = result()
    investigate.handler(ev, None)
    closeout.handler({**ev, "mode": "resolve"}, None)
    assert env.snow.resolved and env.store.get("abc").status == "done"


@pytest.mark.parametrize("mode", ["handover", "rejected", "expired_final", "error"])
def test_closeout_handover_modes_assign_techops(env, mode):
    ev = start(env)
    closeout.handler({**ev, "mode": mode, "error": {"Error": "X", "Cause": "boom"}}, None)
    assert env.snow.assignments[-1] == ("abc", None, "TechOPS Server Engineer Team")
    assert "Handing over" in env.snow.notes[-1] and env.store.get("abc").status == "handed_over"


def test_closeout_yielded_does_not_reassign(env):
    ev = start(env)
    n = len(env.snow.assignments)
    closeout.handler({**ev, "mode": "yielded"}, None)
    assert len(env.snow.assignments) == n and env.store.get("abc").status == "yielded"


# ---------- re-investigate (TechOPS button) ----------

def reinvestigate(requested_by="eng-1"):
    return intake.handler(signed({"event": "incident.reinvestigate", "sys_id": "abc",
                                  "requested_by": requested_by}), None)


def finish_first_run(env, outcome="no_issue_found"):
    ev = start(env)
    env.brain_result = result(outcome=outcome)
    investigate.handler(ev, None)
    env.store.finish("abc", "handed_over")
    return ev


def test_reinvestigate_after_handover_starts_a_new_run_and_reassigns_agent(env):
    finish_first_run(env)
    env.snow.incidents["abc"].assigned_to = None
    r = reinvestigate()
    assert r["statusCode"] == 202
    assert len(env.sfn.started) == 2 and env.sfn.started[1]["name"] != env.sfn.started[0]["name"]
    st = env.store.get("abc")
    assert st.status not in ("handed_over", "done") and not st.yielded
    assert env.snow.assignments[-1] == ("abc", "cloudops.agent", None)
    assert "Re-investigation requested by jane.engineer" in env.snow.notes[-1]


def test_reinvestigate_after_engineer_took_the_ticket(env):
    start(env)
    env.snow.incidents["abc"].assigned_to = "eng-1"
    intake.handler(signed({"event": "incident.updated", "sys_id": "abc"}), None)
    assert env.store.get("abc").yielded
    assert reinvestigate()["statusCode"] == 202 and len(env.sfn.started) == 2
    assert not env.store.get("abc").yielded


def test_reinvestigate_on_incident_never_seen_starts_first_run(env):
    env.snow.incidents["abc"].assigned_to = "eng-1"  # a human may hold it; the click is explicit
    assert reinvestigate()["statusCode"] == 202 and len(env.sfn.started) == 1


def test_reinvestigate_refused_for_non_techops(env):
    finish_first_run(env)
    env.snow.users["bob"] = "bob.caller"
    assert reinvestigate(requested_by="bob")["statusCode"] == 403
    assert reinvestigate(requested_by="")["statusCode"] == 403
    assert len(env.sfn.started) == 1


def test_reinvestigate_refused_while_agent_is_still_working(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    to_approval(env, iid)  # awaiting_approval with a pending proposal
    r = reinvestigate()
    assert r["statusCode"] == 409 and "awaiting_approval" in json.loads(r["body"])["error"]
    assert len(env.sfn.started) == 1 and env.store.get("abc").status == "awaiting_approval"


def test_reinvestigate_refused_for_non_trigger_category(env):
    finish_first_run(env)
    env.snow.incidents["abc"].category = "Software"
    assert reinvestigate()["statusCode"] == 400 and len(env.sfn.started) == 1


def test_comments_still_do_not_restart_a_finished_run(env):
    finish_first_run(env)
    env.snow.replies["abc"] = "can you fix the problem"
    intake.handler(signed({"event": "caller.replied", "sys_id": "abc"}), None)
    assert len(env.sfn.started) == 1
