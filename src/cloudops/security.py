"""HMAC request signing shared with ServiceNow (Script Include CloudOpsAgentApi)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

MAX_SKEW_SECONDS = 300


def _mac(body: bytes, timestamp: str, secret: bytes) -> str:
    """Base64 HMAC-SHA256 — the format GlideCertificateEncryption.generateMac returns in ServiceNow."""
    return base64.b64encode(hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).digest()).decode()


def sign(body: bytes, secret: bytes, now: float | None = None) -> tuple[str, str]:
    ts = str(int(now if now is not None else time.time()))
    return ts, "sha256=" + _mac(body, ts, secret)


def verify_signature(body: bytes, timestamp: str, signature: str, secret: bytes, now: float | None = None) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = now if now is not None else time.time()
    if abs(current - ts) > MAX_SKEW_SECONDS:
        return False
    if not signature or not signature.startswith("sha256="):
        return False
    return hmac.compare_digest(signature[7:], _mac(body, str(ts), secret))
