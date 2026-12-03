"""Step: approval timed out; expire the proposal before re-investigating."""
from __future__ import annotations

from cloudops.handlers.common import deps


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = d.store.get(sys_id)
    d.store.take_wait(sys_id, "approval")
    if st and st.proposal_sys_id:
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "expired")
    d.snow.add_work_note(sys_id, "[CloudOps Agent] The proposed fix was not approved in time and has expired. "
                                 "Re-checking the current state before proposing again.")
    return {**event, "status": "expired"}
