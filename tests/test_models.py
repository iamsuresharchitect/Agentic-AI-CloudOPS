import pytest
from pydantic import ValidationError

from cloudops.models import AgentResult, Confidence, JustificationCategory, Outcome, ProposedAction, ResourceRef


def ref():
    return ResourceRef(account_id="111111111111", region="us-east-1", service="ec2",
                       arn="arn:aws:ec2:us-east-1:111111111111:instance/i-1", name="web-1", tags={})


def an_action():
    return ProposedAction(action_id="ec2.start", target=ref(), params={})


def base_result(**over):
    d = dict(summary="s", environment="Build", resources=[ref()], checks=[], root_cause="rc",
             confidence="high", outcome="no_issue_found")
    d.update(over)
    return d


def test_enum_values_match_spec():
    assert {o.value for o in Outcome} == {"fix_proposed", "cannot_fix", "needs_info", "no_issue_found"}
    assert {c.value for c in JustificationCategory} == {
        "application_issue", "outside_catalogue", "insufficient_access",
        "needs_vendor_support", "root_cause_unknown", "risk_too_high"}
    assert {c.value for c in Confidence} == {"high", "medium", "low"}


def test_valid_fix_proposed():
    r = AgentResult(**base_result(outcome="fix_proposed", proposed_actions=[an_action()]))
    assert r.proposed_actions[0].action_id == "ec2.start"


def test_fix_proposed_requires_actions():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="fix_proposed", proposed_actions=[]))


def test_fix_proposed_rejects_low_confidence():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="fix_proposed", confidence="low", proposed_actions=[an_action()]))


def test_cannot_fix_requires_category_and_justification():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", justification_category="application_issue", justification=None))
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", justification="because"))


def test_needs_info_requires_question():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="needs_info", question=None))


def test_actions_only_allowed_with_fix_proposed():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", justification_category="application_issue",
                                  justification="x", proposed_actions=[an_action()]))


def test_no_issue_found_rejected_when_a_check_found_a_problem():
    from cloudops.models import Check
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="no_issue_found",
                                  checks=[Check(name="ec2 state", evidence="state=stopped", result="problem")]))


def test_no_issue_found_allowed_when_all_checks_ok():
    from cloudops.models import Check
    AgentResult(**base_result(outcome="no_issue_found",
                              checks=[Check(name="ec2 state", evidence="running", result="ok")]))


def test_fix_proposed_requires_root_cause():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="fix_proposed", root_cause=None, proposed_actions=[an_action()]))


def test_cannot_fix_requires_root_cause():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", root_cause=None, justification_category="application_issue",
                                  justification="The function raises KeyError 'items' in its own code."))


def test_justification_must_be_an_explanation_not_the_category():
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", justification_category="application_issue",
                                  justification="application_issue"))
    with pytest.raises(ValidationError):
        AgentResult(**base_result(outcome="cannot_fix", justification_category="application_issue",
                                  justification="code bug"))
    AgentResult(**base_result(outcome="cannot_fix", justification_category="application_issue",
                              justification="The function raises KeyError 'items' in its own handler code."))
