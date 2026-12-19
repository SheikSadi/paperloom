"""Signed email confirm links and Slack interactivity for pending top-ups."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app.billing.errors import BillingError
from app.billing.notify import (
    format_usd,
    notify_http_client,
    provider_label,
    slack_escape,
    slack_webhook_url,
)
from app.billing.secrets import is_configured_secret
from app.config import Settings

logger = logging.getLogger(__name__)

TOKEN_TTL_SECONDS = 72 * 60 * 60
SLACK_TIMESTAMP_TOLERANCE = 5 * 60
_MAX_BODY_BYTES = 1_000_000


class ActionError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def action_signing_secret(settings: Settings) -> str:
    if is_configured_secret(settings.topup_action_signing_secret):
        return settings.topup_action_signing_secret.strip()
    if is_configured_secret(settings.internal_auth_secret):
        return settings.internal_auth_secret.strip()
    return ""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def sign_topup_action(
    secret: str,
    *,
    uid: str,
    request_id: str,
    now: int | None = None,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
) -> str:
    if not secret:
        raise ActionError(503, "Top-up confirmation is not configured.")
    issued = int(time.time() if now is None else now)
    payload = {
        "action": "approve",
        "exp": issued + int(ttl_seconds),
        "request_id": request_id,
        "uid": uid,
    }
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64(signature)}"


def verify_topup_action(secret: str, token: str, *, now: int | None = None) -> dict[str, str]:
    if not secret:
        raise ActionError(503, "Top-up confirmation is not configured.")
    raw = (token or "").strip()
    if raw.count(".") != 1:
        raise ActionError(401, "This confirmation link is invalid.")
    body, presented = raw.split(".", 1)
    if not body or not presented:
        raise ActionError(401, "This confirmation link is invalid.")
    expected = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    try:
        given = _b64decode(presented)
    except Exception as exc:
        raise ActionError(401, "This confirmation link is invalid.") from exc
    if not hmac.compare_digest(expected, given):
        raise ActionError(401, "This confirmation link is invalid.")
    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
    except Exception as exc:
        raise ActionError(401, "This confirmation link is invalid.") from exc
    if not isinstance(payload, dict) or payload.get("action") != "approve":
        raise ActionError(401, "This confirmation link is invalid.")
    uid = str(payload.get("uid") or "").strip()
    request_id = str(payload.get("request_id") or "").strip()
    try:
        expires = int(payload.get("exp"))
    except (TypeError, ValueError) as exc:
        raise ActionError(401, "This confirmation link is invalid.") from exc
    current = int(time.time() if now is None else now)
    if expires < current:
        raise ActionError(401, "This confirmation link has expired.")
    if not uid or not request_id:
        raise ActionError(401, "This confirmation link is invalid.")
    return {"uid": uid, "request_id": request_id, "action": "approve"}


def confirm_url(settings: Settings, token: str) -> str:
    base = (settings.public_app_url or "").strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "https" or not parsed.hostname:
        base = "https://research.ai4pbd.com"
    return f"{base}/api/billing/topup/confirm?token={token}"


def verify_slack_signature(
    *,
    secret: str | None,
    timestamp: str,
    signature: str,
    body: bytes,
    now: float | None = None,
) -> None:
    if not is_configured_secret(secret):
        raise ActionError(503, "SLACK_SIGNING_SECRET is not configured.")
    try:
        issued = int((timestamp or "").strip())
    except ValueError as exc:
        raise ActionError(401, "Slack signature was rejected.") from exc
    current = time.time() if now is None else float(now)
    if abs(current - issued) > SLACK_TIMESTAMP_TOLERANCE:
        raise ActionError(401, "Slack signature was rejected.")
    presented = (signature or "").strip()
    if not presented.startswith("v0="):
        raise ActionError(401, "Slack signature was rejected.")
    try:
        presented_bytes = presented.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ActionError(401, "Slack signature was rejected.") from exc
    basestring = b"v0:" + str(issued).encode("ascii") + b":" + body
    digest = hmac.new((secret or "").encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    expected = f"v0={digest}".encode("ascii")
    if not hmac.compare_digest(expected, presented_bytes):
        raise ActionError(401, "Slack signature was rejected.")


def parse_slack_payload(body: bytes) -> dict[str, Any]:
    if len(body) > _MAX_BODY_BYTES:
        raise ActionError(413, "Slack payload is too large.")
    try:
        form = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError as exc:
        raise ActionError(400, "Slack payload was not form data.") from exc
    raw = (form.get("payload") or [""])[0]
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ActionError(400, "Slack payload was not JSON.") from exc
    if not isinstance(payload, dict):
        raise ActionError(400, "Slack payload was not JSON.")
    return payload


def slack_action_value(payload: dict[str, Any]) -> tuple[str, str] | None:
    if payload.get("type") != "block_actions":
        return None
    for action in payload.get("actions") or []:
        if not isinstance(action, dict):
            continue
        if action.get("action_id") != "approve_topup":
            continue
        value = str(action.get("value") or "")
        uid, separator, request_id = value.partition(":")
        if separator and uid.strip() and request_id.strip():
            return uid.strip(), request_id.strip()
    return None


def slack_user(payload: dict[str, Any]) -> tuple[str, str]:
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    user_id = str(user.get("id") or "").strip()
    username = str(user.get("username") or user.get("name") or user_id or "admin").strip()
    return user_id, username


def topup_view(topup: dict[str, Any], *, uid: str, email: str = "") -> dict[str, str]:
    buyer = (email or str(topup.get("email") or "")).strip() or "—"
    return {
        "uid": uid,
        "request_id": str(topup.get("id") or ""),
        "provider": provider_label(str(topup.get("provider") or "")),
        "amount_bdt": str(int(topup.get("amount_bdt") or 0)),
        "amount_usd": format_usd(int(topup.get("amount_microusd") or 0)),
        "sender": str(topup.get("sender") or "").strip() or "—",
        "trx_id": str(topup.get("trx_id") or ""),
        "email": buyer,
        "status": str(topup.get("status") or "pending"),
    }


async def load_topup(billing: Any, uid: str, request_id: str) -> dict[str, Any]:
    getter = getattr(billing, "get_topup", None)
    topup = await getter(uid, request_id) if callable(getter) else None
    if not topup:
        raise ActionError(404, "Top-up request not found.")
    return topup


async def approve_pending_topup(
    billing: Any,
    uid: str,
    request_id: str,
    *,
    admin_email: str,
) -> dict[str, Any]:
    try:
        return await billing.approve_topup(uid, request_id, admin_email=admin_email)
    except BillingError as exc:
        raise ActionError(exc.status_code, str(exc.detail)) from exc


def slack_status_text(*, username: str, details: dict[str, str], idempotent: bool) -> str:
    if idempotent:
        return (
            f"ℹ️ Already approved — ${slack_escape(details['amount_usd'])} "
            f"(TrxID: {slack_escape(details['trx_id'])})"
        )
    return (
        f"✅ Approved by @{slack_escape(username)} — ${slack_escape(details['amount_usd'])} "
        f"credited (TrxID: {slack_escape(details['trx_id'])})"
    )


async def post_slack_response(response_url: str, text: str, client: httpx.AsyncClient | None = None) -> None:
    url = slack_webhook_url(response_url)
    if not url:
        logger.warning("Ignoring Slack response_url that is not a Slack Incoming Webhook.")
        return
    owns = client is None
    http = client or notify_http_client()
    try:
        response = await http.post(
            url,
            json={
                "replace_original": True,
                "text": text,
                "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
            },
        )
        if response.status_code >= 400:
            logger.warning("Slack response_url returned HTTP %s.", response.status_code)
    except Exception as exc:
        logger.warning("Slack response_url update failed (%s).", type(exc).__name__)
    finally:
        if owns:
            await http.aclose()


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: Georgia, serif; margin: 0; background: #f6f1e7; color: #1d1a16; }}
    main {{ max-width: 32rem; margin: 2.5rem auto; padding: 1.5rem; background: #fffdf8; border: 1px solid #ddd2c0; border-radius: 1rem; }}
    h1 {{ font-size: 1.6rem; margin: 0 0 1rem; }}
    dl {{ display: grid; grid-template-columns: 8rem 1fr; gap: 0.4rem 0.8rem; }}
    dt {{ color: #6b6258; }}
    button, .done {{ display: inline-block; margin-top: 1.25rem; background: #1f7a4d; color: #fff; border: 0; border-radius: 999px; padding: 0.75rem 1.2rem; font-size: 1rem; }}
    .muted {{ color: #6b6258; }}
    .error {{ color: #9a3412; }}
  </style>
</head>
<body>
  <main>
    {body}
  </main>
</body>
</html>
"""


def confirm_form_html(details: dict[str, str], token: str) -> str:
    rows = "".join(
        f"<dt>{html.escape(label)}</dt><dd>{html.escape(details[key])}</dd>"
        for label, key in (
            ("Provider", "provider"),
            ("Amount", "amount_bdt"),
            ("USD", "amount_usd"),
            ("Sender", "sender"),
            ("TrxID", "trx_id"),
            ("Buyer", "email"),
            ("Status", "status"),
            ("Request", "request_id"),
        )
    )
    amount_bdt = html.escape(details["amount_bdt"])
    amount_usd = html.escape(details["amount_usd"])
    if details["status"] == "approved":
        action = '<p class="done">Already approved</p>'
    else:
        action = (
            f'<form method="POST" action="/api/billing/topup/confirm">'
            f'<input type="hidden" name="token" value="{html.escape(token)}">'
            f'<button type="submit">Confirm &amp; Credit Account</button>'
            f"</form>"
        )
    body = (
        "<h1>Confirm top-up</h1>"
        f"<p>Review this {html.escape(details['provider'])} payment of {amount_bdt} BDT "
        f"(${amount_usd}) before crediting the account.</p>"
        f"<dl>{rows}</dl>"
        f"{action}"
    )
    return _page("Confirm top-up", body)


def confirm_result_html(details: dict[str, str], *, idempotent: bool) -> str:
    amount = html.escape(details["amount_usd"])
    email = html.escape(details["email"])
    trx = html.escape(details["trx_id"])
    if idempotent:
        heading = "Already approved"
        message = f"This top-up was already credited (${amount}) for {email}."
    else:
        heading = "Approved"
        message = f"✅ Approved — ${amount} credited to {email}."
    body = (
        f"<h1>{html.escape(heading)}</h1>"
        f"<p>{message}</p>"
        f"<p class=\"muted\">TrxID: {trx}</p>"
    )
    return _page(heading, body)


def confirm_error_html(message: str) -> str:
    body = f'<h1>Could not confirm</h1><p class="error">{html.escape(message)}</p>'
    return _page("Could not confirm", body)
