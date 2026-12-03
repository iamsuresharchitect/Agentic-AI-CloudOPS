import pytest

from cloudops.playbooks.loader import all_playbooks, playbook_index, read_playbook
from cloudops.tools.registry import TOOLS

SECTIONS = ("## Checks", "## Likely causes", "## Recommended action", "## Stop and hand over when")
CATEGORIES = ("application_issue", "outside_catalogue", "insufficient_access", "needs_vendor_support",
              "root_cause_unknown", "risk_too_high")


def test_expected_playbooks_present():
    assert {p["id"] for p in playbook_index()} == {
        "ec2-instance-down", "ec2-high-cpu", "ec2-high-memory", "ec2-disk-full", "ec2-service-stopped",
        "elb-unhealthy-targets", "ecs-crash-loop", "rds-storage-full", "rds-high-connections-cpu",
        "lambda-errors-throttles-timeouts", "bedrock-throttling", "app-slow-generic"}


def test_index_entries_have_metadata():
    for p in playbook_index():
        assert p["title"] and p["services"] and p["symptoms"]


def test_every_playbook_parses_and_has_required_sections():
    for p in playbook_index():
        body = read_playbook(p["id"])["body"]
        for h in SECTIONS:
            assert h in body, (p["id"], h)


def test_handover_section_names_a_justification_category():
    for p in playbook_index():
        body = read_playbook(p["id"])["body"]
        handover = body.split("## Stop and hand over when", 1)[1]
        assert any(c in handover for c in CATEGORIES), p["id"]


def test_unknown_playbook():
    assert read_playbook("nope") == {"error": "unknown playbook"}


def test_read_playbook_is_a_registered_tool():
    assert "read_playbook" in {t["name"] for t in TOOLS}


def test_playbook_actions_exist_in_catalogue():
    from cloudops.actions.catalogue import CATALOGUE
    for p in all_playbooks():
        assert set(p["actions"]) <= set(CATALOGUE), p["id"]


def test_stopped_instance_playbook_proposes_start_unless_hold_tag():
    body = read_playbook("ec2-instance-down")["body"]
    assert "cloudops:hold" in body
    assert "who stopped it" in body


def test_lambda_playbook_prefers_removing_a_zero_reservation():
    body = read_playbook("lambda-errors-throttles-timeouts")["body"]
    assert "lambda.remove_reserved_concurrency" in body
