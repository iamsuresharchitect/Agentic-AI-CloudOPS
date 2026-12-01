"""Run allowlisted, read-only SSM diagnostic documents on an instance."""
from __future__ import annotations

import time

from cloudops.aws.sessions import SessionFactory
from cloudops.tools.compute import _ssm_ping

DIAGNOSTICS: dict[str, str] = {
    "top_processes": "CloudOps-Diag-TopProcesses",
    "disk_usage": "CloudOps-Diag-DiskUsage",
    "service_status": "CloudOps-Diag-ServiceStatus",
    "recent_system_logs": "CloudOps-Diag-RecentSystemLogs",
    "connectivity_check": "CloudOps-Diag-Connectivity",
}
_PARAMS: dict[str, set[str]] = {
    "service_status": {"ServiceName"},
    "connectivity_check": {"Host", "Port"},
}
FIX_DOCUMENTS: dict[str, str] = {
    "restart_service": "CloudOps-Fix-RestartService",
    "cleanup_disk": "CloudOps-Fix-CleanupDisk",
    "extend_filesystem": "CloudOps-Fix-ExtendFilesystem",
}
_TERMINAL = {"Success", "Failed", "Cancelled", "TimedOut", "Cancelling"}
STDOUT_LIMIT, STDERR_LIMIT = 8000, 2000


STEP_NAMES = ("linux", "windows")  # the step names used in every CloudOps-* document
_SKIPPED = "Step execution skipped"


def _step_output(ssm, command_id: str, instance_id: str, inv: dict) -> dict:
    """Our documents have a linux and a windows step; SSM only returns output per step (PluginName).
    Return the invocation for the step that actually ran, with its stdout/stderr."""
    for step in STEP_NAMES:
        try:
            s = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id, PluginName=step)
        except Exception:  # step not in this document
            continue
        if _SKIPPED not in (s.get("StandardOutputContent") or ""):
            return {**inv, "StandardOutputContent": s.get("StandardOutputContent") or "",
                    "StandardErrorContent": s.get("StandardErrorContent") or ""}
    return {**inv, "StandardOutputContent": inv.get("StandardOutputContent") or "",
            "StandardErrorContent": inv.get("StandardErrorContent") or ""}


def wait_for_command(ssm, command_id: str, instance_id: str, timeout_s: int = 60, poll_s: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            inv = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
            if inv["Status"] in _TERMINAL or time.monotonic() > deadline:
                return _step_output(ssm, command_id, instance_id, inv)
        except Exception as e:  # InvocationDoesNotExist right after send_command
            if "InvocationDoesNotExist" not in type(e).__name__ + str(e) or time.monotonic() > deadline:
                raise
        time.sleep(poll_s)


def run_diagnostic(f: SessionFactory, account_id: str, region: str, instance_id: str, diagnostic: str,
                   params: dict[str, str]) -> dict:
    if diagnostic not in DIAGNOSTICS:
        raise ValueError(f"unknown diagnostic {diagnostic!r}; allowed: {sorted(DIAGNOSTICS)}")
    expected = _PARAMS.get(diagnostic, set())
    if set(params) != expected:
        raise ValueError(f"diagnostic {diagnostic!r} takes parameters {sorted(expected)}, got {sorted(params)}")
    if _ssm_ping(f, account_id, region, instance_id) != "Online":
        return {"status": "unavailable", "reason": "instance is not SSM-managed or SSM agent offline"}
    ssm = f.read_client("ssm", account_id, region)
    cmd = ssm.send_command(DocumentName=DIAGNOSTICS[diagnostic], InstanceIds=[instance_id],
                           Parameters={k: [str(v)] for k, v in params.items()}, TimeoutSeconds=60,
                           Comment=f"cloudops diag {diagnostic}")
    inv = wait_for_command(ssm, cmd["Command"]["CommandId"], instance_id)
    return {"status": inv["Status"],
            "stdout": (inv.get("StandardOutputContent") or "")[:STDOUT_LIMIT],
            "stderr": (inv.get("StandardErrorContent") or "")[:STDERR_LIMIT]}
