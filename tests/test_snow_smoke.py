import httpx

from scripts.snow_smoke import CHECKS, run_checks

PRESENT = {
    "sys_db_object": [{"name": "u_cloudops_proposed_fix"}],
    "sys_dictionary": [{"element": "u_application"}, {"element": "u_environment"}],
    "sys_properties": [{"name": n} for n in ("x_cloudops.intake_url", "x_cloudops.approval_url",
                                             "x_cloudops.hmac_secret", "x_cloudops.techops_group",
                                             "x_cloudops.trigger_category")],
    "sys_script_include": [{"name": "CloudOpsAgentApi"}],
    "sys_script": [{"name": "CloudOps incident outbound"}],
    "sys_ui_action": [{"name": "Approve fix"}, {"name": "Reject fix"}],
    "sys_user": [{"user_name": "cloudops.agent"}],
    "sys_user_group": [{"name": "TechOPS Server Engineer Team"}],
}


def client(missing=()):
    def handler(req):
        table = req.url.path.rsplit("/", 1)[-1]
        rows = PRESENT.get(table, [])
        q = str(req.url.params.get("sysparm_query", ""))
        rows = [r for r in rows if any(f"{k}={v}" in q for k, v in r.items()) and table + ":" + str(r) not in missing
                and not any(m in q for m in missing)]
        return httpx.Response(200, json={"result": rows})
    return httpx.Client(base_url="https://dev0.service-now.com", transport=httpx.MockTransport(handler))


def test_all_checks_pass_on_complete_instance():
    results = run_checks(client())
    assert len(results) == len(CHECKS) and all(ok for _, ok in results)


def test_missing_ui_action_is_reported():
    results = dict(run_checks(client(missing=("name=Reject fix",))))
    assert results["UI action: Reject fix"] is False
    assert results["UI action: Approve fix"] is True
