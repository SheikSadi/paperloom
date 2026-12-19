"""Best-effort Slack and Resend alerts for a new pending bKash/Nagad top-up.

Failures are logged and swallowed. The buyer-facing ``POST /api/billing/bd-topup``
response never waits on these calls when they run as FastAPI background tasks.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlparse

import httpx

from app.billing.secrets import is_configured_secret
from app.config import Settings

logger = logging.getLogger(__name__)

NOTIFY_TIMEOUT_SECONDS = 5.0
SLACK_WEBHOOK_PREFIX = "https://hooks.slack.com/"
RESEND_EMAILS_URL = "https://api.resend.com/emails"
DEFAULT_RESEND_FROM = "PaperLoom <noreply@ai4pbd.com>"
_PROVIDER_LABELS = {"bkash": "bKash", "nagad": "Nagad"}


def notify_http_client() -> httpx.AsyncClient:
    """Short-timeout client used only for optional admin notifications."""

    return httpx.AsyncClient(
        timeout=httpx.Timeout(NOTIFY_TIMEOUT_SECONDS, connect=3.0),
        follow_redirects=False,
        trust_env=False,
    )


def slack_webhook_url(value: str | None) -> str | None:
    """Return a Slack Incoming Webhook URL, or None when the channel is disabled."""

    if not is_configured_secret(value):
        return None
    url = (value or "").strip()
    if not url.startswith(SLACK_WEBHOOK_PREFIX):
        logger.warning("Ignoring TOPUP_SLACK_WEBHOOK_URL that is not a Slack Incoming Webhook.")
        return None
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "hooks.slack.com" or parsed.username or parsed.password:
        logger.warning("Ignoring TOPUP_SLACK_WEBHOOK_URL that is not a Slack Incoming Webhook.")
        return None
    return url


def admin_notify_recipient(settings: Settings) -> str:
    """ADMIN_NOTIFY_EMAIL, or the first address in ADMIN_EMAILS."""

    configured = _single_line(settings.admin_notify_email)
    if configured:
        return configured
    for item in (settings.admin_emails or "").split(","):
        email = _single_line(item)
        if email:
            return email
    return ""


def resend_from_email(settings: Settings) -> str:
    value = _single_line(settings.resend_from_email)
    return value or DEFAULT_RESEND_FROM


def provider_label(provider: str) -> str:
    name = (provider or "").strip().lower()
    return _PROVIDER_LABELS.get(name, name or "unknown")


def format_usd(microusd: int) -> str:
    sign = "-" if microusd < 0 else ""
    value = abs(int(microusd))
    whole, frac = divmod(value, 1_000_000)
    text = f"{whole}.{frac:06d}".rstrip("0")
    if text.endswith("."):
        text += "00"
    elif len(text.split(".")[1]) < 2:
        text += "0"
    return sign + text


def approve_payload(uid: str, request_id: str) -> str:
    return json.dumps({"uid": uid, "request_id": request_id}, separators=(",", ":"))


def slack_escape(value: str) -> str:
    """Escape Slack mrkdwn control characters in user-supplied text."""

    return (
        _single_line(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _single_line(value: object) -> str:
    text = str(value or "")
    return " ".join(text.replace("\r", "\n").split())


def topup_details(
    *,
    uid: str,
    email: str,
    request: dict[str, Any],
) -> dict[str, str]:
    request_id = _single_line(request.get("id"))
    provider = provider_label(str(request.get("provider") or ""))
    amount_bdt = str(int(request.get("amount_bdt") or 0))
    amount_usd = format_usd(int(request.get("amount_microusd") or 0))
    sender = _single_line(request.get("sender")) or "—"
    trx_id = _single_line(request.get("trx_id"))
    buyer_email = _single_line(email) or "—"
    buyer_uid = _single_line(uid)
    return {
        "request_id": request_id,
        "provider": provider,
        "amount_bdt": amount_bdt,
        "amount_usd": amount_usd,
        "sender": sender,
        "trx_id": trx_id,
        "email": buyer_email,
        "uid": buyer_uid,
        "approve_json": approve_payload(buyer_uid, request_id),
    }


def slack_message(details: dict[str, str]) -> str:
    return "\n".join(
        [
            f"New {slack_escape(details['provider'])} top-up pending approval",
            f"*Provider:* {slack_escape(details['provider'])}",
            f"*Amount:* {slack_escape(details['amount_bdt'])} BDT / ${slack_escape(details['amount_usd'])}",
            f"*Sender:* {slack_escape(details['sender'])}",
            f"*TrxID:* {slack_escape(details['trx_id'])}",
            f"*Buyer:* {slack_escape(details['email'])} (`{slack_escape(details['uid'])}`)",
            f"*Request ID:* `{slack_escape(details['request_id'])}`",
            "Approve with `POST /api/billing/admin/approve-topup`:",
            f"```{slack_escape(details['approve_json'])}```",
        ]
    )


def slack_blocks(details: dict[str, str]) -> list[dict[str, Any]]:
    confirm_text = (
        f"Approve this top-up and credit ${slack_escape(details['amount_usd'])} "
        f"to {slack_escape(details['email'])}?"
    )
    return [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"New {details['provider']} top-up pending approval"},
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Provider:*\n{slack_escape(details['provider'])}"},
                {
                    "type": "mrkdwn",
                    "text": (
                        f"*Amount:*\n{slack_escape(details['amount_bdt'])} BDT / "
                        f"${slack_escape(details['amount_usd'])}"
                    ),
                },
                {"type": "mrkdwn", "text": f"*Sender:*\n{slack_escape(details['sender'])}"},
                {"type": "mrkdwn", "text": f"*TrxID:*\n{slack_escape(details['trx_id'])}"},
                {"type": "mrkdwn", "text": f"*Buyer:*\n{slack_escape(details['email'])}"},
                {"type": "mrkdwn", "text": f"*Request ID:*\n`{slack_escape(details['request_id'])}`"},
            ],
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "style": "primary",
                    "action_id": "approve_topup",
                    "text": {"type": "plain_text", "text": "Confirm & Credit"},
                    "value": f"{details['uid']}:{details['request_id']}",
                    "confirm": {
                        "title": {"type": "plain_text", "text": "Confirm top-up"},
                        "text": {"type": "mrkdwn", "text": confirm_text},
                        "confirm": {"type": "plain_text", "text": "Confirm & Credit"},
                        "deny": {"type": "plain_text", "text": "Cancel"},
                    },
                }
            ],
        },
    ]


def email_subject(details: dict[str, str]) -> str:
    return (
        f"[PaperLoom] New {details['provider']} top-up: "
        f"{details['amount_bdt']} BDT ({details['trx_id']})"
    )


def email_body(details: dict[str, str], confirm_link: str = "") -> str:
    lines = [
        f"New {details['provider']} top-up pending approval",
        f"Provider: {details['provider']}",
        f"Amount: {details['amount_bdt']} BDT / ${details['amount_usd']}",
        f"Sender: {details['sender']}",
        f"TrxID: {details['trx_id']}",
        f"Buyer email: {details['email']}",
        f"Buyer uid: {details['uid']}",
        f"Request ID: {details['request_id']}",
        "Approve with POST /api/billing/admin/approve-topup:",
        details["approve_json"],
    ]
    if confirm_link:
        lines.extend(["", f"Confirm & Credit ${details['amount_usd']}: {confirm_link}"])
    return "\n".join(lines)


def email_html(details: dict[str, str], confirm_link: str) -> str:
    import html as html_lib

    rows = "".join(
        (
            f"<tr><td style=\"padding:4px 12px 4px 0;color:#6b6258\">{html_lib.escape(label)}</td>"
            f"<td>{html_lib.escape(details[key])}</td></tr>"
        )
        for label, key in (
            ("Provider", "provider"),
            ("Amount", "amount_bdt"),
            ("USD", "amount_usd"),
            ("Sender", "sender"),
            ("TrxID", "trx_id"),
            ("Buyer email", "email"),
            ("Buyer uid", "uid"),
            ("Request ID", "request_id"),
        )
    )
    button = ""
    if confirm_link:
        button = (
            f'<p style="margin:24px 0 8px">'
            f'<a href="{html_lib.escape(confirm_link, quote=True)}" '
            f'style="display:inline-block;background:#1f7a4d;color:#ffffff;text-decoration:none;'
            f'padding:12px 18px;border-radius:999px;font-weight:600">'
            f"Confirm &amp; Credit ${html_lib.escape(details['amount_usd'])}</a></p>"
        )
    return (
        "<div style=\"font-family:Georgia,serif;color:#1d1a16\">"
        f"<p>New {html_lib.escape(details['provider'])} top-up pending approval</p>"
        f"<table>{rows}</table>"
        f"{button}"
        "</div>"
    )


async def notify_new_topup(
    settings: Settings,
    *,
    uid: str,
    email: str,
    request: dict[str, Any],
    client: httpx.AsyncClient | None = None,
) -> None:
    """Send optional Slack and Resend alerts. Never raises to the caller."""

    try:
        details = topup_details(uid=uid, email=email, request=request)
        slack_url = slack_webhook_url(settings.topup_slack_webhook_url)
        resend_key = settings.resend_api_key if is_configured_secret(settings.resend_api_key) else ""
        recipient = admin_notify_recipient(settings) if resend_key else ""
        confirm_link = _confirm_link(settings, details)
        if not slack_url and not (resend_key and recipient):
            if resend_key and not recipient:
                logger.warning("Resend top-up email skipped: ADMIN_NOTIFY_EMAIL and ADMIN_EMAILS are empty.")
            return
        owns_client = client is None
        http = client or notify_http_client()
        try:
            if slack_url:
                await _send_slack(http, slack_url, details)
            if resend_key and recipient:
                await _send_resend(
                    http,
                    resend_key,
                    recipient,
                    resend_from_email(settings),
                    details,
                    confirm_link,
                )
        finally:
            if owns_client:
                await http.aclose()
    except Exception as exc:
        logger.warning("Top-up notification failed (%s).", type(exc).__name__)


def _confirm_link(settings: Settings, details: dict[str, str]) -> str:
    from app.billing.actions import action_signing_secret, confirm_url, sign_topup_action

    secret = action_signing_secret(settings)
    if not secret or not details.get("uid") or not details.get("request_id"):
        return ""
    token = sign_topup_action(secret, uid=details["uid"], request_id=details["request_id"])
    return confirm_url(settings, token)


async def _send_slack(http: httpx.AsyncClient, url: str, details: dict[str, str]) -> None:
    try:
        response = await http.post(url, json={"text": slack_message(details), "blocks": slack_blocks(details)})
        if response.status_code >= 400:
            logger.warning("Slack top-up notification returned HTTP %s.", response.status_code)
    except Exception as exc:
        logger.warning("Slack top-up notification failed (%s).", type(exc).__name__)


async def _send_resend(
    http: httpx.AsyncClient,
    api_key: str,
    recipient: str,
    from_email: str,
    details: dict[str, str],
    confirm_link: str = "",
) -> None:
    try:
        response = await http.post(
            RESEND_EMAILS_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": from_email,
                "to": [recipient],
                "subject": email_subject(details),
                "text": email_body(details, confirm_link),
                "html": email_html(details, confirm_link),
            },
        )
        if response.status_code >= 400:
            logger.warning("Resend top-up notification returned HTTP %s.", response.status_code)
    except Exception as exc:
        logger.warning("Resend top-up notification failed (%s).", type(exc).__name__)
