"""Registry of read-only tools the agent may call, with scope checks and output hygiene."""
from __future__ import annotations

import json
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict

from cloudops.aws.sessions import SessionFactory
from cloudops.config import Settings, account_for
from cloudops.models import Environment
from cloudops.playbooks.loader import read_playbook
from cloudops.tools import compute, diagnostics, observe, services
from cloudops.tools.resolve import resolve_resources

OUTPUT_LIMIT = 20_000


class ToolRefused(Exception):
    pass


class ToolContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    factory: SessionFactory
    settings: Settings
    allowed_accounts: set[str]
    sweep: list = []  # SweepFinding list from cloudops.sweep (deterministic pre-checks)


TOOLS: list[dict] = []
_REGISTRY: dict[str, Callable[..., Any]] = {}


def register(name: str, fn: Callable[..., Any], description: str, input_schema: dict) -> None:
    """fn(factory, settings, **args) -> JSON-serialisable result."""
    global TOOLS
    TOOLS = [t for t in TOOLS if t["name"] != name] + [
        {"name": name, "description": description, "input_schema": input_schema}]
    _REGISTRY[name] = fn


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props),
            "additionalProperties": False}


_S = {"type": "string"}
_I = {"type": "integer"}
_LOC = {"account_id": {**_S, "description": "12-digit AWS account id"}, "region": {**_S, "description": "AWS region"}}


def _wrap(fn):
    return lambda f, s, **kw: fn(f, **kw)


def _resolve(f, s, application=None, environment=None, identifiers=None):
    env = Environment(environment) if environment else None
    return resolve_resources(f, s, application, env, identifiers or []).model_dump()


register("resolve_resources", _resolve,
         "Find AWS resources for the incident by Application/Environment tags and/or identifiers "
         "(instance id, IP, hostname, Name tag, RDS identifier, Lambda name).",
         _schema({"application": {"type": ["string", "null"]},
                  "environment": {"type": ["string", "null"], "enum": [e.value for e in Environment] + [None]},
                  "identifiers": {"type": "array", "items": _S}}, ["identifiers"]))
register("ec2_describe", _wrap(compute.ec2_describe),
         "EC2 instance state, status checks, type, platform, SSM status, volumes, security groups, tags.",
         _schema({**_LOC, "instance_id": _S}))
register("ec2_console_output", _wrap(compute.ec2_console_output),
         "Last 4,000 characters of the instance console output (boot problems, kernel panics).",
         _schema({**_LOC, "instance_id": _S}))
register("security_group_rules", _wrap(compute.security_group_rules),
         "Inbound/outbound rules for security groups.", _schema({**_LOC, "group_ids": {"type": "array", "items": _S}}))
register("elb_target_health", _wrap(compute.elb_target_health),
         "Health of targets in an ALB/NLB target group.", _schema({**_LOC, "target_group_arn": _S}))
register("cloudwatch_metrics", _wrap(observe.cloudwatch_metrics),
         "CloudWatch metric datapoints with min/max/avg/latest. Example: AWS/EC2 CPUUtilization {InstanceId: i-...}.",
         _schema({**_LOC, "namespace": _S, "metric_name": _S,
                  "dimensions": {"type": "object", "additionalProperties": _S},
                  "stat": {"type": "string", "enum": ["Average", "Maximum", "Minimum", "Sum", "SampleCount"]},
                  "period_minutes": _I, "lookback_hours": _I},
                 ["account_id", "region", "namespace", "metric_name", "dimensions"]))
register("cloudwatch_alarms", _wrap(observe.cloudwatch_alarms),
         "CloudWatch alarms whose dimensions reference the resource id.", _schema({**_LOC, "resource_id": _S}))
register("logs_query", _wrap(observe.logs_query),
         "Run a CloudWatch Logs Insights query (max 100 rows).",
         _schema({**_LOC, "log_group": _S, "query": _S, "lookback_minutes": _I},
                 ["account_id", "region", "log_group", "query"]))
register("health_events", _wrap(observe.health_events), "Open AWS Health events in the region.", _schema(dict(_LOC)))
register("recent_changes", _wrap(observe.recent_changes),
         "Recent write API calls (CloudTrail) and CodeDeploy deployments, optionally for one resource.",
         _schema({**_LOC, "resource_id": {"type": ["string", "null"]}, "lookback_hours": _I},
                 ["account_id", "region", "resource_id"]))
register("ecs_service_status", _wrap(services.ecs_service_status),
         "ECS service counts, deployments, events and recently stopped tasks with reasons.",
         _schema({**_LOC, "cluster": _S, "service": _S}))
register("rds_status", _wrap(services.rds_status),
         "RDS instance status, storage, CPU, connections and recent events.", _schema({**_LOC, "db_identifier": _S}))
register("lambda_status", _wrap(services.lambda_status),
         "Lambda configuration and last-hour errors, throttles, invocations, p95 duration.",
         _schema({**_LOC, "function_name": _S}))
register("bedrock_usage", _wrap(services.bedrock_usage),
         "Bedrock invocations, throttles and errors in the last hour.",
         _schema({**_LOC, "model_id": {"type": ["string", "null"]}}))
register("run_diagnostic", _wrap(diagnostics.run_diagnostic),
         "Run a read-only diagnostic on an SSM-managed instance (Linux or Windows). "
         "service_status needs {ServiceName}; connectivity_check needs {Host, Port}; others take {}.",
         _schema({**_LOC, "instance_id": _S, "diagnostic": {"type": "string", "enum": sorted(diagnostics.DIAGNOSTICS)},
                  "params": {"type": "object", "additionalProperties": _S}}))

register("read_playbook", lambda f, s, playbook_id: read_playbook(playbook_id),
         "Read a troubleshooting playbook by id (see the playbook index in your instructions).",
         _schema({"playbook_id": _S}))


def _scope_error(name: str, args: dict, ctx: ToolContext) -> str | None:
    if "account_id" in args and args["account_id"] not in ctx.allowed_accounts:
        return f"account {args['account_id']} is not allowed for this incident"
    if name == "resolve_resources" and args.get("environment"):
        try:
            acct = account_for(ctx.settings, Environment(args["environment"]))
        except (KeyError, ValueError):
            return f"environment {args['environment']} is not configured"
        if acct not in ctx.allowed_accounts:
            return f"environment {args['environment']} is not allowed for this incident"
    return None


def _render(name: str, payload: Any) -> str:
    body = json.dumps(payload, default=str, ensure_ascii=False)
    if len(body) > OUTPUT_LIMIT:
        body = body[:OUTPUT_LIMIT] + '\n{"truncated": true}'
    body = body.replace("</tool_output>", "<\\/tool_output>")
    return f'<tool_output name="{name}">\n{body}\n</tool_output>'


def dispatch(name: str, args: dict, ctx: ToolContext) -> str:
    if name not in _REGISTRY:
        raise ToolRefused(f"unknown tool {name!r}")
    err = _scope_error(name, args, ctx)
    if err:
        return _render(name, {"error": err})
    try:
        result = _REGISTRY[name](ctx.factory, ctx.settings, **args)
    except Exception as e:  # tool failures are evidence for the model, never crashes
        result = {"error": f"{type(e).__name__}: {e}"}
    return _render(name, result)
