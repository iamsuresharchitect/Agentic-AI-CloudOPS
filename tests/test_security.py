from cloudops.security import sign, verify_signature

SECRET = b"s3cr3t"


def test_valid_signature_accepted():
    ts, sig = sign(b'{"a":1}', SECRET, now=1000)
    assert verify_signature(b'{"a":1}', ts, sig, SECRET, now=1010)


def test_tampered_body_rejected():
    ts, sig = sign(b'{"a":1}', SECRET, now=1000)
    assert not verify_signature(b'{"a":2}', ts, sig, SECRET, now=1000)


def test_skew_over_300s_rejected():
    ts, sig = sign(b"x", SECRET, now=1000)
    assert not verify_signature(b"x", ts, sig, SECRET, now=1301)
    assert not verify_signature(b"x", ts, sig, SECRET, now=699)


def test_wrong_secret_and_garbage_rejected():
    ts, sig = sign(b"x", SECRET, now=1000)
    assert not verify_signature(b"x", ts, sig, b"other", now=1000)
    assert not verify_signature(b"x", "not-a-number", sig, SECRET, now=1000)
    assert not verify_signature(b"x", ts, "md5=abc", SECRET, now=1000)


def test_signature_is_base64_hmac_like_servicenow_generatemac():
    import base64
    import hashlib
    import hmac
    ts, sig = sign(b'{"a":1}', SECRET, now=1000)
    expected = base64.b64encode(hmac.new(SECRET, b'1000.{"a":1}', hashlib.sha256).digest()).decode()
    assert sig == "sha256=" + expected


def test_signature_matches_node_crypto():
    import shutil
    import subprocess
    import pytest
    if not shutil.which("node"):
        pytest.skip("node not installed")
    js = ("const c=require('crypto');process.stdout.write("
          "c.createHmac('sha256','s3cr3t').update('1000.{\"a\":1}').digest('base64'))")
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert sign(b'{"a":1}', SECRET, now=1000)[1] == "sha256=" + out
