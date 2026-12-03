"""POST /approval — TechOPS clicked Approve fix / Reject fix."""
from __future__ import annotations

import json

from cloudops.handlers.common import deps, response, verified_body
from cloudops.store import TERMINAL

FIELDS = ("incident_sys_id", "proposal_sys_id", "proposal_id", "decision", "action_hash", "approver_sys_id")


def handler(event, context):
    d = deps()
    body = verified_body(event, d.hmac_secret)
    if body is None:
        return response(401, {"error": "invalid signature"})
    if any(not isinstance(body.get(f), str) or not body.get(f) for f in FIELDS) or \
            body["decision"] not in ("approved", "rejected"):
        return response(400, {"error": f"expected {', '.join(FIELDS)}"})
    sys_id = body["incident_sys_id"]
    st = d.store.get(sys_id)
    if (st is None or st.yielded or st.status in TERMINAL or st.wait_kind != "approval" or st.proposal_id != body["proposal_id"]
            or st.action_hash != body["action_hash"]):
        return response(409, {"error": "no pending approval matches this proposal"})
    if not d.snow.is_member(body["approver_sys_id"], d.settings.techops_group):
        return response(403, {"error": "approver is not in the TechOPS group"})
    w = d.store.take_wait(sys_id, "approval", proposal_id=body["proposal_id"], action_hash=body["action_hash"])
    if w is None:
        return response(409, {"error": "approval already decided"})
    d.store.update(sys_id, approver=body["approver_sys_id"])
    if body["decision"] == "rejected" and st.proposal_sys_id:
        d.snow.set_proposed_fix_status(st.proposal_sys_id, "rejected")
    d.sfn.send_task_success(taskToken=w.task_token, output=json.dumps({
        "decision": body["decision"], "approver": body["approver_sys_id"], "action_hash": body["action_hash"]}))
    return response(200, {"status": body["decision"]})
