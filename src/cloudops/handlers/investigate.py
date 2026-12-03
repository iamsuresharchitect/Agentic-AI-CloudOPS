"""Step: run the agent investigation and post findings."""
from __future__ import annotations

from cloudops.handlers.common import allowed_accounts, deps, ensure_not_yielded, identifiers_in
from cloudops.models import AgentResult
from cloudops.snow import render
from cloudops.sweep import health_sweep
from cloudops.tools.registry import ToolContext
from cloudops.tools.resolve import resolve_resources


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = ensure_not_yielded(d, sys_id)
    inc = d.snow.get_incident(sys_id)
    ctx = ToolContext(factory=d.factory, settings=d.settings, allowed_accounts=allowed_accounts(d.settings, inc))
    resolved = resolve_resources(d.factory, d.settings, inc.application, inc.environment, identifiers_in(inc))
    ctx.sweep = health_sweep(d.factory, d.settings, resolved.resources)
    prior = AgentResult.model_validate(st.last_result) if st.last_result else None
    result, transcript = d.brain().investigate(inc, resolved, ctx, prior=prior, caller_reply=event.get("caller_reply"))
    if result.outcome.value == "needs_info" and st.questions >= 1:
        result = AgentResult(
            summary=result.summary, environment=result.environment, resources=result.resources, checks=result.checks,
            root_cause=result.root_cause or "Not determined: the affected resources could not be identified.",
            confidence="low", outcome="cannot_fix",
            justification_category="root_cause_unknown",
            justification="The caller's answer did not identify the affected resources; the agent asks only once.",
            next_steps=["TechOPS to confirm the application/environment with the caller and set the incident's "
                        "Application and Environment fields."])
    key = d.store.put_transcript(sys_id, event.get("execution_name", "manual"), transcript.model_dump())
    attempts = st.attempts + 1
    d.store.update(sys_id, last_result=result.model_dump(mode="json"), attempts=attempts, status="investigating")
    d.snow.add_work_note(sys_id, render.findings(result, resolved, key, ctx.sweep))
    return {"incident_sys_id": sys_id, "execution_name": event.get("execution_name"),
            "outcome": result.outcome.value, "attempts": attempts}
