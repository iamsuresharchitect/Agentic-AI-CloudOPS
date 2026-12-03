"""Walks the same transitions as terraform/agent/state_machine.asl.json.tftpl, calling the handlers in-process."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from cloudops.agent.brain import Transcript
from cloudops.handlers import (approval_callback, ask_caller, closeout, execute, intake, investigate,
                               mark_expired, request_approval)
from cloudops.handlers.common import Yielded
from cloudops.models import AgentResult, Incident
from tests.handlers.conftest import signed


class SequenceBrain:
    """Returns the given results in order, one per investigation; records caller replies it was given."""

    def __init__(self, results: list[AgentResult]):
        self.results, self.replies = list(results), []

    def investigate(self, incident, resolved, ctx, prior=None, caller_reply=None):
        self.replies.append(caller_reply)
        return self.results.pop(0), Transcript(stop="sequence")


@dataclass
class RunRecord:
    final: str = ""
    executions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)


def run(env, inc: Incident, brain: SequenceBrain, decisions: list[str], caller_replies: list[str]) -> RunRecord:
    """decisions: 'approved' | 'rejected' | 'timeout' | 'takeover' (TechOPS assigns the ticket to themselves)."""
    env.snow.incidents[inc.sys_id] = inc
    env.deps.brain = lambda: brain
    decisions, replies = list(decisions), list(caller_replies)
    intake.handler(signed({"event": "incident.created", "sys_id": inc.sys_id}), None)
    state = json.loads(env.sfn.started[-1]["input"])
    rec = RunRecord()

    def close(mode: str, **extra) -> RunRecord:
        out = closeout.handler({**state, "mode": mode, **extra}, None)
        rec.final = {"resolved": "resolved", "yielded": "yielded"}.get(out["status"], "handed_over")
        rec.notes, rec.comments = list(env.snow.notes), list(env.snow.comments)
        return rec

    try:
        while True:
            out = investigate.handler(state, None)
            state = {k: out[k] for k in ("incident_sys_id", "execution_name", "attempts")}
            if out["outcome"] == "needs_info":
                ask_caller.handler({**state, "task_token": "tok-ask"}, None)
                if not replies:
                    return close("no_answer")
                env.snow.replies[inc.sys_id] = replies.pop(0)
                intake.handler(signed({"event": "caller.replied", "sys_id": inc.sys_id}), None)
                state["caller_reply"] = json.loads(env.sfn.successes[-1]["output"])["caller_reply"]
                continue
            if out["outcome"] != "fix_proposed":
                return close("handover")
            request_approval.handler({**state, "task_token": "tok-approval"}, None)
            decision = decisions.pop(0)
            if decision == "timeout":
                if state["attempts"] < 2:
                    mark_expired.handler(state, None)
                    continue
                return close("expired_final")
            if decision == "takeover":
                env.snow.incidents[inc.sys_id].assigned_to = "eng-1"
                intake.handler(signed({"event": "incident.updated", "sys_id": inc.sys_id}), None)
                assert env.sfn.failures[-1]["error"] == "Yielded"
                return close("yielded")
            st = env.store.get(inc.sys_id)
            approval_callback.handler(signed({
                "incident_sys_id": inc.sys_id, "proposal_sys_id": st.proposal_sys_id, "proposal_id": st.proposal_id,
                "decision": decision, "action_hash": st.action_hash, "approver_sys_id": "eng-1"}), None)
            approval = json.loads(env.sfn.successes[-1]["output"])
            if approval["decision"] != "approved":
                return close("rejected")
            ex = execute.handler({**state, "approval": approval}, None)
            rec.executions = [r["action_id"] for r in ex["results"] if r["ok"]]
            if ex["ok"]:
                return close("resolve")
            return close({"blocked": "blocked", "exec_failed": "exec_failed"}.get(ex["stage"], "verify_failed"))
    except Yielded:
        return close("yielded")
    except Exception as e:  # mirrors the States.ALL catch
        return close("error", error={"Error": type(e).__name__, "Cause": str(e)})
