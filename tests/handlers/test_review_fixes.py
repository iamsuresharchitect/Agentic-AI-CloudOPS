"""Regression tests for the final-review findings (Important 1-6)."""
import json
import time

import pytest

from cloudops.actions.catalogue import ActionContext
from cloudops.handlers import (approval_callback, ask_caller, closeout, execute, execution_failed, intake,
                               investigate)
from cloudops.handlers.common import AlreadyExecuted, HashMismatch
from tests.conftest import BUILD_ACCT
from tests.handlers.conftest import result, signed
from tests.handlers.test_handlers import R, approved, click, ec2_ref, start, to_approval
from tests.tools.conftest import make_instance


# 1. precheck block must not be reported as "fix applied but verification failed"
def test_precheck_block_reports_blocked_stage_and_nothing_changed(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]  # running → ec2.start precheck blocks
    ev = approved(env, iid)
    out = execute.handler(ev, None)
    assert out["ok"] is False and out["stage"] == "blocked"
    assert env.snow.proposals[-1]["status"] == "withdrawn"
    closeout.handler({**ev, "mode": "blocked"}, None)
    assert "nothing was changed" in env.snow.notes[-1].lower()
    assert "verification" not in env.snow.notes[-1].lower()


def test_verify_failure_reports_verify_stage(env, monkeypatch):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    import cloudops.actions.ec2 as e
    from cloudops.actions.catalogue import VerifyResult
    monkeypatch.setattr(e, "_verify_running", lambda ctx, ref: VerifyResult(ok=False, evidence="impaired"))
    import cloudops.actions.catalogue as cat
    spec = cat.CATALOGUE["ec2.start"]
    monkeypatch.setitem(cat.CATALOGUE, "ec2.start", spec.__class__(**{**spec.__dict__, "verify": lambda c, r, p: VerifyResult(ok=False, evidence="impaired")}))
    out = execute.handler(approved(env, iid), None)
    assert out["ok"] is False and out["stage"] == "verify_failed"


# 2. execute must check the hash TechOPS actually approved, not only the stored one
def test_execute_rejects_store_rewrite_after_approval(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev = approved(env, iid)
    st = env.store.get("abc")
    from cloudops.actions.catalogue import action_hash
    from cloudops.models import ProposedAction
    other = [dict(st.proposal[0], action_id="ec2.reboot")]
    env.store.update("abc", proposal=other,
                     action_hash=action_hash("abc", st.proposal_id, [ProposedAction.model_validate(a) for a in other]))
    with pytest.raises(HashMismatch):
        execute.handler(ev, None)


def test_execute_requires_approval_in_event(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev = approved(env, iid)
    ev.pop("approval")
    with pytest.raises(HashMismatch):
        execute.handler(ev, None)


def test_approval_output_carries_action_hash(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    click(env, st)
    assert json.loads(env.sfn.successes[-1]["output"])["action_hash"] == st.action_hash


# 3. execute runs at most once per approval
def test_execute_runs_only_once(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    ev = approved(env, iid)
    assert execute.handler(ev, None)["ok"] is True
    with pytest.raises(AlreadyExecuted):
        execute.handler(ev, None)


# 4. execution budget stays under the Lambda timeout
def test_wait_until_respects_deadline(env, settings):
    ctx = ActionContext(factory=env.factory, settings=settings, incident_sys_id="x", poll_seconds=0,
                        deadline=time.monotonic() - 1)
    start_t = time.monotonic()
    assert ctx.wait_until(lambda: False, timeout=600) is False
    assert time.monotonic() - start_t < 1


def test_execute_sets_deadline_below_lambda_timeout(env, monkeypatch):
    seen = {}
    real = ActionContext.__init__

    def spy(self, *a, **kw):
        real(self, *a, **kw)
        seen["deadline"] = self.deadline

    monkeypatch.setattr(ActionContext, "__init__", spy)
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    t0 = time.monotonic()
    execute.handler(approved(env, iid), None)
    assert seen["deadline"] is not None and seen["deadline"] - t0 <= 800


# 5. no orphaned tickets
def test_second_question_becomes_handover(env):
    ev = start(env)
    env.brain_result = result(outcome="needs_info", confidence="low", question="Which app?")
    investigate.handler(ev, None)
    ask_caller.handler({**ev, "task_token": "t"}, None)
    out = investigate.handler({**ev, "caller_reply": "dunno"}, None)
    assert out["outcome"] == "cannot_fix"
    assert env.store.get("abc").last_result["justification_category"] == "root_cause_unknown"


def test_failed_execution_event_hands_over_open_ticket(env):
    ev = start(env)
    execution_failed.handler({"detail": {"status": "TIMED_OUT", "input": json.dumps(ev)}}, None)
    assert env.store.get("abc").status == "handed_over"
    assert env.snow.assignments[-1] == ("abc", None, "TechOPS Server Engineer Team")
    n = len(env.snow.notes)
    execution_failed.handler({"detail": {"status": "FAILED", "input": json.dumps(ev)}}, None)
    assert len(env.snow.notes) == n  # already terminal: no second note


def test_start_execution_failure_does_not_orphan_incident(env, monkeypatch):
    def boom(**kw):
        raise RuntimeError("throttled")
    monkeypatch.setattr(env.sfn, "start_execution", boom)
    with pytest.raises(RuntimeError):
        intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)
    assert env.store.get("abc") is None
    monkeypatch.undo()
    assert intake.handler(signed({"event": "incident.created", "sys_id": "abc"}), None)["statusCode"] == 202


# 6. dead proposals
def test_expired_final_marks_proposal_expired_and_late_click_rejected(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    ev, st = to_approval(env, iid)
    closeout.handler({**ev, "mode": "expired_final"}, None)
    assert env.snow.proposals[-1]["status"] == "expired"
    assert click(env, st)["statusCode"] == 409 and env.sfn.successes == []


def test_click_after_yield_rejected(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    _, st = to_approval(env, iid)
    env.store.mark_yielded("abc")
    assert click(env, st)["statusCode"] == 409


def test_resolve_rejected_by_servicenow_hands_over_with_reason(env, monkeypatch):
    ev = start(env)
    env.brain_result = result()
    investigate.handler(ev, None)

    def reject(sys_id, notes, close_code=None):
        raise RuntimeError("Data Policy Exception: The following fields are mandatory: Resolution code")
    monkeypatch.setattr(env.snow, "resolve", reject)
    out = closeout.handler({**ev, "mode": "resolve"}, None)
    assert out["status"] == "handed_over"
    note = env.snow.notes[-1]
    assert "fix was applied and verified" in note and "Resolution code" in note
    assert env.snow.assignments[-1] == ("abc", None, "TechOPS Server Engineer Team")


def test_investigate_runs_health_sweep_and_passes_it_to_the_brain(env, monkeypatch):
    from cloudops.sweep import SweepFinding
    import cloudops.handlers.investigate as inv
    seen = {}
    monkeypatch.setattr(inv, "health_sweep", lambda f, s, res: [SweepFinding(
        resource_arn="arn:x", check="instance state", result="problem", evidence="stopped")])

    class SpyBrain:
        def investigate(self, incident, resolved, ctx, prior=None, caller_reply=None):
            seen["sweep"] = ctx.sweep
            from cloudops.agent.brain import Transcript
            return result(), Transcript()
    env.deps.brain = lambda: SpyBrain()
    ev = start(env)
    investigate.handler(ev, None)
    assert seen["sweep"][0].evidence == "stopped"
    assert "Health sweep" in env.snow.notes[-1] and "stopped" in env.snow.notes[-1]


def test_execute_saves_results_and_resolution_notes_state_what_was_done(env):
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    ev = approved(env, iid)
    execute.handler(ev, None)
    st = env.store.get("abc")
    assert st.execution and st.execution[0]["action_id"] == "ec2.start" and st.execution[0]["ok"] is True
    closeout.handler({**ev, "mode": "resolve"}, None)
    notes = env.snow.resolved[-1][1]
    assert "Root cause: rc" in notes and "Executed ec2.start" in notes and iid in notes
    assert "Verified:" in notes and "request" in notes.lower()


def test_aws_error_during_execute_is_reported_cleanly(env, monkeypatch):
    from botocore.exceptions import ClientError
    import cloudops.actions.catalogue as cat
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    ev = approved(env, iid)
    spec = cat.CATALOGUE["ec2.start"]

    def refuse(ctx, ref, p):
        raise ClientError({"Error": {"Code": "InvalidParameterValueException", "Message": "below its minimum"}}, "StartInstances")
    monkeypatch.setitem(cat.CATALOGUE, "ec2.start", spec.__class__(**{**spec.__dict__, "execute": refuse}))
    out = execute.handler(ev, None)
    assert out["ok"] is False and out["stage"] == "exec_failed"
    assert "AWS refused" in env.snow.notes[-1] and "below its minimum" in env.snow.notes[-1]
    assert env.snow.proposals[-1]["status"] == "failed"
    closeout.handler({**ev, "mode": "exec_failed"}, None)
    assert "could not be completed" in env.snow.notes[-1]


def test_execute_blocks_target_without_opt_in_tag(env):
    env.settings.require_managed_tag = True
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    out = execute.handler(approved(env, iid), None)
    assert out["ok"] is False and out["stage"] == "blocked"
    assert "cloudops:managed" in env.snow.notes[-1]
