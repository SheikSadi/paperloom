"""Verify the BFF user assertion on hosted /api requests.

Local mode does not consult this middleware. The check runs for the whole
ASGI call, including an SSE body, so Firestore reads inside a stream still see
the same uid.
"""

import json

from app.config import Settings
from app.security.identity import current_email, current_uid
from app.security.internal_auth import InternalAuthError, verify_user_token

# Polar verifies webhook-id, webhook-timestamp, and webhook-signature.
# Other billing routes still require the BFF user assertion.
_PUBLIC_PATHS = {
    "/api/billing/webhooks/polar",
    "/api/billing/polar/webhook",
    "/api/billing/slack/interact",
    "/api/billing/topup/confirm",
}
_OPEN_PATHS = {"/health", "/healthz", "/docs", "/redoc", "/openapi.json"}


class InternalAuthMiddleware:
    def __init__(self, app, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http" or self.settings.storage != "gcp":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        method = (scope.get("method") or "GET").upper()
        if method == "OPTIONS" or path in _OPEN_PATHS or path.rstrip("/") in _PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return
        if not path.startswith("/api"):
            await self.app(scope, receive, send)
            return
        if not self.settings.internal_auth_secret:
            await _json(send, 503, {"detail": "INTERNAL_AUTH_SECRET is not configured."})
            return
        token = _header(scope, "x-paperloom-user-token")
        try:
            claims = verify_user_token(self.settings.internal_auth_secret, token or "")
        except InternalAuthError:
            await _json(send, 401, {"detail": "Authentication required."})
            return
        state = scope.setdefault("state", {})
        state["user_uid"] = claims.uid
        state["user_email"] = claims.email
        uid_token = current_uid.set(claims.uid)
        email_token = current_email.set(claims.email)
        try:
            await self.app(scope, receive, send)
        finally:
            current_uid.reset(uid_token)
            current_email.reset(email_token)


def _header(scope, name: str) -> str | None:
    target = name.lower().encode("latin-1")
    for key, value in scope.get("headers") or []:
        if key.lower() == target:
            return value.decode("latin-1")
    return None


async def _json(send, status: int, payload: dict[str, str]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
