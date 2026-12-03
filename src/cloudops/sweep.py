"""Deterministic health sweep: the same checks on every incident, before the model reasons.

Gives the model hard evidence up front, and lets code (not the model) decide that something is wrong.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from cloudops.aws.sessions import SessionFactory
from cloudops.config import Settings
from cloudops.models import ResourceRef
from cloudops.tools import compute, diagnostics, services

MAX_RESOURCES = 25


class SweepFinding(BaseModel):
    resource_arn: str
    check: str
    result: Literal["ok", "problem", "inconclusive"]
    evidence: str


def _f(ref: ResourceRef, check: str, result: str, evidence: str) -> SweepFinding:
    return SweepFinding(resource_arn=ref.arn, check=check, result=result, evidence=evidence)


def _ec2(f: SessionFactory, ref: ResourceRef) -> list[SweepFinding]:
    iid = ref.arn.rsplit("/", 1)[-1]
    d = compute.ec2_describe(f, ref.account_id, ref.region, iid)
    if d["state"] != "running":
        return [_f(ref, "instance state", "problem", f"state={d['state']} ({d['state_reason'] or 'no reason'})")]
    out = []
    healthy = d["system_status"] == "ok" and d["instance_status"] == "ok"
    out.append(_f(ref, "instance state", "ok" if healthy else "problem",
                  f"running; system={d['system_status']} instance={d['instance_status']}"))
    wanted = [s.strip() for s in (ref.tags.get("Services") or d["tags"].get("Services") or "").split(",") if s.strip()]
    for svc in wanted:
        if d["ssm_ping_status"] != "Online":
            out.append(_f(ref, f"service {svc}", "inconclusive", f"SSM agent is {d['ssm_ping_status']}; cannot check"))
            continue
        r = diagnostics.run_diagnostic(f, ref.account_id, ref.region, iid, "service_status", {"ServiceName": svc})
        first = (r.get("stdout") or "").strip().splitlines()
        status = first[0].strip() if first else "unknown"
        result = {"running": "ok", "stopped": "problem", "failed": "problem"}.get(status, "inconclusive")
        out.append(_f(ref, f"service {svc}", result, f"{svc} is {status}"))
    return out


def _ecs(f, ref):
    parts = ref.arn.split(":", 5)[5].split("/")
    cluster, name = (parts[1], parts[2]) if len(parts) == 3 else ("default", parts[1])
    s = services.ecs_service_status(f, ref.account_id, ref.region, cluster, name)
    ok = s["running"] >= s["desired"]
    reasons = "; ".join(t.get("stopped_reason") or "" for t in s.get("stopped_tasks", [])[:2])
    return [_f(ref, "ecs tasks", "ok" if ok else "problem",
               f"running {s['running']} of {s['desired']}" + (f"; recent stops: {reasons}" if reasons and not ok else ""))]


def _rds(f, ref):
    db = ref.arn.rsplit(":", 1)[-1]
    s = services.rds_status(f, ref.account_id, ref.region, db)
    out = [_f(ref, "db status", "ok" if s["status"] == "available" else "problem", f"status={s['status']}")]
    free, alloc = s.get("free_storage_gb"), s.get("allocated_gb")
    if free is not None and alloc:
        low = free < 0.1 * alloc
        out.append(_f(ref, "db free storage", "problem" if low else "ok", f"{free:.1f} GiB free of {alloc} GiB"))
    return out


def _lambda(f, ref):
    name = ref.arn.split(":function:", 1)[1].split(":")[0]
    s = services.lambda_status(f, ref.account_id, ref.region, name)
    bad = (s.get("errors_1h") or 0) > 0 or (s.get("throttles_1h") or 0) > 0
    out = [_f(ref, "lambda health", "problem" if bad else "ok",
              f"errors_1h={s.get('errors_1h')} throttles_1h={s.get('throttles_1h')}")]
    if s.get("reserved_concurrency") == 0:  # a configuration fault: true even with no recent traffic
        out.append(_f(ref, "lambda concurrency", "problem",
                      "reserved concurrency is 0: every invocation is throttled"))
    return out


_CHECKS = {"ec2": _ec2, "ecs": _ecs, "rds": _rds, "lambda": _lambda}


def health_sweep(f: SessionFactory, s: Settings, resources: list[ResourceRef]) -> list[SweepFinding]:
    findings: list[SweepFinding] = []
    for ref in resources[:MAX_RESOURCES]:
        check = _CHECKS.get(ref.service)
        if not check:
            continue
        try:
            findings.extend(check(f, ref))
        except Exception as e:  # a failed check is evidence, never a crash
            findings.append(_f(ref, f"{ref.service} check", "inconclusive", f"{type(e).__name__}: {e}"[:300]))
    return findings
