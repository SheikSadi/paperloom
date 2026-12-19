"""Paid credits lift the free managed cap; checkout and BD top-up stay typed."""

from __future__ import annotations

import json
import sys

import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore, require_collection_path, require_document_path
from app.billing.ledger import FirestoreBillingLedger
from app.billing.spend_cap import ManagedSpendCapReached, snapshot_for_settings
from app.config import Settings
from app.factory import Services, build_services
from app.main import create_app
from app.security.internal_auth import sign_user_token
from tests.memory_firestore import MemoryFirestore
from tests.test_milestone3 import CATALOG, KEK, _Blobs, _Vault, as_user
from tests.test_spend_cap import _install_gemini, _seed_paper, _settings


def test_paid_balance_unblocks_the_settings_snapshot() -> None:
    settings = Settings()
    blocked = snapshot_for_settings(
        settings,
        {
            "user_spent_microusd": 900_000,
            "user_reserved_microusd": 0,
            "global_spent_microusd": 900_000,
            "global_reserved_microusd": 0,
            "credit_balance_microusd": 0,
        },
    )
    lifted = snapshot_for_settings(
        settings,
        {
            "user_spent_microusd": 900_000,
            "user_reserved_microusd": 0,
            "global_spent_microusd": 900_000,
            "global_reserved_microusd": 0,
            "credit_balance_microusd": 5_000_000,
        },
    )
    assert blocked["managed_spend_blocked"] is True
    assert lifted["managed_spend_blocked"] is False


@pytest.mark.asyncio
async def test_paid_credits_bypass_the_user_free_cap() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    backend.docs["users/user-a"] = {
        "uid": "user-a",
        "managed_spend_microusd": 900_000,
        "managed_spend_reserved_microusd": 0,
        "credit_balance_microusd": 5_000_000,
    }
    backend.docs["platform/managed_spend"] = {"spent_microusd": 900_000, "reserved_microusd": 0}
    reserved = await ledger.reserve_managed_spend(
        "user-a",
        50_000,
        "s_paidbypass000001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    require_document_path("platform/managed_spend/holds/s_paidbypass000001")
    require_collection_path("platform/managed_spend/holds")
    settled = await ledger.reconcile_managed_spend("user-a", "s_paidbypass000001", 12_000)
    assert settled["status"] == "settled"
    released_hold = await ledger.reserve_managed_spend(
        "user-a",
        20_000,
        "s_paidrelease00001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert released_hold["status"] == "pending"
    released = await ledger.release_managed_spend("user-a", "s_paidrelease00001", "test")
    assert released["status"] == "released"


@pytest.mark.asyncio
async def test_zero_credit_users_stay_blocked_at_ninety_percent() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    backend.docs["users/user-a"] = {
        "uid": "user-a",
        "managed_spend_microusd": 900_000,
        "managed_spend_reserved_microusd": 0,
        "credit_balance_microusd": 0,
    }
    backend.docs["platform/managed_spend"] = {"spent_microusd": 900_000, "reserved_microusd": 0}
    with pytest.raises(ManagedSpendCapReached) as blocked:
        await ledger.reserve_managed_spend(
            "user-a",
            10_000,
            "s_freecap000000001",
            "managed_turn",
            cap_microusd=1_000_000,
            block_microusd=900_000,
        )
    assert blocked.value.status_code == 402
    assert blocked.value.payload["code"] == "managed_ai_credit_limit"


@pytest.mark.asyncio
async def test_zero_credit_chat_returns_402_while_paid_chat_continues(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=ledger,
        billing_enabled=True,
    )
    calls = {"vertex": 0}
    _install_gemini(monkeypatch, calls)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper_a = await _seed_paper(store, "p_aaaaaaaaaaaaaaa7")
    with as_user("user-b"):
        paper_b = await _seed_paper(store, "p_bbbbbbbbbbbbbbb7")
    backend.docs["users/user-a"]["managed_spend_microusd"] = 900_000
    backend.docs["users/user-a"]["credit_balance_microusd"] = 0
    backend.docs["users/user-b"]["managed_spend_microusd"] = 900_000
    backend.docs["users/user-b"]["credit_balance_microusd"] = 5_000_000
    backend.docs["platform/managed_spend"] = {"spent_microusd": 200_000, "reserved_microusd": 0}

    app = create_app(settings)
    headers_a = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    headers_b = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-b", "b@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            blocked = await client.post(
                "/api/agent/chat",
                headers=headers_a,
                json={"paper_id": paper_a.id, "message": "Still free?"},
            )
            assert blocked.status_code == 402
            assert blocked.json()["detail"]["code"] == "managed_ai_credit_limit"
            assert calls["vertex"] == 0

            paid = await client.post(
                "/api/agent/chat",
                headers=headers_b,
                json={"paper_id": paper_b.id, "message": "Paid turn"},
            )
            assert paid.status_code == 200
            assert calls["vertex"] == 1
            assert backend.docs["users/user-b"]["credit_balance_microusd"] < 5_000_000


@pytest.mark.asyncio
async def test_billing_options_and_unconfigured_polar_checkout(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        polar_access_token="",
        polar_product_map_json="",
        bkash_merchant_number="01700000000",
        nagad_merchant_number="",
        bdt_per_usd=120,
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            options = await client.get("/api/billing/options", headers=headers)
            assert options.status_code == 200
            body = options.json()
            assert body["polar_enabled"] is False
            assert "not configured" in (body["polar_message"] or "")
            assert body["bkash_enabled"] is True
            assert body["bkash_merchant_number"] == "01700000000"
            assert body["nagad_enabled"] is False
            assert body["nagad_merchant_number"] is None
            assert {pack["id"] for pack in body["packs"]} >= {"pack_5", "pack_15"}
            dumped = json.dumps(body)
            assert "polar_access_token" not in dumped
            assert "POLAR_ACCESS_TOKEN" not in dumped
            assert settings.polar_access_token == ""

            checkout = await client.post("/api/billing/checkout", headers=headers, json={"pack_id": "pack_5"})
            assert checkout.status_code == 503
            detail = checkout.json()["detail"]
            assert detail["code"] == "polar_unconfigured"
            assert "API key" in detail["message"]
            assert detail["byok_settings_path"] == "/settings#byok"


@pytest.mark.asyncio
async def test_configured_polar_checkout_returns_a_url(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        polar_access_token="polar_live_token",
        polar_product_map_json=CATALOG,
        public_app_url="https://research.ai4pbd.com",
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    async def fake_checkout(**_kwargs) -> str:
        return "https://buy.polar.sh/checkout/pack-5"

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    monkeypatch.setattr("app.billing.router.create_polar_checkout", fake_checkout)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            options = await client.get("/api/billing/options", headers=headers)
            assert options.json()["polar_enabled"] is True
            checkout = await client.post("/api/billing/checkout", headers=headers, json={"pack_id": "pack_5"})
            assert checkout.status_code == 200
            assert checkout.json()["url"] == "https://buy.polar.sh/checkout/pack-5"
            assert "polar_live_token" not in checkout.text


@pytest.mark.asyncio
async def test_bd_topup_accepts_pack_id_and_rejects_bad_trx(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        bdt_per_usd=120,
        bkash_merchant_number="01700000000",
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            bad = await client.post(
                "/api/billing/bd-topup",
                headers=headers,
                json={"provider": "bkash", "pack_id": "pack_5", "trx_id": "no", "sender": "01700000000"},
            )
            assert bad.status_code == 400
            created = await client.post(
                "/api/billing/bd-topup",
                headers=headers,
                json={
                    "provider": "nagad",
                    "pack_id": "pack_5",
                    "trx_id": "NAGAD1234",
                    "sender": "01800000000",
                },
            )
            assert created.status_code == 200
            body = created.json()
            assert body["status"] == "pending"
            assert body["amount_bdt"] == 600
            assert body["provider"] == "nagad"
            require_document_path(f"users/user-a/topup_requests/{body['id']}")
            require_document_path("topup_trx/nagad_NAGAD1234")


@pytest.mark.asyncio
async def test_local_storage_billing_options_stay_offline(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            options = await client.get("/api/billing/options")
            assert options.status_code == 200
            assert options.json()["mode"] == "local"
            checkout = await client.post("/api/billing/checkout", json={"pack_id": "pack_5"})
            assert checkout.status_code == 501
    assert not any(name == "google" or name.startswith("google.") for name in sys.modules)


@pytest.mark.asyncio
async def test_local_factory_still_imports_no_google(tmp_path) -> None:
    services = await build_services(Settings(storage="local", data_dir=tmp_path))
    try:
        assert services.billing_enabled is False
        assert not any(name == "google" or name.startswith("google.cloud") for name in sys.modules)
    finally:
        await services.close()
