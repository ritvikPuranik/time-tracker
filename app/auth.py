from __future__ import annotations

import hashlib
import hmac
import time

COOKIE_NAME = "tt_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days


def _signing_key(password: str) -> bytes:
    return hashlib.sha256(f"time-tracker-session:{password}".encode("utf-8")).digest()


def verify_password(candidate: str, expected: str) -> bool:
    if not expected:
        return True
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def create_session_token(password: str, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    exp = int(time.time()) + ttl_seconds
    payload = str(exp)
    sig = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: str | None, password: str) -> bool:
    if not password:
        return True
    if not token or "." not in token:
        return False
    payload, sig = token.split(".", 1)
    try:
        exp = int(payload)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected_sig = hmac.new(_signing_key(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected_sig)
