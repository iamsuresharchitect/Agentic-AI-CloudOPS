"""EventBridge target: a workflow ended FAILED / TIMED_OUT / ABORTED. Hand the ticket over so it is never orphaned."""
from __future__ import annotations

import json

from cloudops.handlers.common import deps
from cloudops.snow import render
from cloudops.store import TERMINAL


def handler(event, context):
    d = deps()
    detail = event.get("detail") or {}
    sys_id = json.loads(detail.get("input") or "{}").get("incident_sys_id")
    if not sys_id:
        return {"status": "ignored"}
    st = d.store.get(sys_id)
    if st is None or st.status in TERMINAL:
        return {"status": "ignored"}
    if st.proposal_sys_id and st.status == "awaiting_approval":
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "withdrawn")
    d.snow.add_work_note(sys_id, render.handover(None, f"The agent workflow ended unexpectedly "
                                                      f"({detail.get('status', 'unknown')}). Nothing further will run."))
    d.snow.assign(sys_id, None, d.settings.techops_group)
    d.store.finish(sys_id, "handed_over")
    return {"status": "handed_over"}
