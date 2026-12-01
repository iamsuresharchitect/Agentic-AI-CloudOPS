import pytest

from cloudops.tools.diagnostics import DIAGNOSTICS, FIX_DOCUMENTS
from tests.cfn import load


@pytest.fixture(scope="module")
def ssm_template():
    t = load("infra/target/ssm-documents.yaml")
    return {r["Properties"]["Name"]: r["Properties"]["Content"]
            for r in t["Resources"].values() if r["Type"] == "AWS::SSM::Document"}


def platforms(doc):
    return {s["precondition"]["StringEquals"][1] for s in doc["mainSteps"]}


def test_every_diag_document_has_linux_and_windows_steps(ssm_template):
    for name in DIAGNOSTICS.values():
        assert platforms(ssm_template[name]) == {"Linux", "Windows"}, name


def test_every_fix_document_has_linux_and_windows_steps(ssm_template):
    for name in FIX_DOCUMENTS.values():
        assert platforms(ssm_template[name]) == {"Linux", "Windows"}, name


def test_restart_service_constrained_to_allowlist_parameter(ssm_template):
    p = ssm_template["CloudOps-Fix-RestartService"]["parameters"]["ServiceName"]
    assert p["allowedValues"] == {"Ref": "AllowedServices"}


def test_cleanup_constrained_to_named_path_sets(ssm_template):
    assert ssm_template["CloudOps-Fix-CleanupDisk"]["parameters"]["PathSet"]["allowedValues"] == ["linux_logs", "windows_temp"]


def test_free_text_parameters_have_patterns(ssm_template):
    for name, doc in ssm_template.items():
        for pname, p in (doc.get("parameters") or {}).items():
            assert "allowedPattern" in p or "allowedValues" in p, f"{name}.{pname}"


def test_diag_documents_never_write(ssm_template):
    banned = ("rm ", "Remove-Item", "restart", "Restart-", "Stop-", "systemctl stop", "kill ", "Set-")
    for name in DIAGNOSTICS.values():
        text = str(ssm_template[name]["mainSteps"])
        assert not any(b in text for b in banned), name
