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
