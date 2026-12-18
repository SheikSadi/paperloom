"""HMAC-signed user assertion minted by the Next.js BFF.

The browser never sees this token. ``apps/web`` signs a short-lived JWT with
``INTERNAL_AUTH_SECRET`` and sends it as ``X-PaperLoom-User-Token``. The API
checks the signature, issuer, audience, and expiry before any Firestore read.
"""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from app.security.identity import UID_PATTERN

ISSUER = "paperloom-web"
API_AUDIENCE = "paperloom-api"
MAX_TTL_SECONDS = 10 * 60


class InternalAuthError(Exception):
    """The user assertion is missing, forged, or expired."""


@dataclass(frozen=True, slots=True)
class UserClaims:
    uid: str
    email: str
    issued_at: int
    expires_at: int


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _signing_input(payload: dict[str, object]) -> str:
    header = json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":"), sort_keys=True)
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return f"{_b64(header.encode())}.{_b64(body.encode())}"


def sign_user_token(
    secret: str,
    uid: str,
    email: str = "",
    *,
    ttl_seconds: int = 300,
    now: int | None = None,
) -> str:
    if not secret:
        raise InternalAuthError("INTERNAL_AUTH_SECRET is not configured.")
    if not UID_PATTERN.fullmatch(uid or ""):
        raise InternalAuthError("A user id is required.")
    issued = int(time.time() if now is None else now)
    payload = {
        "aud": API_AUDIENCE,
        "email": email,
        "exp": issued + ttl_seconds,
        "iat": issued,
        "iss": ISSUER,
        "sub": uid,
    }
    signing = _signing_input(payload)
    signature = hmac.new(secret.encode("utf-8"), signing.encode("ascii"), hashlib.sha256).digest()
    return f"{signing}.{_b64(signature)}"


def verify_user_token(secret: str, token: str, *, now: int | None = None) -> UserClaims:
    if not secret:
        raise InternalAuthError("INTERNAL_AUTH_SECRET is not configured.")
    parts = (token or "").split(".")
    if len(parts) != 3 or not all(parts):
        raise InternalAuthError("Authentication required.")
    signing = f"{parts[0]}.{parts[1]}"
    expected = hmac.new(secret.encode("utf-8"), signing.encode("ascii"), hashlib.sha256).digest()
    try:
        presented = _b64decode(parts[2])
    except Exception as exc:
        raise InternalAuthError("Authentication required.") from exc
    if not hmac.compare_digest(expected, presented):
        raise InternalAuthError("Authentication required.")
    try:
        header = json.loads(_b64decode(parts[0]))
        payload = json.loads(_b64decode(parts[1]))
    except Exception as exc:
        raise InternalAuthError("Authentication required.") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise InternalAuthError("Authentication required.")
    if not isinstance(payload, dict):
        raise InternalAuthError("Authentication required.")
    if payload.get("iss") != ISSUER or payload.get("aud") != API_AUDIENCE:
        raise InternalAuthError("Authentication required.")
    uid = payload.get("sub")
    if not isinstance(uid, str) or not UID_PATTERN.fullmatch(uid):
        raise InternalAuthError("Authentication required.")
    try:
        issued = int(payload["iat"])
        expires = int(payload["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InternalAuthError("Authentication required.") from exc
    if expires - issued > MAX_TTL_SECONDS or expires <= issued:
        raise InternalAuthError("Authentication required.")
    current = int(time.time() if now is None else now)
    if issued > current + 60:
        raise InternalAuthError("Authentication required.")
    if current >= expires:
        raise InternalAuthError("Authentication required.")
    email = payload.get("email") or ""
    if not isinstance(email, str):
        email = ""
    return UserClaims(uid=uid, email=email, issued_at=issued, expires_at=expires)
