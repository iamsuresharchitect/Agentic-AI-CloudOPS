"""Step: resolve the ticket, or hand it to TechOPS with the evidence."""
from __future__ import annotations

from cloudops.handlers.common import deps
from cloudops.models import AgentResult
from cloudops.snow import render

REASONS = {
    "handover": "The agent cannot fix this automatically.",
    "rejected": "TechOPS rejected the proposed fix.",
    "expired_final": "The proposed fix expired twice without approval.",
    "verify_failed": "The fix was applied but verification did not pass.",
    "blocked": "The approved fix was not executed because the target changed since approval (or a limit blocked it); "
               "nothing was changed.",
    "no_answer": "The caller did not answer the agent's question in time.",
    "exec_failed": "The approved fix could not be completed because AWS returned an error (see the execution note); "
                   "check the resource state.",
    "error": "The workflow stopped because of an error.",
}


def resolution_notes(result: AgentResult | None, execution: list[dict] | None) -> str:
    """What was wrong, what was done, and how it was verified (past tense, from the executor's own results)."""
    lines = ["[CloudOps Agent] Resolved."]
    if result and result.root_cause:
        lines.append(f"Root cause: {result.root_cause}")
    actions = {a.action_id: a for a in (result.proposed_actions if result else [])}
    for r in execution or []:
        a = actions.get(r.get("action_id"))
        target = a.target.arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1] if a else "target"
        params = f" ({', '.join(f'{k}={v}' for k, v in a.params.items())})" if a and a.params else ""
        lines.append(f"Executed {r.get('action_id')}{params} on {target}; AWS request {', '.join(r.get('request_ids') or []) or 'n/a'}.")
        lines.append(f"Verified: {r.get('evidence') or 'passed'}.")
    if len(lines) == 1:
        lines.append(result.summary if result else "Fix applied and verified.")
    return "\n".join(lines)


def handler(event, context):
    d = deps()
    sys_id, mode = event["incident_sys_id"], event["mode"]
    st = d.store.get(sys_id)
    result = AgentResult.model_validate(st.last_result) if st and st.last_result else None
    if st and st.proposal_sys_id and st.status == "awaiting_approval":
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "expired" if mode == "expired_final" else "withdrawn")
    if mode == "yielded":
        d.store.finish(sys_id, "yielded")
        return {"status": "yielded"}
    if mode == "resolve":
        notes = resolution_notes(result, st.execution if st else None)
        try:
            d.snow.resolve(sys_id, notes, close_code=d.settings.snow_resolution_code)
        except Exception as e:  # e.g. a data policy on the instance; never lose the outcome
            detail = getattr(getattr(e, "response", None), "text", "") or str(e)
            d.snow.add_work_note(sys_id, render.handover(result, (
                "The fix was applied and verified, but ServiceNow rejected resolving the ticket: "
                f"{detail[:400]}. Please resolve it manually (check settings snow_resolution_code).")))
            d.snow.assign(sys_id, None, d.settings.techops_group)
            d.store.finish(sys_id, "handed_over")
            return {"status": "handed_over"}
        d.store.finish(sys_id, "done")
        return {"status": "resolved"}
    reason = REASONS.get(mode, REASONS["error"])
    err = event.get("error") or {}
    if err:
        reason += f" ({err.get('Error', '')}: {str(err.get('Cause', ''))[:500]})"
    d.snow.add_work_note(sys_id, render.handover(result, reason))
    d.snow.assign(sys_id, None, d.settings.techops_group)
    d.store.finish(sys_id, "handed_over")
    return {"status": "handed_over"}
