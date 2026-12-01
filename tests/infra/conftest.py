import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TF = ROOT / "terraform"


def terraform_bin() -> str | None:
    found = shutil.which("terraform")
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "terraform.exe"
    return str(winget) if winget.exists() else None


@pytest.fixture(scope="session")
def terraform():
    tf = terraform_bin()
    if not tf:
        pytest.skip("terraform not installed")
    return tf


def render(terraform: str, template: Path, variables: dict) -> str:
    """Render a Terraform template exactly as `templatefile` would, via `terraform console`."""
    expr = f'templatefile("{template.as_posix()}", jsondecode({json.dumps(json.dumps(variables))}))'
    out = subprocess.run([terraform, "console"], input=expr, capture_output=True, text=True, cwd=ROOT / "tests",
                         check=True).stdout.strip()
    # console prints strings in heredoc form (<<EOT ... EOT) or as a quoted string
    if out.startswith("<<EOT"):
        return out.split("\n", 1)[1].rsplit("\nEOT", 1)[0]
    return json.loads(out)


@pytest.fixture(scope="session")
def render_json(terraform):
    def _render(template: Path, variables: dict):
        return json.loads(render(terraform, template, variables))
    return _render
