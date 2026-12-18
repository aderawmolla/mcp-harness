"""Standard Webhooks signatures. Constant-time compare, 5 minute skew."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Mapping


class SignatureError(Exception):
    pass


def secret_bytes(secret: str) -> bytes:
    if not secret:
        raise SignatureError("signing secret is empty")
    raw = secret[6:] if secret.startswith("whsec_") else secret
    pad = "=" * (-len(raw) % 4)
    try:
        return base64.b64decode(raw + pad, validate=True)
    except Exception as exc:
        raise SignatureError("signing secret is not valid base64") from exc


def sign(webhook_id: str, timestamp: str, body: bytes, secret: str) -> str:
    key = secret_bytes(secret)
    signed = f"{webhook_id}.{timestamp}.".encode() + body
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


def _header(headers: Mapping[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return ""


def verify(
    headers: Mapping[str, str],
    body: bytes,
    secret: str,
    *,
    now: float | None = None,
    skew_seconds: int = 300,
) -> None:
    """Reject missing, skewed, or mismatched signatures. Does not mutate state."""
    webhook_id = _header(headers, "webhook-id")
    timestamp = _header(headers, "webhook-timestamp")
    presented = _header(headers, "webhook-signature")
    if not webhook_id or not timestamp or not presented:
        raise SignatureError("missing signature headers")
    try:
        stamp = int(timestamp)
    except ValueError as exc:
        raise SignatureError("timestamp is not an integer") from exc
    current = time.time() if now is None else now
    if abs(current - stamp) > skew_seconds:
        raise SignatureError("timestamp skew exceeds 5 minutes")
    expected = sign(webhook_id, timestamp, body, secret)
    # Header may carry several space-separated v1 signatures.
    candidates = [part.strip() for part in presented.split(" ") if part.strip()]
    if not any(hmac.compare_digest(part, expected) for part in candidates):
        raise SignatureError("signature mismatch")
