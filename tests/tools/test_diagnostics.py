import pytest

from cloudops.tools.diagnostics import run_diagnostic
from tests.conftest import BUILD_ACCT

R = "us-east-1"
IID = "i-0123456789abcdef0"


def test_unknown_diagnostic_refused(aws, fake_ssm):
    with pytest.raises(ValueError):
        run_diagnostic(aws, BUILD_ACCT, R, IID, "rm_rf", {})


def test_offline_instance_does_not_send_command(aws, fake_ssm):
    fake_ssm.ping[IID] = "ConnectionLost"
    assert run_diagnostic(aws, BUILD_ACCT, R, IID, "disk_usage", {})["status"] == "unavailable"
    assert fake_ssm.commands == []


def test_unmanaged_instance_unavailable(aws, fake_ssm):
    out = run_diagnostic(aws, BUILD_ACCT, R, IID, "disk_usage", {})
    assert out == {"status": "unavailable", "reason": "instance is not SSM-managed or SSM agent offline"}


def test_runs_mapped_document_and_bounds_output(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    fake_ssm.outputs = [{"Status": "Success", "StandardOutputContent": "x" * 20000, "StandardErrorContent": ""}]
    out = run_diagnostic(aws, BUILD_ACCT, R, IID, "disk_usage", {})
    assert fake_ssm.commands[0]["DocumentName"] == "CloudOps-Diag-DiskUsage"
    assert out["status"] == "Success" and len(out["stdout"]) == 8000


def test_service_status_passes_service_name(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    run_diagnostic(aws, BUILD_ACCT, R, IID, "service_status", {"ServiceName": "nginx"})
    assert fake_ssm.commands[0]["Parameters"] == {"ServiceName": ["nginx"]}


def test_unexpected_parameter_refused(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    with pytest.raises(ValueError):
        run_diagnostic(aws, BUILD_ACCT, R, IID, "disk_usage", {"commands": "rm -rf /"})


def test_missing_required_parameter_refused(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    with pytest.raises(ValueError):
        run_diagnostic(aws, BUILD_ACCT, R, IID, "connectivity_check", {"Host": "db.internal"})


def test_windows_output_comes_from_the_windows_step(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    fake_ssm.platform[IID] = "Windows"
    fake_ssm.outputs = [{"Status": "Success", "StandardOutputContent": "stopped", "StandardErrorContent": ""}]
    assert run_diagnostic(aws, BUILD_ACCT, R, IID, "service_status", {"ServiceName": "W3SVC"})["stdout"] == "stopped"


def test_linux_output_never_returns_the_skipped_step_text(aws, fake_ssm):
    fake_ssm.ping[IID] = "Online"
    fake_ssm.outputs = [{"Status": "Success", "StandardOutputContent": "running", "StandardErrorContent": ""}]
    out = run_diagnostic(aws, BUILD_ACCT, R, IID, "service_status", {"ServiceName": "nginx"})
    assert out["stdout"] == "running" and "skipped" not in out["stdout"]
