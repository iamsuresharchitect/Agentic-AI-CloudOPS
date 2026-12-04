"""Step: run the approved actions. Deterministic code only — no model involved."""
from __future__ import annotations

from cloudops.actions.catalogue import ActionContext, action_hash, get_action, validate_proposal
from cloudops.config import execution_enabled
import time

from cloudops.handlers.common import (AlreadyExecuted, ExecutionDisabled, HashMismatch, deps, ensure_not_yielded,
                                      today)

MANAGED_TAG = "cloudops:managed"
BUDGET_SECONDS = 780  # Lambda timeout is 900 s; leave room to post notes and return
from cloudops.models import ProposedAction
from cloudops.snow import render


def _live_tags(d, ref) -> dict:
    """Tags read from AWS right now (never from the proposal, which the model wrote)."""
    try:
        client = d.factory.read_client("resourcegroupstaggingapi", ref.account_id, ref.region)
        found = client.get_resources(ResourceARNList=[ref.arn]).get("ResourceTagMappingList", [])
        return {t["Key"]: t["Value"] for t in (found[0].get("Tags", []) if found else [])}
    except Exception:
        return {}


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = ensure_not_yielded(d, sys_id)
    if not execution_enabled(d.ssm):
        raise ExecutionDisabled("execution is disabled by /cloudops/execution_enabled")
    started = time.monotonic()
    actions = [ProposedAction.model_validate(a) for a in (st.proposal or [])]
    approved_hash = (event.get("approval") or {}).get("action_hash")
    if not actions or not st.proposal_id or not approved_hash or \
            action_hash(sys_id, st.proposal_id, actions) != approved_hash or approved_hash != st.action_hash:
        raise HashMismatch("proposal does not match the hash TechOPS approved")
    if not d.store.claim_execution(sys_id):
        raise AlreadyExecuted(f"approval for {sys_id} was already executed")
    ctx = ActionContext(factory=d.factory, settings=d.settings, incident_sys_id=sys_id,
                        verify_window_seconds=d.verify_window_seconds, poll_seconds=d.poll_seconds,
                        recheck_seconds=d.recheck_seconds, deadline=started + BUDGET_SECONDS)
    results, ok, stage = [], True, "done"
    for a in actions:
        spec = get_action(a.action_id)
        try:
            params = validate_proposal(a, d.settings)  # allowlists may have changed since approval
        except Exception as e:
            ok, stage = False, "blocked"
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} blocked: no longer allowed ({e}).")
            break
        if d.settings.require_managed_tag and _live_tags(d, a.target).get(MANAGED_TAG) != "true":
            ok, stage = False, "blocked"
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} blocked: {a.target.arn} is not tagged "
                                         f"{MANAGED_TAG}=true, so the agent may not change it. Nothing was changed.")
            break
        if not d.store.consume_rate(a.target.arn, today(), d.settings.max_actions_per_resource_per_day):
            ok, stage = False, "blocked"
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} blocked by the rate limit "
                                         f"({d.settings.max_actions_per_resource_per_day} actions per resource per day).")
            break
        pre = spec.precheck(ctx, a.target, params)
        if not pre.ok:
            ok, stage = False, "blocked"
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} not executed: precheck failed — "
                                         f"{pre.reason}. Nothing was changed.")
            results.append({"action_id": a.action_id, "precheck": pre.reason, "ok": False})
            break
        try:
            run = spec.execute(ctx, a.target, params)
        except Exception as e:  # AWS refused or failed the call: report it, never crash the workflow
            err = getattr(e, "response", {}).get("Error", {}) if hasattr(e, "response") else {}
            reason = f"{err.get('Code', type(e).__name__)}: {err.get('Message', str(e))}"[:500]
            ok, stage = False, "exec_failed"
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} failed: AWS refused the change ({reason}). "
                                         "Single-call actions change nothing when refused; check the resource state.")
            results.append({"action_id": a.action_id, "ok": False, "error": reason})
            break
        ver = spec.verify(ctx, a.target, params) if run.ok else None
        step_ok = run.ok and ver is not None and ver.ok
        d.snow.add_work_note(sys_id, render.execution(a.action_id, run, ver))
        results.append({"action_id": a.action_id, "ok": step_ok, "request_ids": run.request_ids,
                        "evidence": ver.evidence if ver else run.detail})
        if not step_ok:
            ok, stage = False, "verify_failed"
            break
    if st.proposal_sys_id:
        d.snow.set_proposed_fix_status(st.proposal_sys_id,
                                       {"done": "executed", "blocked": "withdrawn"}.get(stage, "failed"))
    d.store.update(sys_id, status="verifying", execution=results)
    return {"incident_sys_id": sys_id, "execution_name": event.get("execution_name"), "ok": ok, "stage": stage,
            "results": results}
