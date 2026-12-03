"""Step (waitForTaskToken): record a proposed fix and ask TechOPS to approve it."""
from __future__ import annotations

import json
import uuid

from cloudops.actions.catalogue import action_hash, get_action
from cloudops.handlers.common import deps, ensure_not_yielded
from cloudops.models import AgentResult
from cloudops.snow import render

_RISK = {"low": 0, "medium": 1, "high": 2}


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = ensure_not_yielded(d, sys_id)
    result = AgentResult.model_validate(st.last_result)
    proposal_id = uuid.uuid4().hex
    h = action_hash(sys_id, proposal_id, result.proposed_actions)
    actions = [a.model_dump(mode="json") for a in result.proposed_actions]
    specs = [get_action(a.action_id) for a in result.proposed_actions]
    risk = max((s.risk for s in specs), key=_RISK.__getitem__)
    pf = d.snow.create_proposed_fix(sys_id, proposal_id, json.dumps(actions), h, risk,
                                    " | ".join(s.impact for s in specs), " | ".join(s.rollback for s in specs))
    d.store.set_wait(sys_id, "approval", event["task_token"], proposal_id=proposal_id, action_hash=h,
                     proposal=actions, proposal_sys_id=pf)
    d.snow.add_work_note(sys_id, render.proposal(result, proposal_id))
    return {"status": "waiting", "proposal_id": proposal_id}
