import json

import boto3
import pytest
from moto import mock_aws

from cloudops.config import Environment, Settings, account_for, execution_enabled, load_settings


def test_dev_and_qa_share_account(settings_dict):
    s = Settings.model_validate(settings_dict)
    assert account_for(s, Environment.DEV) == account_for(s, Environment.QA)


def test_defaults_match_spec(settings):
    assert settings.techops_group == "TechOPS Server Engineer Team"
    assert settings.approval_ttl_minutes == 240
    assert settings.clarification_timeout_minutes == 120
    assert settings.model_id == "us.amazon.nova-2-lite-v1:0"
    assert settings.bedrock_region == "us-east-1"


def test_load_settings_from_inline_json(monkeypatch, settings_dict):
    monkeypatch.setenv("CLOUDOPS_CONFIG", json.dumps(settings_dict))
    assert load_settings().regions == ["us-east-1", "ap-southeast-1"]


def test_load_settings_from_path(monkeypatch, tmp_path, settings_dict):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(settings_dict))
    monkeypatch.setenv("CLOUDOPS_CONFIG", str(p))
    assert load_settings().state_table == "cloudops-incidents"


@mock_aws
def test_execution_disabled_when_parameter_missing():
    assert execution_enabled(boto3.client("ssm")) is False


@mock_aws
@pytest.mark.parametrize("value,expected", [("true", True), ("false", False), ("TRUE", True), ("yes", False)])
def test_execution_flag_values(value, expected):
    ssm = boto3.client("ssm")
    ssm.put_parameter(Name="/cloudops/execution_enabled", Value=value, Type="String")
    assert execution_enabled(ssm) is expected


def test_example_settings_file_is_valid_without_generated_fields():
    import json
    from pathlib import Path
    data = json.loads(Path("config/settings.example.json").read_text(encoding="utf-8"))
    data.update(snow_secret_arn="x", hmac_secret_arn="y", state_table="t", transcript_bucket="b")
    s = Settings.model_validate(data)
    assert set(s.cleanup_path_sets) == {"linux_logs", "windows_temp"}


def test_resolution_code_default(settings):
    assert settings.snow_resolution_code == "Solution provided"
