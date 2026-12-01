"""EC2 remediation actions."""
from __future__ import annotations

import re

from cloudops.actions.catalogue import (ActionContext, ActionSpec, ExecutionResult, Params, PrecheckResult,
                                        VerifyResult, invalid, register_action, request_id)
from cloudops.config import Settings
from cloudops.models import ResourceRef
from cloudops.tools.compute import _ssm_ping
from cloudops.tools.diagnostics import FIX_DOCUMENTS, run_diagnostic, wait_for_command

DISK_OK_PERCENT = 85
PATH_SET_PLATFORM = {"linux_logs": "linux", "windows_temp": "windows"}


class NoParams(Params):
    pass


class RestartServiceParams(Params):
    service_name: str


class CleanupParams(Params):
    path_set: str


class ResizeParams(Params):
    instance_type: str


class ExtendVolumeParams(Params):
    volume_id: str
    new_size_gb: int


# ---------- helpers ----------

def _iid(ref: ResourceRef) -> str:
    return ref.arn.rsplit("/", 1)[-1]


def _read(ctx: ActionContext, ref: ResourceRef, service: str = "ec2"):
    return ctx.factory.read_client(service, ref.account_id, ref.region)


def _fix(ctx: ActionContext, ref: ResourceRef, service: str = "ec2"):
    return ctx.factory.fix_client(service, ref.account_id, ref.region, ctx.incident_sys_id)


def _instance(ctx, ref) -> dict:
    return _read(ctx, ref).describe_instances(InstanceIds=[_iid(ref)])["Reservations"][0]["Instances"][0]


def _state(ctx, ref) -> str:
    return _instance(ctx, ref)["State"]["Name"]


def _platform(ctx, ref) -> str:
    return "windows" if (_instance(ctx, ref).get("Platform") or "").lower() == "windows" else "linux"


def _checks_ok(ctx, ref) -> tuple[bool, str]:
    st = _read(ctx, ref).describe_instance_status(InstanceIds=[_iid(ref)], IncludeAllInstances=True)["InstanceStatuses"]
    if not st:
        return False, "no status reported"
    s = st[0]
    state = s["InstanceState"]["Name"]
    sys_s, inst_s = s.get("SystemStatus", {}).get("Status"), s.get("InstanceStatus", {}).get("Status")
    return state == "running" and sys_s == "ok" and inst_s == "ok", f"state={state} system={sys_s} instance={inst_s}"


def _verify_running(ctx, ref) -> VerifyResult:
    last = {"e": ""}

    def ok():
        good, last["e"] = _checks_ok(ctx, ref)
        return good

    good = ctx.wait_until(ok)
    return VerifyResult(ok=good, evidence=last["e"])


def _wait_state(ctx, ref, target: str, timeout: float = 600) -> bool:
    return ctx.wait_until(lambda: _state(ctx, ref) == target, timeout=timeout)


def _service_status(ctx, ref, name: str) -> str:
    out = run_diagnostic(ctx.factory, ref.account_id, ref.region, _iid(ref), "service_status", {"ServiceName": name})
    if out["status"] == "unavailable":
        return "unavailable"
    lines = [line.strip() for line in out.get("stdout", "").splitlines() if line.strip()]
    return lines[0] if lines else "unknown"


def _ssm_online(ctx, ref) -> bool:
    return _ssm_ping(ctx.factory, ref.account_id, ref.region, _iid(ref)) == "Online"


def _run_fix_document(ctx, ref, doc_key: str, params: dict[str, str], timeout_s: int = 600) -> ExecutionResult:
    ssm = _fix(ctx, ref, "ssm")
    cmd = ssm.send_command(DocumentName=FIX_DOCUMENTS[doc_key], InstanceIds=[_iid(ref)],
                           Parameters={k: [v] for k, v in params.items()}, TimeoutSeconds=timeout_s,
                           Comment=f"cloudops {doc_key} {ctx.incident_sys_id}")
    cid = cmd["Command"]["CommandId"]
    inv = wait_for_command(ssm, cid, _iid(ref), timeout_s=int(ctx.remaining(timeout_s)), poll_s=ctx.poll_seconds or 0.01)
    detail = ((inv.get("StandardOutputContent") or "") + (inv.get("StandardErrorContent") or ""))[-2000:]
    return ExecutionResult(ok=inv["Status"] == "Success", request_ids=[cid], detail=f"{inv['Status']}: {detail}")


def max_disk_use_percent(stdout: str) -> float | None:
    linux = [float(m) for m in re.findall(r"\s(\d{1,3})%\s+/\S*", stdout)]
    if linux:
        return max(linux)
    win = []
    for m in re.finditer(r"^\s*([A-Z])\s+([\d.]+)\s+([\d.]+)\s*$", stdout, re.M):
        used, free = float(m.group(2)), float(m.group(3))
        if used + free > 0:
            win.append(100 * used / (used + free))
    return max(win) if win else None


# ---------- start / reboot / stop-start ----------

def _pre_start(ctx, ref, p) -> PrecheckResult:
    s = _state(ctx, ref)
    if s == "running":
        return PrecheckResult(ok=False, reason="instance is already running")
    return PrecheckResult(ok=s == "stopped", reason=f"instance state is {s}")


def _exec_start(ctx, ref, p) -> ExecutionResult:
    resp = _fix(ctx, ref).start_instances(InstanceIds=[_iid(ref)])
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail="StartInstances sent")


def _pre_running(ctx, ref, p) -> PrecheckResult:
    s = _state(ctx, ref)
    return PrecheckResult(ok=s == "running", reason=f"instance state is {s}")


def _exec_reboot(ctx, ref, p) -> ExecutionResult:
    resp = _fix(ctx, ref).reboot_instances(InstanceIds=[_iid(ref)])
    ctx.sleep(ctx.recheck_seconds)
    return ExecutionResult(ok=True, request_ids=request_id(resp), detail="RebootInstances sent")


def _exec_stop_start(ctx, ref, p) -> ExecutionResult:
    ec2 = _fix(ctx, ref)
    ids = request_id(ec2.stop_instances(InstanceIds=[_iid(ref)]))
    if not _wait_state(ctx, ref, "stopped"):
        return ExecutionResult(ok=False, request_ids=ids, detail="instance did not reach stopped; start not attempted")
    ids += request_id(ec2.start_instances(InstanceIds=[_iid(ref)]))
    return ExecutionResult(ok=True, request_ids=ids, detail="stopped and started")


def _verify_running_wrap(ctx, ref, p) -> VerifyResult:
    return _verify_running(ctx, ref)


register_action(ActionSpec(
    "ec2.start", "ec2", "low", "Starts a stopped instance (boot takes 1-3 minutes).",
    "Stop the instance again if it should not be running.", NoParams, _pre_start, _exec_start, _verify_running_wrap))
register_action(ActionSpec(
    "ec2.reboot", "ec2", "medium", "OS reboot: about 2-5 minutes of downtime.",
    "None needed; a reboot keeps the instance, volumes and IPs.", NoParams, _pre_running, _exec_reboot,
    _verify_running_wrap))
register_action(ActionSpec(
    "ec2.stop_start", "ec2", "medium",
    "Stop then start (moves to new host hardware): 3-10 minutes downtime; instance-store data lost; "
    "public IP changes unless an Elastic IP is attached.",
    "None possible for lost instance-store data; IP changes need DNS update.", NoParams, _pre_running,
    _exec_stop_start, _verify_running_wrap))


# ---------- restart service ----------

def _val_service(s: Settings, p: RestartServiceParams) -> None:
    if p.service_name not in s.allowed_services:
        raise invalid("params.service_name", p.service_name, f"service not allowlisted: {s.allowed_services}")


def _pre_restart(ctx, ref, p: RestartServiceParams) -> PrecheckResult:
    if _state(ctx, ref) != "running":
        return PrecheckResult(ok=False, reason="instance is not running")
    if not _ssm_online(ctx, ref):
        return PrecheckResult(ok=False, reason="SSM agent is not Online; cannot manage the service")
    status = _service_status(ctx, ref, p.service_name)
    if status == "running":
        return PrecheckResult(ok=False, reason=f"service {p.service_name} is already running")
    if status in ("stopped", "failed"):
        return PrecheckResult(ok=True, reason=f"service {p.service_name} is {status}")
    return PrecheckResult(ok=False, reason=f"service {p.service_name} status is {status}")


def _exec_restart(ctx, ref, p: RestartServiceParams) -> ExecutionResult:
    return _run_fix_document(ctx, ref, "restart_service", {"ServiceName": p.service_name}, timeout_s=120)


def _verify_restart(ctx, ref, p: RestartServiceParams) -> VerifyResult:
    first = _service_status(ctx, ref, p.service_name)
    if first != "running":
        return VerifyResult(ok=False, evidence=f"service {p.service_name} is {first} after restart")
    ctx.sleep(ctx.recheck_seconds)
    second = _service_status(ctx, ref, p.service_name)
    return VerifyResult(ok=second == "running",
                        evidence=f"service {p.service_name}: {first}, then {second} {ctx.recheck_seconds}s later")


register_action(ActionSpec(
    "ec2.restart_service", "ec2", "low", "Restarts one allowlisted OS service: seconds of interruption.",
    "None needed; if it crashes again the agent hands over rather than retrying.", RestartServiceParams,
    _pre_restart, _exec_restart, _verify_restart, _val_service))


# ---------- cleanup disk ----------

def _val_cleanup(s: Settings, p: CleanupParams) -> None:
    if p.path_set not in PATH_SET_PLATFORM or p.path_set not in s.cleanup_path_sets:
        raise invalid("params.path_set", p.path_set, f"unknown path set; allowed: {sorted(PATH_SET_PLATFORM)}")


def _pre_cleanup(ctx, ref, p: CleanupParams) -> PrecheckResult:
    if not _ssm_online(ctx, ref):
        return PrecheckResult(ok=False, reason="SSM agent is not Online")
    plat = _platform(ctx, ref)
    if PATH_SET_PLATFORM[p.path_set] != plat:
        return PrecheckResult(ok=False, reason=f"path set {p.path_set} does not match platform {plat}")
    return PrecheckResult(ok=True, reason="SSM online, platform matches")


def _exec_cleanup(ctx, ref, p: CleanupParams) -> ExecutionResult:
    return _run_fix_document(ctx, ref, "cleanup_disk", {"PathSet": p.path_set})


def _verify_disk(ctx, ref, p) -> VerifyResult:
    out = run_diagnostic(ctx.factory, ref.account_id, ref.region, _iid(ref), "disk_usage", {})
    pct = max_disk_use_percent(out.get("stdout", ""))
    if pct is None:
        return VerifyResult(ok=False, evidence="could not read disk usage")
    return VerifyResult(ok=pct < DISK_OK_PERCENT, evidence=f"highest filesystem use {pct:.0f}%")


register_action(ActionSpec(
    "ec2.cleanup_disk", "ec2", "low",
    "Deletes files older than 7 days in fixed log/temp locations only; no downtime.",
    "Deleted files cannot be restored (only rotated logs and temp files are in scope).", CleanupParams,
    _pre_cleanup, _exec_cleanup, _verify_disk, _val_cleanup))


# ---------- resize ----------

def _val_resize(s: Settings, p: ResizeParams) -> None:
    if p.instance_type not in s.allowed_instance_types:
        raise invalid("params.instance_type", p.instance_type, f"type not allowlisted: {s.allowed_instance_types}")


def _pre_resize(ctx, ref, p: ResizeParams) -> PrecheckResult:
    inst = _instance(ctx, ref)
    if inst["InstanceType"] == p.instance_type:
        return PrecheckResult(ok=False, reason=f"instance is already {p.instance_type}")
    s = inst["State"]["Name"]
    return PrecheckResult(ok=s in ("running", "stopped"), reason=f"instance state is {s}")


def _exec_resize(ctx, ref, p: ResizeParams) -> ExecutionResult:
    ec2 = _fix(ctx, ref)
    was_running = _state(ctx, ref) == "running"
    ids: list[str] = []
    if was_running:
        ids += request_id(ec2.stop_instances(InstanceIds=[_iid(ref)]))
        if not _wait_state(ctx, ref, "stopped"):
            return ExecutionResult(ok=False, request_ids=ids, detail="did not reach stopped; type not changed")
    ids += request_id(ec2.modify_instance_attribute(InstanceId=_iid(ref), InstanceType={"Value": p.instance_type}))
    if was_running:
        ids += request_id(ec2.start_instances(InstanceIds=[_iid(ref)]))
    return ExecutionResult(ok=True, request_ids=ids,
                           detail=f"type set to {p.instance_type}" + ("; started" if was_running else ""))


def _verify_resize(ctx, ref, p: ResizeParams) -> VerifyResult:
    inst = _instance(ctx, ref)
    if inst["InstanceType"] != p.instance_type:
        return VerifyResult(ok=False, evidence=f"type is {inst['InstanceType']}")
    if inst["State"]["Name"] == "stopped":
        return VerifyResult(ok=True, evidence=f"type {p.instance_type}; instance left stopped as before")
    v = _verify_running(ctx, ref)
    return VerifyResult(ok=v.ok, evidence=f"type {p.instance_type}; {v.evidence}")


register_action(ActionSpec(
    "ec2.resize", "ec2", "medium", "Changes instance type: stop/start, 3-10 minutes downtime.",
    "Resize back to the previous type (same downtime).", ResizeParams, _pre_resize, _exec_resize, _verify_resize,
    _val_resize))


# ---------- extend volume ----------

def _val_extend(s: Settings, p: ExtendVolumeParams) -> None:
    if not 1 <= p.new_size_gb <= 16384:
        raise invalid("params.new_size_gb", p.new_size_gb, "size must be 1-16384 GiB")


def _pre_extend(ctx, ref, p: ExtendVolumeParams) -> PrecheckResult:
    ec2 = _read(ctx, ref)
    vols = ec2.describe_volumes(VolumeIds=[p.volume_id])["Volumes"]
    if not vols or not any(a.get("InstanceId") == _iid(ref) for a in vols[0].get("Attachments", [])):
        return PrecheckResult(ok=False, reason=f"volume {p.volume_id} is not attached to {_iid(ref)}")
    size = vols[0]["Size"]
    if p.new_size_gb <= size:
        return PrecheckResult(ok=False, reason=f"new size {p.new_size_gb} must exceed current {size} GiB")
    if p.new_size_gb > 2 * size:
        return PrecheckResult(ok=False, reason=f"new size {p.new_size_gb} exceeds 2x current {size} GiB")
    try:
        mods = ec2.describe_volumes_modifications(VolumeIds=[p.volume_id]).get("VolumesModifications", [])
    except Exception:  # not available in every environment
        mods = []
    if any(m.get("ModificationState") in ("modifying", "optimizing") for m in mods):
        return PrecheckResult(ok=False, reason="a modification is already in progress (AWS allows one per 6h)")
    return PrecheckResult(ok=True, reason=f"{size} -> {p.new_size_gb} GiB")


def _exec_extend(ctx, ref, p: ExtendVolumeParams) -> ExecutionResult:
    resp = _fix(ctx, ref).modify_volume(VolumeId=p.volume_id, Size=p.new_size_gb)
    ids = request_id(resp)

    def resized():
        return _read(ctx, ref).describe_volumes(VolumeIds=[p.volume_id])["Volumes"][0]["Size"] == p.new_size_gb

    if not ctx.wait_until(resized, timeout=900):
        return ExecutionResult(ok=False, request_ids=ids, detail="volume modification did not complete")
    if not _ssm_online(ctx, ref):
        return ExecutionResult(ok=False, request_ids=ids,
                               detail="volume grown but filesystem not extended: SSM agent offline")
    mount = "C" if _platform(ctx, ref) == "windows" else "/"
    fs = _run_fix_document(ctx, ref, "extend_filesystem", {"MountPoint": mount})
    return ExecutionResult(ok=fs.ok, request_ids=ids + fs.request_ids, detail=f"volume {p.new_size_gb} GiB; {fs.detail}")


def _verify_extend(ctx, ref, p: ExtendVolumeParams) -> VerifyResult:
    size = _read(ctx, ref).describe_volumes(VolumeIds=[p.volume_id])["Volumes"][0]["Size"]
    if size != p.new_size_gb:
        return VerifyResult(ok=False, evidence=f"volume is {size} GiB")
    disk = _verify_disk(ctx, ref, p)
    return VerifyResult(ok=disk.ok, evidence=f"volume {size} GiB; {disk.evidence}")


register_action(ActionSpec(
    "ec2.extend_volume", "ec2", "medium",
    "Grows an EBS volume (max 2x) and its filesystem online; no downtime; one change per volume per 6h.",
    "EBS volumes cannot be shrunk; restore from snapshot if needed.", ExtendVolumeParams, _pre_extend, _exec_extend,
    _verify_extend, _val_extend))
