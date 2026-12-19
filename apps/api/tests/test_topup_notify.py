"""Best-effort Slack and Resend alerts after a new pending BD top-up."""

from __future__ import annotations

import json
import logging
import sys

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore
from app.billing.ledger import FirestoreBillingLedger
from app.billing.notify import (
    RESEND_EMAILS_URL,
    notify_new_topup,
    slack_escape,
    slack_webhook_url,
)
from app.config import Settings
from app.factory import Services, build_services
from app.main import create_app
from app.security.internal_auth import sign_user_token
from tests.memory_firestore import MemoryFirestore
from tests.test_milestone3 import KEK, _Blobs, _Vault

SLACK_URL = "https://hooks.slack.com/services/T000/B000/test-token"
RESEND_KEY = "re_test_notify_key_123456"


def _settings(tmp_path, **overrides) -> Settings:
    values = {
        "storage": "gcp",
        "data_dir": tmp_path,
        "internal_auth_secret": "test-secret",
        "gcs_bucket": "papers",
        "kms_key": KEK,
        "bdt_per_usd": 120,
        "bkash_merchant_number": "01700000000",
        "admin_emails": "sadi@example.com,ops@example.com",
        "topup_slack_webhook_url": "",
        "resend_api_key": "",
        "admin_notify_email": "",
        "resend_from_email": "PaperLoom <noreply@ai4pbd.com>",
    }
    values.update(overrides)
    return Settings(**values)


def _services(tmp_path, settings: Settings) -> tuple[MemoryFirestore, Services]:
    backend = MemoryFirestore()
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )
    return backend, services


def _install_httpx(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    captured: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)

    def fake_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(wrapped), timeout=httpx.Timeout(5.0))

    monkeypatch.setattr("app.billing.notify.notify_http_client", fake_client)
    return captured


async def _post_topup(tmp_path, monkeypatch, settings: Settings, handler, payload: dict | None = None):
    _backend, services = _services(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    captured = _install_httpx(monkeypatch, handler)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "buyer@example.com")}
    body = payload or {
        "provider": "bkash",
        "pack_id": "pack_5",
        "trx_id": "BKASH1234",
        "sender": "01700000000",
    }
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/billing/bd-topup", headers=headers, json=body)
    return response, captured


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


@pytest.mark.asyncio
async def test_slack_only_notification_posts_webhook(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, topup_slack_webhook_url=SLACK_URL)
    response, captured = await _post_topup(tmp_path, monkeypatch, settings, _ok)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "pending"
    assert len(captured) == 1
    request = captured[0]
    assert str(request.url) == SLACK_URL
    payload = json.loads(request.content.decode())
    text = payload["text"]
    assert "bKash" in text
    assert "600 BDT" in text
    assert "$5.00" in text
    assert "01700000000" in text
    assert "BKASH1234" in text
    assert "buyer@example.com" in text
    assert "user-a" in text
    assert body["id"] in text
    assert f'{{"uid":"user-a","request_id":"{body["id"]}"}}' in text
    assert "POST /api/billing/admin/approve-topup" in text
    blocks = payload["blocks"]
    button = blocks[-1]["elements"][0]
    assert button["action_id"] == "approve_topup"
    assert button["style"] == "primary"
    assert button["text"]["text"] == "Confirm & Credit"
    assert button["value"] == f"user-a:{body['id']}"
    assert "credit $5.00" in button["confirm"]["text"]["text"]
    assert "buyer@example.com" in button["confirm"]["text"]["text"]
    assert RESEND_KEY not in text
    assert SLACK_URL not in response.text


@pytest.mark.asyncio
async def test_resend_only_notification_posts_email(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, resend_api_key=RESEND_KEY, admin_notify_email="alerts@example.com")
    response, captured = await _post_topup(tmp_path, monkeypatch, settings, _ok)
    assert response.status_code == 200
    assert len(captured) == 1
    request = captured[0]
    assert str(request.url) == RESEND_EMAILS_URL
    assert request.headers["Authorization"] == f"Bearer {RESEND_KEY}"
    payload = json.loads(request.content.decode())
    assert payload["from"] == "PaperLoom <noreply@ai4pbd.com>"
    assert payload["to"] == ["alerts@example.com"]
    assert payload["subject"] == "[PaperLoom] New bKash top-up: 600 BDT (BKASH1234)"
    text = payload["text"]
    assert "bKash" in text
    assert "600 BDT" in text
    assert "$5.00" in text
    assert "01700000000" in text
    assert "BKASH1234" in text
    assert "buyer@example.com" in text
    assert "user-a" in text
    assert response.json()["id"] in text
    assert "POST /api/billing/admin/approve-topup" in text
    html = payload["html"]
    assert "Confirm &amp; Credit $5.00" in html
    assert "/api/billing/topup/confirm?token=" in html
    assert "buyer@example.com" in html
    assert RESEND_KEY not in response.text


@pytest.mark.asyncio
async def test_resend_falls_back_to_first_admin_email(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, resend_api_key=RESEND_KEY, admin_notify_email="")
    response, captured = await _post_topup(tmp_path, monkeypatch, settings, _ok)
    assert response.status_code == 200
    payload = json.loads(captured[0].content.decode())
    assert payload["to"] == ["sadi@example.com"]


@pytest.mark.asyncio
async def test_both_channels_enabled(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        tmp_path,
        topup_slack_webhook_url=SLACK_URL,
        resend_api_key=RESEND_KEY,
        admin_notify_email="alerts@example.com",
    )
    response, captured = await _post_topup(
        tmp_path,
        monkeypatch,
        settings,
        _ok,
        payload={
            "provider": "nagad",
            "pack_id": "pack_5",
            "trx_id": "NAGAD1234",
            "sender": "01800000000",
        },
    )
    assert response.status_code == 200
    urls = [str(item.url) for item in captured]
    assert urls == [SLACK_URL, RESEND_EMAILS_URL]
    slack = json.loads(captured[0].content.decode())["text"]
    email = json.loads(captured[1].content.decode())
    assert "Nagad" in slack
    assert email["subject"] == "[PaperLoom] New Nagad top-up: 600 BDT (NAGAD1234)"


@pytest.mark.asyncio
async def test_both_channels_disabled_skips_http(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        tmp_path,
        topup_slack_webhook_url="replace-me",
        resend_api_key="replace-me",
    )
    response, captured = await _post_topup(tmp_path, monkeypatch, settings, _ok)
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert captured == []


@pytest.mark.asyncio
async def test_invalid_non_slack_webhook_is_ignored(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        tmp_path,
        topup_slack_webhook_url="https://evil.example/hooks.slack.com/services/T000/B000/x",
        resend_api_key=RESEND_KEY,
        admin_notify_email="alerts@example.com",
    )
    response, captured = await _post_topup(tmp_path, monkeypatch, settings, _ok)
    assert response.status_code == 200
    assert [str(item.url) for item in captured] == [RESEND_EMAILS_URL]


@pytest.mark.asyncio
async def test_upstream_500_does_not_fail_bd_topup(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        tmp_path,
        topup_slack_webhook_url=SLACK_URL,
        resend_api_key=RESEND_KEY,
        admin_notify_email="alerts@example.com",
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream down")

    response, captured = await _post_topup(tmp_path, monkeypatch, settings, handler)
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert len(captured) == 2


@pytest.mark.asyncio
async def test_upstream_timeout_does_not_fail_bd_topup(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, topup_slack_webhook_url=SLACK_URL)

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    response, captured = await _post_topup(tmp_path, monkeypatch, settings, handler)
    assert response.status_code == 200
    assert response.json()["status"] == "pending"
    assert len(captured) == 1


@pytest.mark.asyncio
async def test_failed_topup_does_not_notify(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, topup_slack_webhook_url=SLACK_URL)
    response, captured = await _post_topup(
        tmp_path,
        monkeypatch,
        settings,
        _ok,
        payload={"provider": "bkash", "pack_id": "pack_5", "trx_id": "no", "sender": "01700000000"},
    )
    assert response.status_code == 400
    assert captured == []


def test_slack_webhook_url_requires_hooks_slack_https() -> None:
    assert slack_webhook_url(SLACK_URL) == SLACK_URL
    assert slack_webhook_url("") is None
    assert slack_webhook_url("replace-me") is None
    assert slack_webhook_url("REPLACE-ME") is None
    assert slack_webhook_url("http://hooks.slack.com/services/T000/B000/x") is None
    assert slack_webhook_url("https://hooks.slack.com.evil.test/services/x") is None
    assert slack_webhook_url("https://example.com/hooks.slack.com/") is None


def test_slack_escape_blocks_mrkdwn_injection() -> None:
    escaped = slack_escape("ABC<https://evil.test|click>&*_`")
    assert "<https://evil.test|click>" not in escaped
    assert "&lt;https://evil.test|click&gt;" in escaped
    assert "&amp;" in escaped


@pytest.mark.asyncio
async def test_notify_logs_omit_secrets(tmp_path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    settings = _settings(
        tmp_path,
        topup_slack_webhook_url=SLACK_URL,
        resend_api_key=RESEND_KEY,
        admin_notify_email="alerts@example.com",
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed {SLACK_URL} {RESEND_KEY}")

    caplog.set_level(logging.DEBUG)
    await notify_new_topup(
        settings,
        uid="user-a",
        email="buyer@example.com",
        request={
            "id": "tu_abc",
            "provider": "bkash",
            "amount_bdt": 600,
            "amount_microusd": 5_000_000,
            "sender": "01700000000",
            "trx_id": "BKASH1234",
        },
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    logged = caplog.text
    assert SLACK_URL not in logged
    assert "test-token" not in logged
    assert RESEND_KEY not in logged


@pytest.mark.asyncio
async def test_local_notify_import_loads_no_google(tmp_path) -> None:
    services = await build_services(Settings(storage="local", data_dir=tmp_path))
    try:
        from app.billing import notify as notify_module

        assert notify_module.notify_new_topup is not None
        assert not any(name == "google" or name.startswith("google.") for name in sys.modules)
    finally:
        await services.close()
