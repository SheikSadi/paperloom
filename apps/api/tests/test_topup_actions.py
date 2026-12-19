"""Slack Confirm & Credit interactivity and signed email confirmation."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore
from app.billing.actions import sign_topup_action, verify_topup_action
from app.billing.ledger import FirestoreBillingLedger
from app.config import Settings
from app.factory import Services
from app.main import create_app
from app.security.internal_auth import sign_user_token
from tests.memory_firestore import MemoryFirestore
from tests.test_milestone3 import KEK, _Blobs, _Vault

SLACK_SECRET = "slack-signing-secret"
ACTION_SECRET = "topup-action-secret"
RESPONSE_URL = "https://hooks.slack.com/actions/T000/B000/response-token"


def _settings(tmp_path, **overrides) -> Settings:
    values = {
        "storage": "gcp",
        "data_dir": tmp_path,
        "internal_auth_secret": "test-secret",
        "gcs_bucket": "papers",
        "kms_key": KEK,
        "bdt_per_usd": 120,
        "bkash_merchant_number": "01700000000",
        "admin_emails": "sadi@example.com",
        "slack_signing_secret": SLACK_SECRET,
        "slack_admin_user_ids": "UADMIN",
        "topup_action_signing_secret": ACTION_SECRET,
        "public_app_url": "https://research.ai4pbd.com",
    }
    values.update(overrides)
    return Settings(**values)


def _app_bundle(tmp_path, settings: Settings):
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


async def _create_topup(client: AsyncClient) -> dict:
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "buyer@example.com")}
    created = await client.post(
        "/api/billing/bd-topup",
        headers=headers,
        json={"provider": "bkash", "pack_id": "pack_5", "trx_id": "BKASH1234", "sender": "01700000000"},
    )
    assert created.status_code == 200
    return created.json()


def _slack_headers(body: bytes, secret: str = SLACK_SECRET, timestamp: int | None = None) -> dict[str, str]:
    issued = str(int(time.time() if timestamp is None else timestamp))
    digest = hmac.new(secret.encode(), f"v0:{issued}:".encode() + body, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Signature": f"v0={digest}",
        "X-Slack-Request-Timestamp": issued,
        "Content-Type": "application/x-www-form-urlencoded",
    }


def _slack_body(request_id: str, *, user_id: str = "UADMIN", username: str = "sadi") -> bytes:
    payload = {
        "type": "block_actions",
        "user": {"id": user_id, "username": username},
        "response_url": RESPONSE_URL,
        "actions": [{"action_id": "approve_topup", "value": f"user-a:{request_id}"}],
    }
    return urlencode({"payload": json.dumps(payload)}).encode()


def _install_httpx(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    captured: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)

    def fake_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(wrapped), timeout=httpx.Timeout(5.0))

    monkeypatch.setattr("app.billing.notify.notify_http_client", fake_client)
    monkeypatch.setattr("app.billing.actions.notify_http_client", fake_client)
    return captured


@pytest.mark.asyncio
async def test_slack_interact_approves_and_replaces_the_original_message(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    captured = _install_httpx(monkeypatch, lambda _request: httpx.Response(200, text="ok"))
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            body = _slack_body(created["id"])
            approved = await client.post("/api/billing/slack/interact", content=body, headers=_slack_headers(body))
            assert approved.status_code == 200
            assert "Approved by @sadi" in approved.json()["text"]
            assert "$5.00" in approved.json()["text"]
            assert "BKASH1234" in approved.json()["text"]
            stored = backend.docs[f"users/user-a/topup_requests/{created['id']}"]
            assert stored["status"] == "approved"
            assert int(backend.docs["users/user-a"]["credit_balance_microusd"]) == 5_000_000
            again_body = _slack_body(created["id"])
            again = await client.post(
                "/api/billing/slack/interact",
                content=again_body,
                headers=_slack_headers(again_body),
            )
            assert again.status_code == 200
            assert "Already approved" in again.json()["text"]
            assert int(backend.docs["users/user-a"]["credit_balance_microusd"]) == 5_000_000
    assert captured
    posted = json.loads(captured[-1].content.decode())
    assert str(captured[-1].url) == RESPONSE_URL
    assert posted["replace_original"] is True
    assert "Already approved" in posted["text"] or "Approved by @sadi" in posted["text"]


@pytest.mark.asyncio
async def test_slack_signature_failures(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    _backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    body = _slack_body("tu_missing")
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            bad = await client.post(
                "/api/billing/slack/interact",
                content=body,
                headers=_slack_headers(body, secret="wrong-secret"),
            )
            assert bad.status_code == 401
            stale = await client.post(
                "/api/billing/slack/interact",
                content=body,
                headers=_slack_headers(body, timestamp=int(time.time()) - 600),
            )
            assert stale.status_code == 401

    unset = _settings(tmp_path, slack_signing_secret="replace-me")
    _backend2, services2 = _app_bundle(tmp_path, unset)

    async def fake_build_unset(_settings: Settings) -> Services:
        return services2

    monkeypatch.setattr("app.main.build_services", fake_build_unset)
    app2 = create_app(unset)
    async with app2.router.lifespan_context(app2):
        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client:
            missing = await client.post(
                "/api/billing/slack/interact",
                content=body,
                headers=_slack_headers(body),
            )
            assert missing.status_code == 503


@pytest.mark.asyncio
async def test_slack_admin_allowlist_rejects_other_users(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            body = _slack_body(created["id"], user_id="UOTHER", username="intruder")
            denied = await client.post("/api/billing/slack/interact", content=body, headers=_slack_headers(body))
            assert denied.status_code == 200
            assert denied.json()["response_type"] == "ephemeral"
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "pending"


@pytest.mark.asyncio
async def test_empty_slack_admin_allowlist_fails_closed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, slack_admin_user_ids="  ")
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            body = _slack_body(created["id"])
            denied = await client.post("/api/billing/slack/interact", content=body, headers=_slack_headers(body))
            assert denied.status_code == 200
            assert denied.json()["response_type"] == "ephemeral"
            assert "SLACK_ADMIN_USER_IDS" in denied.json()["text"]
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "pending"
            assert int(backend.docs.get("users/user-a", {}).get("credit_balance_microusd") or 0) == 0


@pytest.mark.asyncio
async def test_malformed_slack_button_value_returns_ephemeral_error(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            payload = {
                "type": "block_actions",
                "user": {"id": "UADMIN", "username": "sadi"},
                "actions": [{"action_id": "approve_topup", "value": "user-a:bad/id"}],
            }
            body = urlencode({"payload": json.dumps(payload)}).encode()
            response = await client.post("/api/billing/slack/interact", content=body, headers=_slack_headers(body))
            assert response.status_code == 200
            assert response.json()["response_type"] == "ephemeral"
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "pending"


@pytest.mark.asyncio
async def test_email_confirm_get_does_not_credit_and_post_is_idempotent(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            token = sign_topup_action(ACTION_SECRET, uid="user-a", request_id=created["id"])
            preview = await client.get("/api/billing/topup/confirm", params={"token": token})
            assert preview.status_code == 200
            assert "text/html" in preview.headers["content-type"]
            assert preview.headers["x-frame-options"] == "DENY"
            assert preview.headers["content-security-policy"] == "frame-ancestors 'none'"
            assert preview.headers["referrer-policy"] == "no-referrer"
            assert preview.headers["cache-control"] == "no-store"
            assert "Confirm &amp; Credit Account" in preview.text
            assert "buyer@example.com" in preview.text
            assert "BKASH1234" in preview.text
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "pending"
            assert int(backend.docs.get("users/user-a", {}).get("credit_balance_microusd") or 0) == 0

            credited = await client.post("/api/billing/topup/confirm", data={"token": token})
            assert credited.status_code == 200
            assert credited.headers["x-frame-options"] == "DENY"
            assert credited.headers["cache-control"] == "no-store"
            assert "Approved" in credited.text
            assert "$5.00" in credited.text
            assert "buyer@example.com" in credited.text
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "approved"
            assert int(backend.docs["users/user-a"]["credit_balance_microusd"]) == 5_000_000

            again = await client.post("/api/billing/topup/confirm", data={"token": token})
            assert again.status_code == 200
            assert "Already approved" in again.text
            assert int(backend.docs["users/user-a"]["credit_balance_microusd"]) == 5_000_000

            preview_done = await client.get("/api/billing/topup/confirm", params={"token": token})
            assert "Already approved" in preview_done.text
            assert "Confirm &amp; Credit Account" not in preview_done.text


@pytest.mark.asyncio
async def test_email_confirm_rejects_expired_and_tampered_tokens(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await _create_topup(client)
            expired = sign_topup_action(
                ACTION_SECRET,
                uid="user-a",
                request_id=created["id"],
                now=int(time.time()) - 80 * 60 * 60,
            )
            stale = await client.get("/api/billing/topup/confirm", params={"token": expired})
            assert stale.status_code == 401
            assert "expired" in stale.text
            token = sign_topup_action(ACTION_SECRET, uid="user-a", request_id=created["id"])
            tampered = token[:-2] + ("0" if token[-2] != "0" else "1") + token[-1]
            forged = await client.post("/api/billing/topup/confirm", data={"token": tampered})
            assert forged.status_code == 401
            assert backend.docs[f"users/user-a/topup_requests/{created['id']}"]["status"] == "pending"


def test_confirm_html_escapes_dynamic_fields() -> None:
    from app.billing.actions import confirm_form_html, confirm_result_html

    details = {
        "provider": "bKash",
        "amount_bdt": "600",
        "amount_usd": "5.00",
        "sender": "<script>alert(1)</script>",
        "trx_id": "BKASH1234",
        "email": "buyer@example.com<script>",
        "status": "pending",
        "request_id": "tu_abc",
        "uid": "user-a",
    }
    page = confirm_form_html(details, "tok<script>")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "buyer@example.com&lt;script&gt;" in page
    result = confirm_result_html(details, idempotent=False)
    assert "<script>" not in result
    assert "buyer@example.com&lt;script&gt;" in result


def test_non_ascii_slack_signature_is_rejected() -> None:
    from app.billing.actions import ActionError, verify_slack_signature

    with pytest.raises(ActionError) as rejected:
        verify_slack_signature(
            secret=SLACK_SECRET,
            timestamp=str(int(time.time())),
            signature="v0=café",
            body=b"payload={}",
        )
    assert rejected.value.status_code == 401


def test_topup_action_token_round_trip() -> None:
    token = sign_topup_action(ACTION_SECRET, uid="user-a", request_id="tu_abc", now=1_700_000_000)
    claims = verify_topup_action(ACTION_SECRET, token, now=1_700_000_100)
    assert claims["uid"] == "user-a"
    assert claims["request_id"] == "tu_abc"
    with pytest.raises(Exception):
        verify_topup_action("other-secret", token, now=1_700_000_100)


@pytest.mark.asyncio
async def test_hosted_slack_and_confirm_routes_do_not_need_a_user_token(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _backend, services = _app_bundle(tmp_path, settings)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    body = _slack_body("tu_missing")
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            slack = await client.post("/api/billing/slack/interact", content=body, headers=_slack_headers(body))
            assert slack.status_code != 401 or slack.json().get("detail") != "Authentication required."
            confirm = await client.get("/api/billing/topup/confirm", params={"token": "nope"})
            assert confirm.status_code != 401 or "Authentication required" not in confirm.text
