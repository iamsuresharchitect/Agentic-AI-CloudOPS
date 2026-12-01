"""Step: run the approved actions. Deterministic code only — no model involved."""
from __future__ import annotations

from cloudops.actions.catalogue import ActionContext, action_hash, get_action, validate_proposal
from cloudops.config import execution_enabled
from cloudops.handlers.common import ExecutionDisabled, HashMismatch, deps, ensure_not_yielded, today
from cloudops.models import ProposedAction
from cloudops.snow import render


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = ensure_not_yielded(d, sys_id)
    if not execution_enabled(d.ssm):
        raise ExecutionDisabled("execution is disabled by /cloudops/execution_enabled")
    actions = [ProposedAction.model_validate(a) for a in (st.proposal or [])]
    if not actions or not st.proposal_id or action_hash(sys_id, st.proposal_id, actions) != st.action_hash:
        raise HashMismatch("stored proposal does not match the approved action hash")
    d.store.update(sys_id, status="executing")
    ctx = ActionContext(factory=d.factory, settings=d.settings, incident_sys_id=sys_id,
                        verify_window_seconds=d.verify_window_seconds, poll_seconds=d.poll_seconds,
                        recheck_seconds=d.recheck_seconds)
    results, ok = [], True
    for a in actions:
        spec = get_action(a.action_id)
        try:
            params = validate_proposal(a, d.settings)  # allowlists may have changed since approval
        except Exception as e:
            ok = False
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} blocked: no longer allowed ({e}).")
            break
        if not d.store.consume_rate(a.target.arn, today(), d.settings.max_actions_per_resource_per_day):
            ok = False
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} blocked by the rate limit "
                                         f"({d.settings.max_actions_per_resource_per_day} actions per resource per day).")
            break
        pre = spec.precheck(ctx, a.target, params)
        if not pre.ok:
            ok = False
            d.snow.add_work_note(sys_id, f"[CloudOps Agent] {a.action_id} not executed: precheck failed — "
                                         f"{pre.reason}. Nothing was changed.")
            results.append({"action_id": a.action_id, "precheck": pre.reason, "ok": False})
            break
        run = spec.execute(ctx, a.target, params)
        ver = spec.verify(ctx, a.target, params) if run.ok else None
        step_ok = run.ok and ver is not None and ver.ok
        d.snow.add_work_note(sys_id, render.execution(a.action_id, run, ver))
        results.append({"action_id": a.action_id, "ok": step_ok, "request_ids": run.request_ids,
                        "evidence": ver.evidence if ver else run.detail})
        if not step_ok:
            ok = False
            break
    if st.proposal_sys_id:
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "executed" if ok else "failed")
    d.store.update(sys_id, status="verifying")
    return {"incident_sys_id": sys_id, "execution_name": event.get("execution_name"), "ok": ok, "results": results}
