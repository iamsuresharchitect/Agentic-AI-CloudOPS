from pathlib import Path

SN = Path(__file__).resolve().parents[2] / "servicenow"


def test_reinvestigate_button_is_techops_only_and_posts_signed_event():
    ui = (SN / "ui_action" / "reinvestigate.js").read_text(encoding="utf-8")
    assert "Action name: cloudops_reinvestigate" in ui and "isTechOps()" in ui
    assert "!new CloudOpsAgentApi().hasPendingFix(current.getUniqueValue())" in ui
    assert "new CloudOpsAgentApi().reinvestigate(current);" in ui
    api = (SN / "script_include" / "CloudOpsAgentApi.js").read_text(encoding="utf-8")
    body = api.split("reinvestigate: function", 1)[1].split("type: 'CloudOpsAgentApi'", 1)[0]
    assert "if (!this.isTechOps())" in body and "postSync(gs.getProperty('x_cloudops.intake_url')" in body
    assert "event: 'incident.reinvestigate'" in body and "requested_by: gs.getUserID()" in body


def test_business_rule_never_sends_reinvestigate_by_itself():
    br = (SN / "business_rule" / "cloudops_incident_outbound.js").read_text(encoding="utf-8")
    assert "reinvestigate" not in br
