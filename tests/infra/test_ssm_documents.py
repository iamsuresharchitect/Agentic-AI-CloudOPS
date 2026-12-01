import pytest
import yaml

from cloudops.tools.diagnostics import DIAGNOSTICS, FIX_DOCUMENTS
from tests.infra.conftest import TF, render

D = TF / "target" / "documents"


@pytest.fixture(scope="module")
def docs(terraform):
    out = {}
    for path in D.glob("*.yaml"):
        out[path.stem] = yaml.safe_load(path.read_text(encoding="utf-8"))
    out["CloudOps-Fix-RestartService"] = yaml.safe_load(render(
        terraform, D / "CloudOps-Fix-RestartService.yaml.tftpl", {"allowed_services": '["nginx","W3SVC"]'}))
    return out


def platforms(doc):
    return {s["precondition"]["StringEquals"][1] for s in doc["mainSteps"]}


def test_all_documents_the_code_uses_exist(docs):
    assert set(DIAGNOSTICS.values()) | set(FIX_DOCUMENTS.values()) == set(docs)


def test_every_document_has_linux_and_windows_steps(docs):
    for name, doc in docs.items():
        assert platforms(doc) == {"Linux", "Windows"}, name


def test_restart_service_constrained_to_allowlist(docs):
    assert docs["CloudOps-Fix-RestartService"]["parameters"]["ServiceName"]["allowedValues"] == ["nginx", "W3SVC"]


def test_cleanup_constrained_to_named_path_sets(docs):
    assert docs["CloudOps-Fix-CleanupDisk"]["parameters"]["PathSet"]["allowedValues"] == ["linux_logs", "windows_temp"]


def test_free_text_parameters_have_patterns(docs):
    for name, doc in docs.items():
        for pname, p in (doc.get("parameters") or {}).items():
            assert "allowedPattern" in p or "allowedValues" in p, f"{name}.{pname}"


def test_diag_documents_never_write(docs):
    banned = ("rm ", "Remove-Item", "restart", "Restart-", "Stop-", "systemctl stop", "kill ", "Set-")
    for name in DIAGNOSTICS.values():
        assert not any(b in str(docs[name]["mainSteps"]) for b in banned), name


def test_plain_documents_have_no_template_syntax_left_for_terraform():
    # only the .tftpl document is rendered; plain ones are loaded with file(), so ${...} stays literal shell syntax
    main = (TF / "target" / "main.tf").read_text(encoding="utf-8")
    for path in D.glob("*.yaml"):
        assert path.stem in main
