"""Minimal ServiceNow Table API client (OAuth client credentials)."""
from __future__ import annotations

import httpx

from cloudops.models import Environment, Incident

PROPOSED_FIX_TABLE = "u_cloudops_proposed_fix"
_INCIDENT_FIELDS = ("sys_id,number,short_description,description,u_application,u_environment,caller_id,"
                    "assigned_to,assignment_group,category")


def _ref(v) -> str | None:
    if isinstance(v, dict):
        v = v.get("value")
    return v or None


class ServiceNowClient:
    def __init__(self, instance_url: str, client_id: str, client_secret: str, http: httpx.Client | None = None):
        self.url = instance_url.rstrip("/")
        self._cid, self._secret = client_id, client_secret
        self._http = http or httpx.Client(timeout=30)
        self._token: str | None = None

    # ---- transport ----
    def _fetch_token(self) -> str:
        r = self._http.post(f"{self.url}/oauth_token.do", data={
            "grant_type": "client_credentials", "client_id": self._cid, "client_secret": self._secret})
        r.raise_for_status()
        self._token = r.json()["access_token"]
        return self._token

    def _req(self, method: str, path: str, **kw) -> dict:
        for attempt in (1, 2):
            token = self._token or self._fetch_token()
            r = self._http.request(method, f"{self.url}{path}", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/json"}, **kw)
            if r.status_code == 401 and attempt == 1:
                self._token = None
                continue
            r.raise_for_status()
            return r.json() if r.content else {}
        raise RuntimeError("unreachable")

    def _patch_incident(self, sys_id: str, body: dict, display: bool = False) -> None:
        params = {"sysparm_input_display_value": "true"} if display else None
        self._req("PATCH", f"/api/now/table/incident/{sys_id}", json=body, params=params)

    # ---- incidents ----
    def get_incident(self, sys_id: str) -> Incident:
        r = self._req("GET", f"/api/now/table/incident/{sys_id}",
                      params={"sysparm_fields": _INCIDENT_FIELDS, "sysparm_exclude_reference_link": "true"})["result"]
        env_raw = _ref(r.get("u_environment"))
        env = env_raw if env_raw in {e.value for e in Environment} else None
        return Incident(sys_id=r["sys_id"], number=r["number"], short_description=r.get("short_description") or "",
                        description=r.get("description") or "", application=_ref(r.get("u_application")),
                        environment=env, caller_sys_id=_ref(r.get("caller_id")),
                        assigned_to=_ref(r.get("assigned_to")), assignment_group=_ref(r.get("assignment_group")),
                        category=_ref(r.get("category")))

    def add_work_note(self, sys_id: str, text: str) -> None:
        self._patch_incident(sys_id, {"work_notes": text})

    def add_comment(self, sys_id: str, text: str) -> None:
        self._patch_incident(sys_id, {"comments": text})

    def assign(self, sys_id: str, user_name: str | None, group_name: str | None) -> None:
        body = {"assigned_to": user_name or ""}
        if group_name is not None:
            body["assignment_group"] = group_name
        self._patch_incident(sys_id, body, display=True)

    def resolve(self, sys_id: str, close_notes: str, close_code: str = "Solution provided") -> None:
        self._patch_incident(sys_id, {"state": "6", "close_code": close_code, "close_notes": close_notes})

    def latest_comment(self, sys_id: str) -> str | None:
        rows = self._req("GET", "/api/now/table/sys_journal_field", params={
            "sysparm_query": f"element_id={sys_id}^element=comments^ORDERBYDESCsys_created_on",
            "sysparm_fields": "value", "sysparm_limit": "1"})["result"]
        return rows[0]["value"] if rows else None

    # ---- proposed fixes ----
    def create_proposed_fix(self, incident_sys_id: str, proposal_id: str, actions_json: str, action_hash: str,
                            risk: str, impact: str, rollback: str) -> str:
        return self._req("POST", f"/api/now/table/{PROPOSED_FIX_TABLE}", json={
            "u_incident": incident_sys_id, "u_proposal_id": proposal_id, "u_actions": actions_json,
            "u_action_hash": action_hash, "u_risk": risk, "u_impact": impact[:4000], "u_rollback": rollback[:4000],
            "u_status": "pending"})["result"]["sys_id"]

    def set_proposed_fix_status(self, sys_id: str, status: str) -> None:
        self._req("PATCH", f"/api/now/table/{PROPOSED_FIX_TABLE}/{sys_id}", json={"u_status": status})

    # ---- users ----
    def is_member(self, user_sys_id: str, group_name: str) -> bool:
        rows = self._req("GET", "/api/now/table/sys_user_grmember", params={
            "sysparm_query": f"user={user_sys_id}^group.name={group_name}", "sysparm_limit": "1",
            "sysparm_fields": "sys_id"})["result"]
        return bool(rows)

    def user_name(self, user_sys_id: str) -> str:
        return self._req("GET", f"/api/now/table/sys_user/{user_sys_id}",
                         params={"sysparm_fields": "user_name"})["result"]["user_name"]
