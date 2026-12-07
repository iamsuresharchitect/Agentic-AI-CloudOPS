"""POST /intake — ServiceNow Business Rule events."""
from __future__ import annotations

import json
import time

from cloudops.handlers.common import deps, response, verified_body
from cloudops.store import TERMINAL

EVENTS = {"incident.created", "incident.updated", "caller.replied", "incident.reinvestigate"}


def _is_human_techops(d, user_sys_id: str | None) -> bool:
    if not user_sys_id:
        return False
    if d.snow.user_name(user_sys_id) == d.settings.agent_user:
        return False
    return d.snow.is_member(user_sys_id, d.settings.techops_group)


def _yield(d, sys_id: str, st) -> None:
    d.store.mark_yielded(sys_id)
    if st.wait_kind:
        w = d.store.take_wait(sys_id, st.wait_kind)
        if w:
            d.sfn.send_task_failure(taskToken=w.task_token, error="Yielded", cause="TechOPS engineer took the ticket")
    if st.proposal_sys_id and st.status == "awaiting_approval":
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "withdrawn")
    d.snow.add_work_note(sys_id, "[CloudOps Agent] A TechOPS engineer has taken this incident; the agent is stepping "
                                 "back. Any pending proposed fix is withdrawn. Findings so far are in earlier notes.")


def _start(d, inc, sys_id: str, note: str):
    name = f"inc-{inc.number}-{int(time.time() * 1000)}"  # ms: a re-investigation never reuses a name
    if not d.store.start_if_absent(sys_id, inc.number, name):
        return response(200, {"status": "duplicate"})
    try:
        ex = d.sfn.start_execution(stateMachineArn=d.state_machine_arn, name=name,
                                   input=json.dumps({"incident_sys_id": sys_id, "execution_name": name}))
    except Exception:
        d.store.delete(sys_id)  # let the next event retry instead of orphaning the incident
        raise
    d.store.update(sys_id, execution_arn=ex["executionArn"])
    d.snow.assign(sys_id, d.settings.agent_user, None)
    d.snow.add_work_note(sys_id, note)
    return response(202, {"status": "started", "execution": name})


def _reinvestigate(d, inc, sys_id: str, st, requested_by) -> dict:
    """TechOPS 'Re-investigate' button: a fresh read-only investigation of an incident the agent is not
    working on (never seen, handed over, resolved, or stepped back from)."""
    if not isinstance(requested_by, str) or not _is_human_techops(d, requested_by):
        return response(403, {"error": "only a TechOPS engineer can request a re-investigation"})
    if inc.category != d.settings.trigger_category:
        return response(400, {"error": f"category must be {d.settings.trigger_category}"})
    if st is not None and st.status not in TERMINAL and not st.yielded:
        return response(409, {"error": f"the agent is still working on this incident ({st.status}); decide any "
                                       "pending fix, or assign the ticket to yourself, then try again"})
    if st is not None:
        d.store.delete(sys_id)  # the previous run is over; its notes and transcript stay as the audit trail
    who = d.snow.user_name(requested_by)
    return _start(d, inc, sys_id, f"[CloudOps Agent] Re-investigation requested by {who}. Started a new "
                                  "read-only investigation; findings will be posted here.")


def handler(event, context):
    d = deps()
    body = verified_body(event, d.hmac_secret)
    if body is None:
        return response(401, {"error": "invalid signature"})
    kind, sys_id = body.get("event"), body.get("sys_id")
    if kind not in EVENTS or not isinstance(sys_id, str) or not sys_id:
        return response(400, {"error": "expected {event, sys_id}"})

    inc = d.snow.get_incident(sys_id)  # never trust payload content beyond the id
    st = d.store.get(sys_id)

    if kind == "incident.reinvestigate":
        return _reinvestigate(d, inc, sys_id, st, body.get("requested_by"))

    if st is None:
        if kind == "caller.replied" or inc.category != d.settings.trigger_category or inc.assigned_to:
            return response(200, {"status": "ignored"})
        return _start(d, inc, sys_id, "[CloudOps Agent] Picked up this incident and started investigating "
                                      "(read-only). Findings will be posted here.")

    if st.status in TERMINAL or st.yielded:
        return response(200, {"status": "ignored"})
    if _is_human_techops(d, inc.assigned_to):
        _yield(d, sys_id, st)
        return response(200, {"status": "yielded"})
    if kind == "caller.replied" and st.wait_kind == "clarification":
        w = d.store.take_wait(sys_id, "clarification")
        if w:
            reply = d.snow.latest_comment(sys_id) or ""
            d.sfn.send_task_success(taskToken=w.task_token, output=json.dumps({"caller_reply": reply}))
            return response(200, {"status": "resumed"})
    return response(200, {"status": "no-op"})
