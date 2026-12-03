"""ECS, RDS and Lambda remediation actions."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from pydantic import Field

from cloudops.actions.catalogue import (ActionContext, ActionSpec, ExecutionResult, Params, PrecheckResult,
                                        VerifyResult, register_action, request_id)
from cloudops.actions.ec2 import NoParams
from cloudops.models import ResourceRef


class CountParams(Params):
    desired_count: int = Field(ge=1)


class StorageParams(Params):
    new_allocated_gb: int = Field(ge=1, le=65536)


class ConcurrencyParams(Params):
    value: int = Field(ge=1)


class TimeoutParams(Params):
    seconds: int = Field(ge=1, le=900)


class MemoryParams(Params):
    mb: int = Field(ge=128, le=10240)


def _read(ctx: ActionContext, ref: ResourceRef, svc: str):
    return ctx.factory.read_client(svc, ref.account_id, ref.region)


def _fix(ctx: ActionContext, ref: ResourceRef, svc: str):
    return ctx.factory.fix_client(svc, ref.account_id, ref.region, ctx.incident_sys_id)


# ---------- ECS ----------

def _ecs_ids(ref: ResourceRef) -> tuple[str, str]:
    parts = ref.arn.split(":", 5)[5].split("/")  # service/cluster/name or service/name
    return (parts[1], parts[2]) if len(parts) == 3 else ("default", parts[1])


def _ecs_service(ctx, ref) -> dict:
    cluster, name = _ecs_ids(ref)
    svcs = _read(ctx, ref, "ecs").describe_services(cluster=cluster, services=[name])["services"]
    return svcs[0] if svcs else {}


def _pre_ecs_exists(ctx, ref, p) -> PrecheckResult:
    svc = _ecs_service(ctx, ref)
    if not svc or svc.get("status") not in (None, "ACTIVE"):
        return PrecheckResult(ok=False, reason="service not found or not ACTIVE")
    return PrecheckResult(ok=svc.get("desiredCount", 0) > 0, reason=f"desired={svc.get('desiredCount')}")


def _exec_force(ctx, ref, p) -> ExecutionResult:
    cluster, name = _ecs_ids(ref)
    resp = _fix(ctx, ref, "ecs").update_service(cluster=cluster, service=name, forceNewDeployment=True)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail="new deployment forced")


def _ecs_steady(ctx, ref, want: int | None = None) -> VerifyResult:
    last = {"e": ""}

    def ok():
        svc = _ecs_service(ctx, ref)
        desired, running = svc.get("desiredCount", 0), svc.get("runningCount", 0)
        primary = [d for d in svc.get("deployments", []) if d.get("status") == "PRIMARY"]
        rollout = primary[0].get("rolloutState", "COMPLETED") if primary else "UNKNOWN"
        last["e"] = f"running={running} desired={desired} rollout={rollout}"
        return running == desired and rollout == "COMPLETED" and (want is None or desired == want)

    good = ctx.wait_until(ok, timeout=max(ctx.verify_window_seconds, 1))
    return VerifyResult(ok=good, evidence=last["e"])


def _pre_count(ctx, ref, p: CountParams) -> PrecheckResult:
    svc = _ecs_service(ctx, ref)
    if not svc:
        return PrecheckResult(ok=False, reason="service not found")
    cur = svc.get("desiredCount", 0)
    limit = max(cur * 2, cur + 2)
    if p.desired_count == cur:
        return PrecheckResult(ok=False, reason=f"desired count is already {cur}")
    if p.desired_count > limit:
        return PrecheckResult(ok=False, reason=f"{p.desired_count} exceeds the bound {limit} (2x or +2 of {cur})")
    return PrecheckResult(ok=True, reason=f"{cur} -> {p.desired_count}")


def _exec_count(ctx, ref, p: CountParams) -> ExecutionResult:
    cluster, name = _ecs_ids(ref)
    resp = _fix(ctx, ref, "ecs").update_service(cluster=cluster, service=name, desiredCount=p.desired_count)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail=f"desired count set to {p.desired_count}")


register_action(ActionSpec(
    "ecs.force_new_deployment", "ecs", "low", "Replaces all tasks with fresh ones (rolling; brief capacity dip).",
    "None needed; same task definition.", NoParams, _pre_ecs_exists, _exec_force,
    lambda ctx, ref, p: _ecs_steady(ctx, ref)))
register_action(ActionSpec(
    "ecs.set_desired_count", "ecs", "low", "Changes the number of running tasks (bounded to 2x or +2); adds cost.",
    "Set the desired count back to the previous value.", CountParams, _pre_count, _exec_count,
    lambda ctx, ref, p: _ecs_steady(ctx, ref, p.desired_count)))


# ---------- RDS ----------

def _db_id(ref: ResourceRef) -> str:
    return ref.arn.rsplit(":", 1)[-1]


def _db(ctx, ref) -> dict:
    return _read(ctx, ref, "rds").describe_db_instances(DBInstanceIdentifier=_db_id(ref))["DBInstances"][0]


def _pre_db_available(ctx, ref, p) -> PrecheckResult:
    s = _db(ctx, ref)["DBInstanceStatus"]
    return PrecheckResult(ok=s == "available", reason=f"status is {s}")


def _pre_failover(ctx, ref, p) -> PrecheckResult:
    db = _db(ctx, ref)
    if not db.get("MultiAZ"):
        return PrecheckResult(ok=False, reason="instance is single-AZ; failover not possible")
    return _pre_db_available(ctx, ref, p)


def _exec_reboot(ctx, ref, p, failover: bool = False) -> ExecutionResult:
    kw = {"DBInstanceIdentifier": _db_id(ref)}
    if failover:
        kw["ForceFailover"] = True
    resp = _fix(ctx, ref, "rds").reboot_db_instance(**kw)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail="failover started" if failover else "reboot started")


def _verify_db_available(ctx, ref, p) -> VerifyResult:
    last = {"s": ""}

    def ok():
        last["s"] = _db(ctx, ref)["DBInstanceStatus"]
        return last["s"] == "available"

    return VerifyResult(ok=ctx.wait_until(ok, timeout=max(ctx.verify_window_seconds, 1) * 4), evidence=f"status {last['s']}")


def _recent_storage_change(ctx, ref) -> bool:
    try:
        events = _read(ctx, ref, "rds").describe_events(
            SourceIdentifier=_db_id(ref), SourceType="db-instance",
            StartTime=datetime.now(timezone.utc) - timedelta(hours=6))["Events"]
    except Exception:  # not available everywhere
        return False
    return any("storage" in (e.get("Message") or "").lower() for e in events)


def _pre_storage(ctx, ref, p: StorageParams) -> PrecheckResult:
    db = _db(ctx, ref)
    cur = db["AllocatedStorage"]
    if db.get("PendingModifiedValues", {}).get("AllocatedStorage"):
        return PrecheckResult(ok=False, reason="a storage modification is already pending")
    if p.new_allocated_gb <= cur:
        return PrecheckResult(ok=False, reason=f"new size must exceed current {cur} GiB")
    if p.new_allocated_gb > math.floor(cur * 1.5):
        return PrecheckResult(ok=False, reason=f"{p.new_allocated_gb} exceeds 1.5x current {cur} GiB")
    if _recent_storage_change(ctx, ref):
        return PrecheckResult(ok=False, reason="storage was modified in the last 6h (AWS limit)")
    return PrecheckResult(ok=True, reason=f"{cur} -> {p.new_allocated_gb} GiB")


def _exec_storage(ctx, ref, p: StorageParams) -> ExecutionResult:
    resp = _fix(ctx, ref, "rds").modify_db_instance(DBInstanceIdentifier=_db_id(ref),
                                                     AllocatedStorage=p.new_allocated_gb, ApplyImmediately=True)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail=f"storage set to {p.new_allocated_gb} GiB")


def _verify_storage(ctx, ref, p: StorageParams) -> VerifyResult:
    db = _db(ctx, ref)
    applied = db["AllocatedStorage"] == p.new_allocated_gb or \
        db.get("PendingModifiedValues", {}).get("AllocatedStorage") == p.new_allocated_gb
    ok = applied and db["DBInstanceStatus"] in ("available", "modifying", "storage-optimization")
    return VerifyResult(ok=ok, evidence=f"allocated={db['AllocatedStorage']} status={db['DBInstanceStatus']}")


register_action(ActionSpec(
    "rds.reboot", "rds", "medium", "Database reboot: a few minutes of downtime; connections dropped.",
    "None needed.", NoParams, _pre_db_available, _exec_reboot, _verify_db_available))
register_action(ActionSpec(
    "rds.failover", "rds", "medium", "Multi-AZ failover: 1-2 minutes of interruption; DNS endpoint moves.",
    "Failover again to return to the original AZ if needed.", NoParams, _pre_failover,
    lambda ctx, ref, p: _exec_reboot(ctx, ref, p, failover=True), _verify_db_available))
register_action(ActionSpec(
    "rds.increase_storage", "rds", "low",
    "Grows allocated storage (max 1.5x) with no downtime; storage-optimization runs for hours; next change ≥6h.",
    "RDS storage cannot be shrunk.", StorageParams, _pre_storage, _exec_storage, _verify_storage))


# ---------- Lambda ----------

def _fn_name(ref: ResourceRef) -> str:
    return ref.arn.split(":function:", 1)[1].split(":")[0]


def _fn_cfg(ctx, ref) -> dict:
    return _read(ctx, ref, "lambda").get_function_configuration(FunctionName=_fn_name(ref))


def _metric_sum(ctx, ref, name: str, seconds: int) -> float:
    cw = _read(ctx, ref, "cloudwatch")
    end = datetime.now(timezone.utc)
    pts = cw.get_metric_statistics(Namespace="AWS/Lambda", MetricName=name,
                                   Dimensions=[{"Name": "FunctionName", "Value": _fn_name(ref)}],
                                   StartTime=end - timedelta(seconds=max(seconds, 60)), EndTime=end, Period=60,
                                   Statistics=["Sum"])["Datapoints"]
    return sum(p["Sum"] for p in pts)


def _pre_cfg(field: str, attr: str):
    def check(ctx, ref, p) -> PrecheckResult:
        try:
            cfg = _fn_cfg(ctx, ref)
        except Exception as e:
            return PrecheckResult(ok=False, reason=f"function not readable: {type(e).__name__}")
        cur, new = cfg.get(field), getattr(p, attr)
        if cur == new:
            return PrecheckResult(ok=False, reason=f"{field} is already {cur}")
        return PrecheckResult(ok=True, reason=f"{field} {cur} -> {new}")
    return check


LAMBDA_MIN_UNRESERVED = 10  # AWS keeps at least this many executions unreserved per account


def _account_unreserved(ctx, ref) -> int | None:
    try:
        return _read(ctx, ref, "lambda").get_account_settings()["AccountLimit"]["UnreservedConcurrentExecutions"]
    except Exception:
        return None


def _reserved(ctx, ref) -> int | None:
    return _read(ctx, ref, "lambda").get_function_concurrency(FunctionName=_fn_name(ref)).get("ReservedConcurrentExecutions")


def _pre_concurrency(ctx, ref, p: ConcurrencyParams) -> PrecheckResult:
    try:
        cur = _reserved(ctx, ref)
    except Exception as e:
        return PrecheckResult(ok=False, reason=f"function not readable: {type(e).__name__}")
    if cur == p.value:
        return PrecheckResult(ok=False, reason=f"reserved concurrency is already {cur}")
    unreserved = _account_unreserved(ctx, ref)
    if unreserved is not None:
        after = unreserved + (cur or 0) - p.value
        if after < LAMBDA_MIN_UNRESERVED:
            return PrecheckResult(ok=False, reason=(
                f"setting {p.value} would leave {after} unreserved executions, below the AWS minimum of "
                f"{LAMBDA_MIN_UNRESERVED} for this account; propose lambda.remove_reserved_concurrency instead"))
    return PrecheckResult(ok=True, reason=f"reserved concurrency {cur} -> {p.value}")


def _pre_remove_concurrency(ctx, ref, p) -> PrecheckResult:
    try:
        cur = _reserved(ctx, ref)
    except Exception as e:
        return PrecheckResult(ok=False, reason=f"function not readable: {type(e).__name__}")
    if cur is None:
        return PrecheckResult(ok=False, reason="function has no reserved concurrency to remove")
    return PrecheckResult(ok=True, reason=f"remove reserved concurrency {cur} (use the shared account pool)")


def _exec_remove_concurrency(ctx, ref, p) -> ExecutionResult:
    resp = _fix(ctx, ref, "lambda").delete_function_concurrency(FunctionName=_fn_name(ref))
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail="reserved concurrency removed")


def _verify_remove_concurrency(ctx, ref, p) -> VerifyResult:
    cur = _reserved(ctx, ref)
    if cur is not None:
        return VerifyResult(ok=False, evidence=f"reserved concurrency is still {cur}")
    ctx.sleep(ctx.verify_window_seconds if ctx.poll_seconds else 0)
    n = _metric_sum(ctx, ref, "Throttles", ctx.verify_window_seconds)
    return VerifyResult(ok=n == 0, evidence=f"no reservation; throttles in last {ctx.verify_window_seconds}s: {n:g}")


def _exec_cfg(field: str, attr: str):
    def run(ctx, ref, p) -> ExecutionResult:
        resp = _fix(ctx, ref, "lambda").update_function_configuration(FunctionName=_fn_name(ref),
                                                                       **{field: getattr(p, attr)})
        return ExecutionResult(ok=True, request_ids=request_id(resp), detail=f"{field} set to {getattr(p, attr)}")
    return run


def _exec_concurrency(ctx, ref, p: ConcurrencyParams) -> ExecutionResult:
    resp = _fix(ctx, ref, "lambda").put_function_concurrency(FunctionName=_fn_name(ref),
                                                             ReservedConcurrentExecutions=p.value)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail=f"reserved concurrency set to {p.value}")


def _verify_cfg(field: str, attr: str, metric: str):
    def verify(ctx, ref, p) -> VerifyResult:
        cur = _fn_cfg(ctx, ref).get(field)
        if cur != getattr(p, attr):
            return VerifyResult(ok=False, evidence=f"{field} is {cur}")
        ctx.sleep(ctx.verify_window_seconds if ctx.poll_seconds else 0)
        n = _metric_sum(ctx, ref, metric, ctx.verify_window_seconds)
        return VerifyResult(ok=n == 0, evidence=f"{field}={cur}; {metric} in last {ctx.verify_window_seconds}s: {n:g}")
    return verify


def _verify_concurrency(ctx, ref, p: ConcurrencyParams) -> VerifyResult:
    cur = _read(ctx, ref, "lambda").get_function_concurrency(FunctionName=_fn_name(ref)).get("ReservedConcurrentExecutions")
    if cur != p.value:
        return VerifyResult(ok=False, evidence=f"reserved concurrency is {cur}")
    ctx.sleep(ctx.verify_window_seconds if ctx.poll_seconds else 0)
    n = _metric_sum(ctx, ref, "Throttles", ctx.verify_window_seconds)
    return VerifyResult(ok=n == 0, evidence=f"reserved={cur}; throttles in last {ctx.verify_window_seconds}s: {n:g}")


register_action(ActionSpec(
    "lambda.set_reserved_concurrency", "lambda", "low", "Changes reserved concurrency; no downtime.",
    "Set the previous value back.", ConcurrencyParams, _pre_concurrency, _exec_concurrency, _verify_concurrency))
register_action(ActionSpec(
    "lambda.remove_reserved_concurrency", "lambda", "low",
    "Removes the function's reserved concurrency so it uses the shared account pool; no downtime.",
    "Set reserved concurrency back to the previous value.", NoParams, _pre_remove_concurrency,
    _exec_remove_concurrency, _verify_remove_concurrency))
register_action(ActionSpec(
    "lambda.set_timeout", "lambda", "low", "Changes the function timeout (max 900s); no downtime; may raise cost.",
    "Set the previous timeout back.", TimeoutParams, _pre_cfg("Timeout", "seconds"), _exec_cfg("Timeout", "seconds"),
    _verify_cfg("Timeout", "seconds", "Errors")))
register_action(ActionSpec(
    "lambda.set_memory", "lambda", "low", "Changes function memory (and CPU share); no downtime; changes cost.",
    "Set the previous memory size back.", MemoryParams, _pre_cfg("MemorySize", "mb"), _exec_cfg("MemorySize", "mb"),
    _verify_cfg("MemorySize", "mb", "Errors")))
