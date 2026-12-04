"""Runtime settings and the execution kill switch."""
from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel, Field

from cloudops.models import Environment

KILL_SWITCH_PARAM = "/cloudops/execution_enabled"


class Settings(BaseModel):
    accounts: dict[Environment, str]
    regions: list[str] = Field(default_factory=lambda: ["ap-southeast-1", "ap-south-1", "us-east-1", "eu-central-1"])
    read_role_name: str = "CloudOpsAgentReadOnly"
    fix_role_name: str = "CloudOpsAgentFix"
    bedrock_region: str = "us-east-1"
    model_id: str = "us.amazon.nova-2-lite-v1:0"
    prompt_cache: bool = True
    max_agent_turns: int = 20
    approval_ttl_minutes: int = 240
    clarification_timeout_minutes: int = 120
    max_actions_per_resource_per_day: int = 3
    snow_instance_url: str
    snow_secret_arn: str
    hmac_secret_arn: str
    techops_group: str = "TechOPS Server Engineer Team"
    agent_user: str = "cloudops.agent"
    trigger_category: str = "Infrastructure"
    snow_resolution_code: str = "Solution provided"
    require_managed_tag: bool = True  # only change resources tagged cloudops:managed=true (also enforced by IAM)  # must be a valid incident close_code on the instance
    allowed_services: list[str] = Field(default_factory=list)
    allowed_instance_types: list[str] = Field(default_factory=list)
    cleanup_path_sets: dict[str, list[str]] = Field(default_factory=dict)
    state_table: str
    transcript_bucket: str


def load_settings() -> Settings:
    raw = os.environ["CLOUDOPS_CONFIG"]
    text = raw if raw.lstrip().startswith("{") else Path(raw).read_text(encoding="utf-8")
    return Settings.model_validate(json.loads(text))


def account_for(settings: Settings, env: Environment) -> str:
    return settings.accounts[env]


def execution_enabled(ssm_client) -> bool:
    try:
        value = ssm_client.get_parameter(Name=KILL_SWITCH_PARAM)["Parameter"]["Value"]
    except ssm_client.exceptions.ParameterNotFound:
        return False
    return value.strip().lower() == "true"
