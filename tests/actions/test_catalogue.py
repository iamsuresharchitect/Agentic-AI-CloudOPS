import pytest
from pydantic import ValidationError

from cloudops.actions.catalogue import CATALOGUE, UnknownAction, action_hash, get_action, validate_proposal
from tests.actions.conftest import ec2_ref, proposed


def test_ec2_actions_registered():
    assert {"ec2.start", "ec2.reboot", "ec2.stop_start", "ec2.restart_service", "ec2.cleanup_disk",
            "ec2.resize", "ec2.extend_volume"} <= set(CATALOGUE)


def test_unknown_action():
    with pytest.raises(UnknownAction):
        get_action("ec2.terminate")


def test_hash_changes_when_any_param_changes():
    a = [proposed("ec2.resize", {"instance_type": "t3.medium"})]
    b = [proposed("ec2.resize", {"instance_type": "t3.large"})]
    assert action_hash("s1", "p1", a) != action_hash("s1", "p1", b)


def test_hash_changes_with_target_or_proposal():
    a = [proposed("ec2.start", {})]
    b = [proposed("ec2.start", {}, target=ec2_ref("i-0fffffffffffffff0"))]
    assert action_hash("s1", "p1", a) != action_hash("s1", "p1", b)
    assert action_hash("s1", "p1", a) != action_hash("s1", "p2", a)


def test_hash_is_order_stable_for_param_keys():
    a = [proposed("ec2.extend_volume", {"volume_id": "vol-1", "new_size_gb": 40})]
    b = [proposed("ec2.extend_volume", {"new_size_gb": 40, "volume_id": "vol-1"})]
    assert action_hash("s1", "p1", a) == action_hash("s1", "p1", b)


def test_resize_rejects_type_outside_allowlist(settings):
    with pytest.raises(ValidationError):
        validate_proposal(proposed("ec2.resize", {"instance_type": "p5.48xlarge"}), settings)


def test_unknown_param_rejected(settings):
    with pytest.raises(ValidationError):
        validate_proposal(proposed("ec2.reboot", {"force": True}), settings)


def test_restart_service_rejects_service_outside_allowlist(settings):
    with pytest.raises(ValidationError):
        validate_proposal(proposed("ec2.restart_service", {"service_name": "sshd"}), settings)


def test_cleanup_rejects_unknown_path_set(settings):
    with pytest.raises(ValidationError):
        validate_proposal(proposed("ec2.cleanup_disk", {"path_set": "root"}), settings)


def test_action_service_must_match_target(settings):
    from cloudops.models import ResourceRef
    rds = ResourceRef(account_id="111111111111", region="us-east-1", service="rds", arn="arn:aws:rds:us-east-1:111111111111:db:db1")
    with pytest.raises(ValidationError):
        validate_proposal(proposed("ec2.start", {}, target=rds), settings)


def test_every_action_declares_impact_and_rollback():
    assert all(s.impact and s.rollback and s.risk in ("low", "medium", "high") for s in CATALOGUE.values())


def test_param_names_are_normalised_from_camel_or_pascal_case(settings):
    p = validate_proposal(proposed("ec2.restart_service", {"ServiceName": "nginx"}), settings)
    assert p.service_name == "nginx"
    p = validate_proposal(proposed("ec2.resize", {"instanceType": "t3.large"}), settings)
    assert p.instance_type == "t3.large"


def test_missing_param_error_names_expected_params(settings):
    with pytest.raises(ValidationError) as e:
        validate_proposal(proposed("ec2.restart_service", {}), settings)
    assert "service_name" in str(e.value)
