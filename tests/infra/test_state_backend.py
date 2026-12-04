import re

from tests.infra.conftest import TF


def test_every_stack_uses_the_s3_backend():
    for stack in ("agent", "target", "drill"):
        text = (TF / stack / ("main.tf" if stack == "drill" else "versions.tf")).read_text(encoding="utf-8")
        assert re.search(r'backend "s3" \{\s*\}', text), stack
        example = (TF / stack / "backend.hcl.example").read_text(encoding="utf-8")
        assert f'key          = "cloudops/{stack}.tfstate"' in example
        assert "use_lockfile = true" in example and "encrypt      = true" in example


def test_bootstrap_bucket_is_versioned_encrypted_private_and_tls_only():
    text = (TF / "bootstrap" / "main.tf").read_text(encoding="utf-8")
    assert 'resource "aws_s3_bucket_versioning" "state"' in text and 'status = "Enabled"' in text
    assert "aws_s3_bucket_server_side_encryption_configuration" in text
    assert "block_public_acls       = true" in text
    assert '"aws:SecureTransport" = "false"' in text
    assert "prevent_destroy = true" in text
