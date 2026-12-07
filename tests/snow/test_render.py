from cloudops.actions.catalogue import ExecutionResult, VerifyResult, get_action
from cloudops.models import AgentResult, Check, ProposedAction, ResourceRef
from cloudops.snow import render
from cloudops.tools.resolve import ResolveResult

REF = ResourceRef(account_id="111111111111", region="us-east-1", service="ec2",
                  arn="arn:aws:ec2:us-east-1:111111111111:instance/i-1", name="web-1")


def result(**over):
    d = dict(summary="web-1 stopped", environment="Build", resources=[REF],
             checks=[Check(name="ec2 state", evidence="stopped", result="problem"),
                     Check(name="status checks", evidence="n/a", result="inconclusive"),
                     Check(name="alarms", evidence="none", result="ok")],
             root_cause="stopped by schedule", confidence="high", outcome="fix_proposed",
             proposed_actions=[ProposedAction(action_id="ec2.start", target=REF, params={})])
    d.update(over)
    return AgentResult(**d)


def test_findings_note_lists_every_check_and_root_cause():
    r = result()
    note = render.findings(r, ResolveResult(resources=[REF]), "s3://b/k")
    assert note.startswith("[CloudOps Agent]")
    assert all(c.name in note for c in r.checks) and "stopped by schedule" in note and "s3://b/k" in note
    assert "[PROBLEM]" in note and "high" in note


def test_findings_note_flags_untagged_resources():
    note = render.findings(result(), ResolveResult(resources=[REF], untagged=[REF.arn]), "k")
    assert "Untagged" in note and REF.arn in note


def test_proposal_note_has_impact_risk_rollback():
    r = result()
    note = render.proposal(r, "p1")
    spec = get_action("ec2.start")
    assert note.startswith("[CloudOps Agent]") and spec.impact in note and spec.rollback in note
    assert "ec2.start" in note and "web-1" in note and "Approve fix" in note


def test_handover_note_includes_category_and_next_steps():
    r = result(outcome="cannot_fix", proposed_actions=[], justification_category="application_issue",
               justification="500s come from the code", next_steps=["Roll back release 42"])
    note = render.handover(r, "agent cannot fix")
    assert "application_issue" in note and "500s come from the code" in note and "Roll back release 42" in note


def test_handover_without_result():
    note = render.handover(None, "approval expired twice")
    assert note.startswith("[CloudOps Agent]") and "approval expired twice" in note


def test_execution_note():
    note = render.execution("ec2.start", ExecutionResult(ok=True, request_ids=["r1"], detail="sent"),
                            VerifyResult(ok=False, evidence="status impaired"))
    assert "ec2.start" in note and "r1" in note and "status impaired" in note and "FAILED" in note


def test_handover_note_points_to_reinvestigate_button():
    note = render.handover(None, "agent cannot fix")
    assert note.splitlines()[-1].startswith("If the situation changes, a TechOPS engineer can click Re-investigate")
