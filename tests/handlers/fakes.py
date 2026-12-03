"""In-memory ServiceNow and Step Functions used by handler and e2e tests."""
from __future__ import annotations

import itertools

from cloudops.models import Environment, Incident


class FakeSnowClient:
    def __init__(self):
        self.incidents: dict[str, Incident] = {}
        self.notes: list[str] = []
        self.comments: list[str] = []
        self.proposals: list[dict] = []
        self.members: dict[str, set[str]] = {}
        self.users: dict[str, str] = {"agent-sys": "cloudops.agent"}
        self.replies: dict[str, str] = {}
        self.resolved: list[tuple[str, str]] = []
        self.assignments: list[tuple[str, str | None, str | None]] = []
        self._ids = itertools.count(1)

    def get_incident(self, sys_id):
        return self.incidents[sys_id].model_copy()

    def add_work_note(self, sys_id, text):
        self.notes.append(text)

    def add_comment(self, sys_id, text):
        self.comments.append(text)

    def assign(self, sys_id, user_name, group_name):
        self.assignments.append((sys_id, user_name, group_name))
        inc = self.incidents[sys_id]
        inc.assigned_to = {v: k for k, v in self.users.items()}.get(user_name) if user_name else None

    def resolve(self, sys_id, close_notes, close_code=None):
        self.resolved.append((sys_id, close_notes))

    def latest_comment(self, sys_id):
        return self.replies.get(sys_id)

    def create_proposed_fix(self, incident_sys_id, proposal_id, actions_json, action_hash, risk, impact, rollback):
        sid = f"pf{next(self._ids)}"
        self.proposals.append({"sys_id": sid, "proposal_id": proposal_id, "actions": actions_json,
                               "action_hash": action_hash, "status": "pending", "risk": risk})
        return sid

    def set_proposed_fix_status(self, sys_id, status):
        for p in self.proposals:
            if p["sys_id"] == sys_id:
                p["status"] = status

    def is_member(self, user_sys_id, group_name):
        return user_sys_id in self.members.get(group_name, set())

    def user_name(self, user_sys_id):
        return self.users.get(user_sys_id, user_sys_id)


class FakeSfn:
    def __init__(self):
        self.started: list[dict] = []
        self.successes: list[dict] = []
        self.failures: list[dict] = []

    def start_execution(self, stateMachineArn, name, input):
        self.started.append({"name": name, "input": input})
        return {"executionArn": f"{stateMachineArn}:{name}"}

    def send_task_success(self, taskToken, output):
        self.successes.append({"token": taskToken, "output": output})

    def send_task_failure(self, taskToken, error, cause=""):
        self.failures.append({"token": taskToken, "error": error, "cause": cause})


def incident(sys_id="abc", number="INC0010001", env: str | None = "Build", app: str | None = "billing", **kw):
    return Incident(sys_id=sys_id, number=number, short_description=kw.pop("short", "billing site down"),
                    description=kw.pop("desc", ""), application=app,
                    environment=Environment(env) if env else None, category=kw.pop("category", "Infrastructure"), **kw)
