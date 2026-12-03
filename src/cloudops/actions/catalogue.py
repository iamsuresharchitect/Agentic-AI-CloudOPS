"""Typed catalogue of remediation actions. The agent may only propose these; the executor runs them."""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError

from cloudops.aws.sessions import SessionFactory
from cloudops.config import Settings
from cloudops.models import ProposedAction, ResourceRef


class UnknownAction(KeyError):
    pass


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrecheckResult(BaseModel):
    ok: bool
    reason: str = ""


class ExecutionResult(BaseModel):
    ok: bool
    request_ids: list[str] = []
    detail: str = ""


class VerifyResult(BaseModel):
    ok: bool
    evidence: str = ""


@dataclass
class ActionContext:
    factory: SessionFactory
    settings: Settings
    incident_sys_id: str
    verify_window_seconds: int = 300
    poll_seconds: float = 10
    recheck_seconds: float = 30
    sleep: Callable[[float], None] = field(default=time.sleep)
    deadline: float | None = None  # time.monotonic() value; waits never run past it (Lambda timeout guard)

    def remaining(self, wanted: float) -> float:
        if self.deadline is None:
            return wanted
        return max(0.0, min(wanted, self.deadline - time.monotonic()))

    def wait_until(self, predicate: Callable[[], bool], timeout: float | None = None) -> bool:
        deadline = time.monotonic() + self.remaining(self.verify_window_seconds if timeout is None else timeout)
        while True:
            if predicate():
                return True
            if time.monotonic() > deadline:
                return False
            self.sleep(self.poll_seconds)


Check = Callable[[ActionContext, ResourceRef, BaseModel], PrecheckResult]
Run = Callable[[ActionContext, ResourceRef, BaseModel], ExecutionResult]
Verify = Callable[[ActionContext, ResourceRef, BaseModel], VerifyResult]


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    service: str
    risk: Literal["low", "medium", "high"]
    impact: str
    rollback: str
    params_model: type[BaseModel]
    precheck: Check
    execute: Run
    verify: Verify
    validate: Callable[[Settings, BaseModel], None] | None = None


CATALOGUE: dict[str, ActionSpec] = {}


def register_action(spec: ActionSpec) -> ActionSpec:
    CATALOGUE[spec.action_id] = spec
    return spec


def get_action(action_id: str) -> ActionSpec:
    try:
        return CATALOGUE[action_id]
    except KeyError:
        raise UnknownAction(action_id) from None


def invalid(field_name: str, value, message: str) -> ValidationError:
    return ValidationError.from_exception_data("ProposedAction", [InitErrorDetails(
        type=PydanticCustomError("proposal", message), loc=(field_name,), input=value)])


def validate_proposal(a: ProposedAction, s: Settings) -> BaseModel:
    if a.action_id not in CATALOGUE:
        raise invalid("action_id", a.action_id, f"unknown action; allowed: {sorted(CATALOGUE)}")
    spec = CATALOGUE[a.action_id]
    if a.target.service != spec.service:
        raise invalid("target.service", a.target.service, f"{a.action_id} applies to {spec.service} resources")
    params = spec.params_model.model_validate(normalise_params(spec, a.params))
    if spec.validate:
        spec.validate(s, params)
    return params


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def normalise_params(spec: "ActionSpec", params: dict) -> dict:
    """Accept ServiceName / serviceName for service_name; unknown keys are left for validation to reject."""
    fields = set(spec.params_model.model_fields)
    return {(_snake(k) if k not in fields and _snake(k) in fields else k): v for k, v in (params or {}).items()}


def action_hash(incident_sys_id: str, proposal_id: str, actions: list[ProposedAction]) -> str:
    doc = {"incident": incident_sys_id, "proposal": proposal_id, "actions": [
        {"action_id": a.action_id, "account_id": a.target.account_id, "region": a.target.region,
         "arn": a.target.arn, "params": a.params} for a in actions]}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def request_id(resp: dict) -> list[str]:
    rid = (resp.get("ResponseMetadata") or {}).get("RequestId")
    return [rid] if rid else []


# Register the built-in actions.
from cloudops.actions import ec2 as _ec2  # noqa: E402,F401
from cloudops.actions import services as _services  # noqa: E402,F401
