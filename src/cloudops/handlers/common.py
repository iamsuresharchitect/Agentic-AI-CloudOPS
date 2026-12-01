"""Shared wiring for Lambda handlers: dependencies, errors, helpers."""
from __future__ import annotations

import base64
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from cloudops.config import Settings, account_for
from cloudops.models import Environment, Incident
from cloudops.security import verify_signature


class Yielded(Exception):
    """A TechOPS engineer took the ticket; the workflow stops quietly."""


class ExecutionDisabled(Exception):
    """Kill switch /cloudops/execution_enabled is not 'true'."""


class HashMismatch(Exception):
    """Stored proposal no longer matches the approved action hash."""


class AlreadyExecuted(Exception):
    """This approval was already executed (or is executing); never run it twice."""


@dataclass
class Deps:
    settings: Settings
    store: Any
    snow: Any
    sfn: Any
    ssm: Any
    factory: Any
    brain: Callable[[], Any]
    hmac_secret: bytes
    state_machine_arn: str
    poll_seconds: float = 10
    verify_window_seconds: int = 300
    recheck_seconds: float = 30


class Lazy:
    """Builds the wrapped object on first attribute access, so a missing/empty secret only fails the calls that need
    it (e.g. intake still rejects unsigned requests with 401 before ServiceNow credentials exist)."""

    def __init__(self, build: Callable[[], Any]):
        self._build, self._obj = build, None

    def __getattr__(self, name: str):
        if self._obj is None:
            self._obj = self._build()
        return getattr(self._obj, name)


_DEPS: Deps | None = None


def set_deps(d: Deps | None) -> None:
    global _DEPS
    _DEPS = d


def deps() -> Deps:
    global _DEPS
    if _DEPS is None:
        _DEPS = _build_from_environment()
    return _DEPS


def _build_from_environment() -> Deps:  # pragma: no cover - exercised in AWS only
    import boto3

    from cloudops.agent.brain import NovaBrain
    from cloudops.aws.sessions import SessionFactory
    from cloudops.config import load_settings
    from cloudops.snow.client import ServiceNowClient
    from cloudops.store import StateStore

    s = load_settings()
    sm = boto3.client("secretsmanager")
    hmac_secret = sm.get_secret_value(SecretId=s.hmac_secret_arn)["SecretString"].encode()

    def snow_client():
        secret = json.loads(sm.get_secret_value(SecretId=s.snow_secret_arn)["SecretString"])
        return ServiceNowClient(s.snow_instance_url, secret["client_id"], secret["client_secret"])

    return Deps(settings=s, store=StateStore(s.state_table, s.transcript_bucket),
                snow=Lazy(snow_client),
                sfn=boto3.client("stepfunctions"), ssm=boto3.client("ssm"), factory=SessionFactory(s),
                brain=lambda: NovaBrain(s), hmac_secret=hmac_secret,
                state_machine_arn=os.environ.get("STATE_MACHINE_ARN", ""))


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def allowed_accounts(settings: Settings, inc: Incident) -> set[str]:
    if inc.environment is not None:
        return {account_for(settings, inc.environment)}
    prod = settings.accounts.get(Environment.PROD)
    return {a for e, a in settings.accounts.items() if e != Environment.PROD and a != prod}


_ID = re.compile(r"\b(i-[0-9a-f]{8,17}|(?:\d{1,3}\.){3}\d{1,3})\b")


def identifiers_in(inc: Incident) -> list[str]:
    return list(dict.fromkeys(_ID.findall(f"{inc.short_description}\n{inc.description}")))


# ---------- API Gateway ----------

def response(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def verified_body(event: dict, secret: bytes) -> dict | None:
    """Returns the parsed JSON body if the HMAC signature is valid, else None."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    raw = event.get("body") or ""
    body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    if not verify_signature(body, headers.get("x-cloudops-timestamp", ""), headers.get("x-cloudops-signature", ""),
                            secret):
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def ensure_not_yielded(d: Deps, sys_id: str):
    st = d.store.get(sys_id)
    if st is None:
        raise RuntimeError(f"no workflow state for incident {sys_id}")
    if st.yielded:
        raise Yielded(f"incident {sys_id} was taken over by TechOPS")
    return st
