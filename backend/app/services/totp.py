"""RFC 6238 TOTP (SHA-1, 6 digits, 30 s) with the standard library, plus recovery codes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
import urllib.parse

STEP = 30
DIGITS = 6


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack("!Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack("!I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** DIGITS).zfill(DIGITS)


def verify(secret: str, code: str, now: float | None = None, window: int = 1) -> bool:
    """Accepts the current step and ±window steps (clock drift)."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return False
    counter = int((now if now is not None else time.time()) // STEP)
    return any(hmac.compare_digest(code_at(secret, counter + d), code) for d in range(-window, window + 1))


def provisioning_uri(secret: str, account: str, issuer: str = "NetLoom") -> str:
    label = urllib.parse.quote(f"{issuer}:{account}")
    query = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/{label}?{query}"


def _hash(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").lower().encode()).hexdigest()


def new_recovery_codes(n: int = 8) -> tuple[list[str], str]:
    """(codes to show once, JSON of their hashes to store)."""
    codes = [f"{secrets.token_hex(3)}-{secrets.token_hex(3)}" for _ in range(n)]
    return codes, json.dumps([_hash(c) for c in codes])


def use_recovery_code(stored: str | None, code: str) -> str | None:
    """Remaining hashes as JSON when the code matches (single use); None otherwise."""
    hashes = json.loads(stored) if stored else []
    h = _hash(code.strip())
    if h not in hashes:
        return None
    hashes.remove(h)
    return json.dumps(hashes)
