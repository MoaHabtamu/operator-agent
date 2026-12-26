"""Standard Webhooks verification of calls from Sim Hours. Adapted from my Week 2 harness (`security.py`)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import time
from collections.abc import Mapping


def _decode(value: str) -> bytes | None:
    plain = value.strip().replace("-", "+").replace("_", "/").rstrip("=")
    try:
        return base64.b64decode(plain + "=" * (-len(plain) % 4), validate=True) or None
    except (binascii.Error, ValueError):
        return None


def _keys(secret: str) -> list[bytes]:
    """The specification's key (base64 after `whsec_`), and the literal secret, which the contract's wording also allows."""
    decoded = _decode(secret.removeprefix("whsec_")) if secret.startswith("whsec_") else None
    return [k for k in (decoded, secret.encode()) if k]


def sign(secret: str, message_id: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(_keys(secret)[0], f"{message_id}.{timestamp}.".encode() + body, hashlib.sha256)
    return "v1," + base64.b64encode(mac.digest()).decode()


def verify(secret: str, headers: Mapping[str, str], body: bytes, tolerance_s: int = 300) -> str:
    """The webhook-id of a genuine, fresh message. Raises PermissionError otherwise."""
    message_id, stamp = headers.get("webhook-id", "").strip(), headers.get("webhook-timestamp", "").strip()
    given = [d for v, _, sig in (p.partition(",") for p in headers.get("webhook-signature", "").split()) if v == "v1" and (d := _decode(sig))]
    if not secret or not message_id or len(message_id) > 256 or not given or not (stamp.isascii() and stamp.isdigit()):
        raise PermissionError("missing or malformed signature headers")
    if abs(time.time() - int(stamp)) > tolerance_s:
        raise PermissionError("the timestamp is too old or too new")
    signed = f"{message_id}.{stamp}.".encode() + body
    if not any(hmac.compare_digest(g, hmac.new(k, signed, hashlib.sha256).digest()) for g in given for k in _keys(secret)):
        raise PermissionError("the signature does not match")
    return message_id
