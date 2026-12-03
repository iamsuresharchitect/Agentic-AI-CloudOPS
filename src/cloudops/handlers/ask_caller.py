"""Step (waitForTaskToken): ask the caller one question and wait for the reply."""
from __future__ import annotations

from cloudops.handlers.common import deps, ensure_not_yielded


def handler(event, context):
    d = deps()
    sys_id = event["incident_sys_id"]
    st = ensure_not_yielded(d, sys_id)
    question = (st.last_result or {}).get("question") or "Please tell us which application and environment is affected."
    d.store.set_wait(sys_id, "clarification", event["task_token"])
    d.store.update(sys_id, questions=st.questions + 1)
    d.snow.add_comment(sys_id, f"[CloudOps Agent] To continue the investigation we need one detail: {question}")
    return {"status": "waiting"}
