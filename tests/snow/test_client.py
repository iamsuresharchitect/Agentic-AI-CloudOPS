import json

import httpx
import pytest

from cloudops.snow.client import ServiceNowClient

URL = "https://dev0.service-now.com"


class FakeSnow:
    def __init__(self):
        self.calls, self.tokens, self.expire_next = [], 0, False

    def handler(self, req: httpx.Request):
        self.calls.append(req)
        if req.url.path == "/oauth_token.do":
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"tok{self.tokens}", "expires_in": 1800})
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(401, json={"error": "expired"})
        p = req.url.path
        if p == "/api/now/table/incident/abc" and req.method == "GET":
            return httpx.Response(200, json={"result": {
                "sys_id": "abc", "number": "INC0010001", "short_description": "billing down",
                "description": "502s", "u_application": "billing", "u_environment": "Build",
                "caller_id": {"value": "u1"}, "assigned_to": "", "assignment_group": {"value": "g1"},
                "category": "Infrastructure"}})
        if p.startswith("/api/now/table/incident/") and req.method == "PATCH":
            return httpx.Response(200, json={"result": {"sys_id": "abc"}})
        if p == "/api/now/table/u_cloudops_proposed_fix" and req.method == "POST":
            return httpx.Response(201, json={"result": {"sys_id": "pf1"}})
        if p == "/api/now/table/sys_user_grmember":
            ok = "user=member" in str(req.url.params.get("sysparm_query"))
            return httpx.Response(200, json={"result": [{"sys_id": "m"}] if ok else []})
        if p == "/api/now/table/sys_journal_field":
            return httpx.Response(200, json={"result": [{"value": "It's the billing app in Build"}]})
        return httpx.Response(404, json={"error": p})


@pytest.fixture
def snow():
    fake = FakeSnow()
    client = ServiceNowClient(URL, "cid", "secret", http=httpx.Client(transport=httpx.MockTransport(fake.handler)))
    return client, fake


def test_get_incident_maps_custom_fields(snow):
    c, _ = snow
    inc = c.get_incident("abc")
    assert inc.application == "billing" and inc.environment.value == "Build"
    assert inc.caller_sys_id == "u1" and inc.assignment_group == "g1" and inc.assigned_to is None


def test_unknown_environment_value_becomes_none(snow, monkeypatch):
    c, fake = snow
    orig = fake.handler

    def h(req):
        r = orig(req)
        if req.url.path == "/api/now/table/incident/abc" and req.method == "GET":
            body = r.json(); body["result"]["u_environment"] = "Staging"
            return httpx.Response(200, json=body)
        return r
    c._http = httpx.Client(transport=httpx.MockTransport(h))
    assert c.get_incident("abc").environment is None


def test_token_refreshed_once_on_401(snow):
    c, fake = snow
    c.get_incident("abc")
    fake.expire_next = True
    c.add_work_note("abc", "hello")
    assert fake.tokens == 2
    assert fake.calls[-1].headers["Authorization"] == "Bearer tok2"


def test_work_note_and_comment_fields(snow):
    c, fake = snow
    c.add_work_note("abc", "note")
    c.add_comment("abc", "question?")
    bodies = [json.loads(r.content) for r in fake.calls if r.method == "PATCH"]
    assert bodies == [{"work_notes": "note"}, {"comments": "question?"}]


def test_resolve_sets_state_and_close_code(snow):
    c, fake = snow
    c.resolve("abc", "fixed")
    body = json.loads(fake.calls[-1].content)
    assert body == {"state": "6", "close_code": "Solution provided", "close_notes": "fixed"}


def test_assign_uses_display_values(snow):
    c, fake = snow
    c.assign("abc", None, "TechOPS Server Engineer Team")
    req = fake.calls[-1]
    assert req.url.params["sysparm_input_display_value"] == "true"
    assert json.loads(req.content) == {"assigned_to": "", "assignment_group": "TechOPS Server Engineer Team"}


def test_create_proposed_fix_returns_sys_id(snow):
    c, fake = snow
    sid = c.create_proposed_fix("abc", "p1", '[{"action_id": "ec2.start"}]', "h" * 64, "low", "impact", "rollback")
    assert sid == "pf1"
    body = json.loads(fake.calls[-1].content)
    assert body["u_incident"] == "abc" and body["u_status"] == "pending" and body["u_action_hash"] == "h" * 64


def test_is_member(snow):
    c, _ = snow
    assert c.is_member("member", "TechOPS Server Engineer Team") is True
    assert c.is_member("stranger", "TechOPS Server Engineer Team") is False


def test_latest_caller_comment(snow):
    c, _ = snow
    assert c.latest_comment("abc") == "It's the billing app in Build"


def test_http_error_raises(snow):
    c, _ = snow
    with pytest.raises(httpx.HTTPStatusError):
        c.get_incident("missing")


def test_resolve_uses_given_resolution_code(snow):
    c, fake = snow
    c.resolve("abc", "fixed", close_code="Solution provided")
    assert json.loads(fake.calls[-1].content)["close_code"] == "Solution provided"
