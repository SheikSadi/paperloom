"""Milestone 3: QA carryovers, credit ledger, Polar webhooks, bKash/Nagad, metering."""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore, KmsEnvelopeCipher, PAID_PLANS
from app.agent.access import ManagedAccessError
from app.agent.llm import ManagedGeminiClient, ManagedGeminiProvider
from app.agent.router import ChatIn, chat
from app.billing.errors import BillingError, InsufficientCredits
from app.billing.ledger import FirestoreBillingLedger
from app.billing.metering import actual_turn_microusd, estimate_smoke_microusd, estimate_turn_microusd
from app.billing.providers.polar import (
    apply_polar_event,
    create_polar_checkout,
    polar_api_base,
    subscription_event_time,
    verify_polar_webhook,
)
from app.billing.secrets import is_configured_secret
from app.billing.catalog import load_catalog
from app.security.smoke import SmokeResult
from app.config import Settings
from app.factory import Services
from app.main import create_app
from app.models import ChunkRecord, PageRecord, PaperRecord
from app.security.identity import AuthRequired, current_email, current_uid, require_uid
from app.security.internal_auth import InternalAuthError, sign_user_token
from tests.memory_firestore import MemoryFirestore

KEK = "projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok"
CATALOG = json.dumps(
    {
        "pack_5": {
            "kind": "credits",
            "label": "$5",
            "microusd": 5_000_000,
            "product_id": "prod_pack_5",
        },
        "managed": {
            "kind": "subscription",
            "label": "Managed",
            "microusd": 0,
            "product_id": "prod_managed",
            "plan": "managed",
        },
    }
)


@contextmanager
def as_user(uid: str, email: str = ""):
    uid_token = current_uid.set(uid)
    email_token = current_email.set(email)
    try:
        yield
    finally:
        current_uid.reset(uid_token)
        current_email.reset(email_token)


def _paper(paper_id: str = "p_5555555555555555") -> PaperRecord:
    return PaperRecord(
        id=paper_id,
        source="upload",
        title="Note",
        authors=[],
        abstract="",
        arxiv_id=None,
        published=None,
        page_count=1,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        filename="note.pdf",
    )


def _sign_webhook(secret: str, body: bytes, webhook_id: str, timestamp: str) -> str:
    signed = f"{webhook_id}.{timestamp}.".encode() + body
    mac = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(mac).decode("ascii")


class _Vault:
    def __init__(self, model: str, *, provider: str = "gemini", api_key: str | None = None) -> None:
        self.model = model
        self.provider = provider
        self.api_key = api_key

    async def get(self, name: str) -> str | None:
        values = {
            "llm.provider": self.provider,
            "llm.model": self.model,
            "llm.base_url": "https://api.openai.com/v1",
            "llm.api_key": self.api_key,
        }
        return values.get(name)

    async def put(self, name: str, value: str) -> None:
        return None

    async def delete(self, name: str) -> None:
        return None


class _Blobs:
    async def put_pdf(self, paper_id: str, data: bytes) -> str:
        return paper_id

    async def get_pdf(self, paper_id: str) -> bytes | None:
        return None

    async def delete_pdf(self, paper_id: str) -> None:
        return None


class _RecordingFirestore(MemoryFirestore):
    def __init__(self) -> None:
        super().__init__()
        self.limits: list[int] = []

    async def find_nearest(self, collection, field, vector, limit):
        self.limits.append(limit)
        return await super().find_nearest(collection, field, vector, limit)


@pytest.mark.asyncio
async def test_local_summary_says_unlimited(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/billing/summary")
            assert response.status_code == 200
            body = response.json()
            assert body["mode"] == "local"
            assert body["message"] == "Self-hosted local mode — unlimited local usage"
            assert body["credit_balance_usd"] == "0.00"


def test_paid_plans_reject_status_strings_and_typos() -> None:
    assert PAID_PLANS == frozenset({"byok_pro", "managed", "pro", "paid"})
    store = FirestoreStore(MemoryFirestore())

    async def _run() -> None:
        with as_user("user-a", "a@example.com"):
            for plan in ("canceled", "past_due", "trial", "proo", "free"):
                store.backend.docs["users/user-a"] = {
                    "uid": "user-a",
                    "plan": plan,
                    "credit_balance_microusd": 0,
                }
                with pytest.raises(ManagedAccessError) as pro:
                    await store.consume_managed_turn(
                        model="gemini-4-hydrogen",
                        email="a@example.com",
                        daily_limit=1,
                        allowlist=set(),
                    )
                assert pro.value.status_code == 403
                await store.consume_managed_turn(
                    model="gemini-3.8-flash",
                    email="a@example.com",
                    daily_limit=1,
                    allowlist=set(),
                )
                with pytest.raises(ManagedAccessError) as capped:
                    await store.consume_managed_turn(
                        model="gemini-3.8-flash",
                        email="a@example.com",
                        daily_limit=1,
                        allowlist=set(),
                    )
                assert capped.value.status_code == 429
                store.backend.docs.pop(f"users/user-a/quotas/{_today(store)}", None)
            for plan in PAID_PLANS:
                store.backend.docs["users/user-a"] = {"uid": "user-a", "plan": plan, "credit_balance_microusd": 0}
                allowed = await store.consume_managed_turn(
                    model="gemini-4-hydrogen",
                    email="a@example.com",
                    daily_limit=1,
                    allowlist=set(),
                )
                assert allowed == "gemini-4-hydrogen"

    asyncio.run(_run())


def _today(store: FirestoreStore) -> str:
    from datetime import timezone

    return store.clock().astimezone(timezone.utc).date().isoformat()


def test_unwrap_rejects_a_foreign_kek() -> None:
    cipher = KmsEnvelopeCipher(KEK)

    def boom() -> None:
        raise AssertionError("kms")

    cipher._client_sync = boom  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="foreign"):
        cipher._unwrap_sync(b"wrapped", "projects/other/locations/us-central1/keyRings/x/cryptoKeys/evil")
    with pytest.raises(ValueError, match="foreign"):
        cipher._unwrap_sync(b"wrapped", KEK + "-evil")
    with pytest.raises(ValueError, match="foreign"):
        cipher._unwrap_sync(b"wrapped", KEK + "/cryptoKeyVersions/1/extra")
    with pytest.raises(ValueError, match="foreign"):
        cipher._unwrap_sync(b"wrapped", KEK + "/cryptoKeyVersions/../byok")
    with pytest.raises(AssertionError, match="kms"):
        cipher._unwrap_sync(b"wrapped", KEK)
    with pytest.raises(AssertionError, match="kms"):
        cipher._unwrap_sync(b"wrapped", KEK + "/cryptoKeyVersions/7")
    with pytest.raises(AssertionError, match="kms"):
        cipher._unwrap_sync(b"wrapped", None)


def test_dot_uids_are_rejected() -> None:
    from app.security.internal_auth import API_AUDIENCE, ISSUER, _b64, _signing_input

    for uid in (".", ".."):
        with pytest.raises(InternalAuthError):
            sign_user_token("test-secret", uid, "ada@example.com", now=1_000)
        payload = {
            "aud": API_AUDIENCE,
            "email": "ada@example.com",
            "exp": 1300,
            "iat": 1000,
            "iss": ISSUER,
            "sub": uid,
        }
        signing = _signing_input(payload)
        signature = hmac.new(b"test-secret", signing.encode("ascii"), hashlib.sha256).digest()
        forged = f"{signing}.{_b64(signature)}"
        with pytest.raises(InternalAuthError):
            from app.security.internal_auth import verify_user_token

            verify_user_token("test-secret", forged, now=1000)
        token = current_uid.set(uid)
        try:
            with pytest.raises(AuthRequired):
                require_uid()
        finally:
            current_uid.reset(token)


@pytest.mark.asyncio
async def test_vector_search_overfetches_before_the_generation_filter() -> None:
    backend = _RecordingFirestore()
    store = FirestoreStore(backend)
    paper = _paper()
    with as_user("user-a"):
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "zzzzzzzz", "zzzzzzzz")],
            [
                ChunkRecord("c_sem000000000001", paper.id, 1, 0, "zzzzzzzz", [0.8, 0.6]),
                ChunkRecord("c_lex000000000001", paper.id, 1, 1, "attention mechanism", [0.6, 0.8]),
            ],
        )
        backend.docs[f"papers/{paper.id}/chunks/stale_a"] = {
            "id": "c_stale0000000001",
            "paper_id": paper.id,
            "page": 9,
            "text": "attention",
            "embedding": [1.0, 0.0],
            "ingest_generation": "stale-gen",
        }
        hits = await store.search_chunks(paper.id, "attention", top_k=1, query_embedding=[1.0, 0.0])
    assert backend.limits == [max(1 * 3, 1 + 10)]
    assert hits[0].chunk_id == "c_sem000000000001"
    assert all(hit.chunk_id != "c_stale0000000001" for hit in hits)


def _ledger(balance: int = 0, plan: str = "free") -> tuple[MemoryFirestore, FirestoreBillingLedger]:
    backend = MemoryFirestore()
    backend.docs["users/user-a"] = {
        "uid": "user-a",
        "plan": plan,
        "credit_balance_microusd": balance,
    }
    return backend, FirestoreBillingLedger(backend, daily_limit=20)


@pytest.mark.asyncio
async def test_reserve_credits_cannot_go_negative_under_contention() -> None:
    _backend, ledger = _ledger(1_000)
    results = await asyncio.gather(
        *[ledger.reserve_credits("user-a", 300, f"r_race{index:012d}", "turn") for index in range(10)],
        return_exceptions=True,
    )
    successes = [item for item in results if not isinstance(item, Exception)]
    failures = [item for item in results if isinstance(item, InsufficientCredits)]
    assert len(successes) == 3
    assert len(failures) == 7
    assert _backend.docs["users/user-a"]["credit_balance_microusd"] == 100


@pytest.mark.asyncio
async def test_reconcile_release_and_grant_are_idempotent() -> None:
    backend, ledger = _ledger(500)
    await ledger.reserve_credits("user-a", 200, "r_once0000000001", "turn")
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == 300
    first = await ledger.reconcile_reservation(
        "user-a",
        "r_once0000000001",
        80,
        {"kind": "agent_turn", "model": "gemini-3.8-flash", "input_tokens": 10, "output_tokens": 4},
    )
    assert first["idempotent"] is False
    assert first["charged_microusd"] == 80
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == 420
    again = await ledger.reconcile_reservation("user-a", "r_once0000000001", 10, {"input_tokens": 1})
    assert again["idempotent"] is True
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == 420
    usage = [key for key in backend.docs if "/usage_events/" in key]
    ledger_rows = [key for key in backend.docs if "/credit_ledger/" in key]
    assert len(usage) == 1
    assert len(ledger_rows) == 1

    await ledger.reserve_credits("user-a", 50, "r_rel000000000001", "turn")
    balance = backend.docs["users/user-a"]["credit_balance_microusd"]
    released = await ledger.release_reservation("user-a", "r_rel000000000001", "provider_error")
    assert released["status"] == "released"
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == balance + 50
    second = await ledger.release_reservation("user-a", "r_rel000000000001", "provider_error")
    assert second["idempotent"] is True
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == balance + 50

    granted = await ledger.grant_credits("user-a", 5_000_000, "polar-order-order_12345678", "polar", "order_12345678")
    replay = await ledger.grant_credits("user-a", 5_000_000, "polar-order-order_12345678", "polar", "order_12345678")
    assert granted["idempotent"] is False
    assert replay["idempotent"] is True
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == balance + 50 + 5_000_000


@pytest.mark.asyncio
async def test_reconcile_charges_extra_only_up_to_the_balance() -> None:
    backend, ledger = _ledger(100)
    await ledger.reserve_credits("user-a", 80, "r_extra0000000001", "turn")
    settled = await ledger.reconcile_reservation("user-a", "r_extra0000000001", 200, {"model": "gemini-4-hydrogen"})
    assert settled["charged_microusd"] == 100
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == 0


def test_naive_iso_modified_at_is_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    """modified_at / updated_at without an offset are UTC, not server local time."""

    previous = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        naive = "2026-01-02T03:04:05"
        expected = int(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc).timestamp())
        local = int(datetime.fromisoformat(naive).timestamp())
        assert local != expected
        assert subscription_event_time({"modified_at": naive}, None) == expected
        assert subscription_event_time({"updated_at": naive}, None) == expected
        assert subscription_event_time({"modified_at": "2026-01-02T03:04:05Z"}, None) == expected
        assert subscription_event_time({"updated_at": "2026-01-02T03:04:05+00:00"}, None) == expected
    finally:
        if previous is None:
            monkeypatch.delenv("TZ", raising=False)
        else:
            monkeypatch.setenv("TZ", previous)
        time.tzset()


def test_settings_accept_gcp_project_id_and_kms_key_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    monkeypatch.delenv("KMS_KEY", raising=False)
    monkeypatch.setenv("GCP_PROJECT_ID", "alias-project")
    monkeypatch.setenv("KMS_KEY_RESOURCE", "projects/alias-project/locations/us-central1/keyRings/paperloom/cryptoKeys/byok")
    settings = Settings(_env_file=None)
    assert settings.gcp_project == "alias-project"
    assert settings.kms_key.endswith("/byok")

    monkeypatch.setenv("GCP_PROJECT", "primary-project")
    monkeypatch.setenv("KMS_KEY", "projects/primary-project/locations/us-central1/keyRings/paperloom/cryptoKeys/byok")
    primary = Settings(_env_file=None)
    assert primary.gcp_project == "primary-project"
    assert primary.kms_key.startswith("projects/primary-project/")


def test_polar_signature_rejects_bad_stale_and_empty_secrets() -> None:
    body = b'{"type":"order.paid","data":{"id":"order_12345678"}}'
    secret = "test-webhook-secret"
    signature = _sign_webhook(secret, body, "msg_12345678", "1700000000")
    headers = {
        "webhook-id": "msg_12345678",
        "webhook-timestamp": "1700000000",
        "webhook-signature": signature,
    }
    event = verify_polar_webhook(body, headers, secret, now=1_700_000_100)
    assert event["type"] == "order.paid"
    with pytest.raises(Exception) as bad:
        verify_polar_webhook(body, {**headers, "webhook-signature": "v1,AAAA"}, secret, now=1_700_000_100)
    assert bad.value.status_code == 401
    with pytest.raises(Exception) as stale:
        verify_polar_webhook(body, headers, secret, now=1_700_000_000 + 301)
    assert stale.value.status_code == 403
    with pytest.raises(Exception) as missing:
        verify_polar_webhook(body, headers, "", now=1_700_000_100)
    assert missing.value.status_code == 503

    key = b"0123456789abcdef"
    whsec = "whsec_" + base64.b64encode(key).decode("ascii")
    signed = b"msg_whsec01.1700000000." + body
    mac = hmac.new(key, signed, hashlib.sha256).digest()
    wh_headers = {
        "webhook-id": "msg_whsec01",
        "webhook-timestamp": "1700000000",
        "webhook-signature": "v1," + base64.b64encode(mac).decode("ascii"),
    }
    assert verify_polar_webhook(body, wh_headers, whsec, now=1_700_000_000)["type"] == "order.paid"


@pytest.mark.asyncio
async def test_polar_webhook_replay_does_not_double_credit(tmp_path) -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend)
    settings = Settings(
        storage="local",
        data_dir=tmp_path,
        polar_webhook_secret="test-webhook-secret",
        polar_product_map_json=CATALOG,
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=ledger,
        billing_enabled=True,
    )

    async def fake_build(_settings: Settings) -> Services:
        return services

    body = json.dumps(
        {
            "type": "order.paid",
            "data": {
                "id": "order_12345678",
                "product_id": "prod_pack_5",
                "metadata": {"uid": "user-a"},
            },
        }
    ).encode()
    signature = _sign_webhook("test-webhook-secret", body, "msg_orderpaid01", "1700000000")
    headers = {
        "webhook-id": "msg_orderpaid01",
        "webhook-timestamp": "1700000000",
        "webhook-signature": signature,
        "content-type": "application/json",
    }

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("app.main.build_services", fake_build)
    monkeypatch.setattr("app.billing.providers.polar.time.time", lambda: 1_700_000_000)
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                empty = await client.post("/api/billing/webhooks/polar", content=b"{}")
                assert empty.status_code == 401
                unset = Settings(storage="local", data_dir=tmp_path, polar_webhook_secret="")
                services.settings = unset
                closed = await client.post("/api/billing/webhooks/polar", content=body, headers=headers)
                assert closed.status_code == 503
                services.settings = settings
                first = await client.post("/api/billing/webhooks/polar", content=body, headers=headers)
                assert first.status_code == 200
                assert first.json()["applied"] is True
                replay_headers = dict(headers)
                replay_headers["webhook-id"] = "msg_orderpaid02"
                replay_headers["webhook-signature"] = _sign_webhook(
                    "test-webhook-secret", body, "msg_orderpaid02", "1700000000"
                )
                second = await client.post("/api/billing/webhooks/polar", content=body, headers=replay_headers)
                assert second.status_code == 200
                assert backend.docs["users/user-a"]["credit_balance_microusd"] == 5_000_000

                active = json.dumps(
                    {
                        "type": "subscription.active",
                        "data": {
                            "id": "sub_12345678",
                            "status": "active",
                            "product_id": "prod_managed",
                            "metadata": {"uid": "user-a"},
                            "customer_id": "cus_1",
                            "current_period_end": "2026-02-01T00:00:00Z",
                        },
                    }
                ).encode()
                active_headers = {
                    "webhook-id": "msg_subactive1",
                    "webhook-timestamp": "1700000000",
                    "webhook-signature": _sign_webhook("test-webhook-secret", active, "msg_subactive1", "1700000000"),
                }
                turned_on = await client.post("/api/billing/webhooks/polar", content=active, headers=active_headers)
                assert turned_on.status_code == 200
                assert backend.docs["users/user-a"]["plan"] == "managed"
                canceled = json.dumps(
                    {
                        "type": "subscription.canceled",
                        "data": {
                            "id": "sub_12345678",
                            "status": "canceled",
                            "product_id": "prod_managed",
                            "metadata": {"uid": "user-a"},
                        },
                    }
                ).encode()
                cancel_headers = {
                    "webhook-id": "msg_subcancel1",
                    "webhook-timestamp": "1700000000",
                    "webhook-signature": _sign_webhook("test-webhook-secret", canceled, "msg_subcancel1", "1700000000"),
                }
                turned_off = await client.post("/api/billing/webhooks/polar", content=canceled, headers=cancel_headers)
                assert turned_off.status_code == 200
                assert backend.docs["users/user-a"]["plan"] == "free"
                assert backend.docs["users/user-a"]["subscription_status"] == "canceled"
                replayed = await client.post("/api/billing/webhooks/polar", content=active, headers=active_headers)
                assert replayed.status_code == 200
                assert backend.docs["users/user-a"]["plan"] == "free"
    finally:
        monkeypatch.undo()


def test_polar_checkout_uses_the_server_catalog_and_allowlisted_host() -> None:
    assert polar_api_base("https://api.polar.sh") == "https://api.polar.sh"
    with pytest.raises(Exception):
        polar_api_base("https://evil.example/v1")
    with pytest.raises(Exception):
        polar_api_base("http://127.0.0.1")

    class FakeResponse:
        status_code = 200

        def json(self) -> dict[str, str]:
            return {"url": "https://buy.polar.sh/checkout/abc"}

    class FakeClient:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        async def post(self, url, headers=None, json=None):
            self.calls.append((url, headers, json))
            return FakeResponse()

        async def aclose(self) -> None:
            return None

    from app.billing.catalog import load_catalog

    client = FakeClient()
    item = load_catalog(CATALOG).get("pack_5")
    assert item is not None

    async def _run() -> str:
        return await create_polar_checkout(
            access_token="polar_test_token",
            api_base="https://api.polar.sh",
            item=item,
            uid="user-a",
            success_url="https://research.ai4pbd.com/settings#billing",
            client=client,
        )

    url = asyncio.run(_run())
    assert url == "https://buy.polar.sh/checkout/abc"
    _posted, headers, payload = client.calls[0]
    assert headers["Authorization"] == "Bearer polar_test_token"
    assert payload["products"] == ["prod_pack_5"]
    assert "amount" not in payload
    assert payload["metadata"]["uid"] == "user-a"


@pytest.mark.asyncio
async def test_bd_topup_is_admin_only_and_idempotent(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        admin_emails="admin@example.com",
        gcs_bucket="papers",
        kms_key=KEK,
        bdt_per_usd=120,
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=ledger,
        billing_enabled=True,
    )

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    user = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    stranger = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-b", "b@example.com")}
    admin = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "admin-user", "admin@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            denied_summary = await client.get("/api/billing/summary")
            assert denied_summary.status_code == 401
            bad_amount = await client.post(
                "/api/billing/bd-topup",
                headers=user,
                json={"provider": "bkash", "amount_bdt": 10, "trx_id": "TRX123456", "sender": "01700000000"},
            )
            assert bad_amount.status_code == 400
            created = await client.post(
                "/api/billing/bd-topup",
                headers=user,
                json={"provider": "nagad", "amount_bdt": 120, "trx_id": "NAGAD1234", "sender": "01800000000"},
            )
            assert created.status_code == 200
            request_id = created.json()["id"]
            forbidden = await client.post(
                "/api/billing/admin/approve-topup",
                headers=stranger,
                json={"uid": "user-a", "request_id": request_id},
            )
            assert forbidden.status_code == 403
            approved = await client.post(
                "/api/billing/admin/approve-topup",
                headers=admin,
                json={"uid": "user-a", "request_id": request_id},
            )
            assert approved.status_code == 200
            assert approved.json()["idempotent"] is False
            balance = backend.docs["users/user-a"]["credit_balance_microusd"]
            assert balance == created.json()["amount_microusd"]
            again = await client.post(
                "/api/billing/admin/approve-topup",
                headers=admin,
                json={"uid": "user-a", "request_id": request_id},
            )
            assert again.status_code == 200
            assert again.json()["idempotent"] is True
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == balance


class _SDK:
    def __init__(self, *, blow: bool, calls: dict[str, int], input_tokens: int, output_tokens: int) -> None:
        self.blow = blow
        self.calls = calls
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.aio = SimpleNamespace(models=self)

    async def generate_content(self, **_kwargs):
        self.calls["vertex"] += 1
        if self.blow:
            raise RuntimeError("vertex down")
        return SimpleNamespace(
            text="See [p. 1].",
            function_calls=[],
            usage_metadata=SimpleNamespace(
                prompt_token_count=self.input_tokens,
                candidates_token_count=self.output_tokens,
            ),
        )


def _install_gemini(monkeypatch: pytest.MonkeyPatch, calls: dict[str, int], *, blow: bool = False) -> None:
    def factory(settings, model, **_kwargs):
        provider = ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="us-central1",
            model=model,
            client=_SDK(blow=blow, calls=calls, input_tokens=120, output_tokens=30),
            max_output_tokens=settings.gemini_max_output_tokens,
        )
        return ManagedGeminiClient(provider)

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", factory)


@pytest.mark.asyncio
async def test_chat_meters_free_quota_credits_and_refunds(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=5)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        free_daily_managed_turns=5,
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
        gemini_max_output_tokens=16,
        web_search_microusd=0,
        x_search_microusd=0,
    )
    vault = _Vault("gemini-3.8-flash")
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=vault,
        billing=ledger,
        billing_enabled=True,
    )
    calls = {"vertex": 0}
    _install_gemini(monkeypatch, calls)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = _paper("p_6666666666666666")
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "hello", "hello")],
            [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
        )
    backend.docs["users/user-a"]["credit_balance_microusd"] = 0
    backend.docs["users/user-a"]["plan"] = "free"
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            free = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "What is on the page?"},
            )
            assert free.status_code == 200
            assert "See [p. 1]." in free.text
            assert calls["vertex"] == 1
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == 0
            assert not any("/credit_reservations/" in key for key in backend.docs)
            day = next(key for key in backend.docs if "/quotas/" in key)
            assert backend.docs[day]["turns"] == 1

            vault.model = "gemini-4-hydrogen"
            blocked = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Use pro."},
            )
            assert blocked.status_code == 403
            assert calls["vertex"] == 1

            estimate = estimate_turn_microusd(
                "gemini-4-hydrogen",
                max_output_tokens=16,
                margin_pct=0,
            )
            backend.docs["users/user-a"]["credit_balance_microusd"] = 1
            poor = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Use pro with one micro-dollar."},
            )
            assert poor.status_code == 402
            assert "credits" in poor.json()["detail"].lower()
            assert calls["vertex"] == 1
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == 1

            backend.docs["users/user-a"]["credit_balance_microusd"] = estimate
            paid = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Use pro with credits."},
            )
            assert paid.status_code == 200
            assert calls["vertex"] == 2
            cost = actual_turn_microusd(
                services,
                model="gemini-4-hydrogen",
                input_tokens=120,
                output_tokens=30,
                web_calls=0,
                x_calls=0,
            )
            assert cost > 0
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == estimate - cost
            reservations = [key for key in backend.docs if "/credit_reservations/" in key]
            assert reservations
            assert backend.docs[reservations[-1]]["status"] == "settled"

            _install_gemini(monkeypatch, calls, blow=True)
            before = backend.docs["users/user-a"]["credit_balance_microusd"]
            backend.docs["users/user-a"]["credit_balance_microusd"] = before + estimate
            start = backend.docs["users/user-a"]["credit_balance_microusd"]
            failed = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "This provider call fails."},
            )
            assert failed.status_code == 200
            assert "The model request failed." in failed.text
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == start
            released = [data for key, data in backend.docs.items() if key.endswith and "/credit_reservations/" in key]
            assert any(item.get("status") == "released" for item in released)

            vault.provider = "openai"
            vault.api_key = "sk-testsecretvalue12"
            vault.model = "gpt-test"

            class Closable:
                async def close(self) -> None:
                    return None

            async def fake_openai(_base: str, _key: str, **_kwargs) -> Closable:
                return Closable()

            monkeypatch.setattr("app.agent.router.build_openai_client", fake_openai)
            byok = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Use my own key."},
            )
            assert byok.status_code == 200
            assert byok.status_code != 402


def test_replace_me_is_not_a_configured_secret() -> None:
    assert is_configured_secret(None) is False
    assert is_configured_secret("") is False
    assert is_configured_secret("  replace-me  ") is False
    assert is_configured_secret("Replace-Me") is False
    assert is_configured_secret("whsec_real") is True
    catalog = load_catalog("Replace-Me")
    assert catalog.get("pack_5") is not None
    assert catalog.get("pack_5").product_id == ""


def test_replace_me_webhook_and_checkout_fail_closed() -> None:
    body = b'{"type":"order.paid","data":{"id":"order_12345678"}}'
    headers = {
        "webhook-id": "msg_12345678",
        "webhook-timestamp": "1700000000",
        "webhook-signature": "v1,AAAA",
    }
    with pytest.raises(Exception) as webhook:
        verify_polar_webhook(body, headers, "replace-me", now=1_700_000_000)
    assert webhook.value.status_code == 503
    with pytest.raises(Exception) as spaced:
        verify_polar_webhook(body, headers, "  Replace-Me ", now=1_700_000_000)
    assert spaced.value.status_code == 503

    class FakeClient:
        def __init__(self) -> None:
            self.called = False

        async def post(self, *args, **kwargs):
            self.called = True
            raise AssertionError("checkout must not call Polar")

        async def aclose(self) -> None:
            return None

    from app.billing.catalog import CatalogItem

    client = FakeClient()
    item = CatalogItem("pack_5", "credits", "$5", 5_000_000, "prod_pack_5", "free")

    async def _run() -> None:
        with pytest.raises(BillingError) as checkout:
            await create_polar_checkout(
                access_token="replace-me",
                api_base="https://api.polar.sh",
                item=item,
                uid="user-a",
                success_url="https://research.ai4pbd.com/settings#billing",
                client=client,
            )
        assert checkout.value.status_code == 503

    asyncio.run(_run())
    assert client.called is False


@pytest.mark.asyncio
async def test_out_of_order_subscription_webhooks_keep_the_newer_state() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend)
    catalog = load_catalog(CATALOG)
    data = {
        "id": "sub_12345678",
        "product_id": "prod_managed",
        "metadata": {"uid": "user-a"},
        "customer_id": "cus_1",
    }
    active = await apply_polar_event(
        ledger,
        {
            "type": "subscription.active",
            "data": {**data, "status": "active"},
            "_webhook_id": "msg_subactive1",
            "_webhook_timestamp": 2_000,
        },
        catalog,
    )
    assert active["applied"] is True
    assert backend.docs["users/user-a"]["plan"] == "managed"
    assert backend.docs["users/user-a"]["subscription_updated_at"] == 2_000
    stale = await apply_polar_event(
        ledger,
        {
            "type": "subscription.canceled",
            "data": {**data, "status": "canceled"},
            "_webhook_id": "msg_subcancel0",
            "_webhook_timestamp": 1_000,
        },
        catalog,
    )
    assert stale["applied"] is False
    assert backend.docs["users/user-a"]["plan"] == "managed"
    assert backend.docs["users/user-a"]["subscription_updated_at"] == 2_000
    fresh = await apply_polar_event(
        ledger,
        {
            "type": "subscription.canceled",
            "data": {**data, "status": "canceled"},
            "_webhook_id": "msg_subcancel2",
            "_webhook_timestamp": 3_000,
        },
        catalog,
    )
    assert fresh["applied"] is True
    assert backend.docs["users/user-a"]["plan"] == "free"
    assert backend.docs["users/user-a"]["subscription_status"] == "canceled"
    assert backend.docs["users/user-a"]["subscription_updated_at"] == 3_000


@pytest.mark.asyncio
async def test_trx_id_uniqueness_is_case_insensitive(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        admin_emails="admin@example.com",
        gcs_bucket="papers",
        kms_key=KEK,
        bdt_per_usd=120,
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=ledger,
        billing_enabled=True,
    )

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            first = await client.post(
                "/api/billing/bd-topup",
                headers=headers,
                json={"provider": "bkash", "amount_bdt": 120, "trx_id": "ab12cd34ef", "sender": ""},
            )
            assert first.status_code == 200
            second = await client.post(
                "/api/billing/bd-topup",
                headers=headers,
                json={"provider": "bkash", "amount_bdt": 120, "trx_id": "AB12CD34EF", "sender": ""},
            )
            assert second.status_code == 409
    stored = [data for key, data in backend.docs.items() if "/topup_requests/" in key]
    assert stored[0]["trx_id"] == "AB12CD34EF"


@pytest.mark.asyncio
async def test_gemini_allowlist_cannot_approve_topups(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        allowed_gemini_emails="ada@example.com",
        admin_emails="",
        gcs_bucket="papers",
        kms_key=KEK,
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
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "ada", "ada@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            denied = await client.post(
                "/api/billing/admin/approve-topup",
                headers=headers,
                json={"uid": "user-a", "request_id": "tu_0123456789abcdef"},
            )
            assert denied.status_code == 403


@pytest.mark.asyncio
async def test_credit_smoke_test_is_metered(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    backend.docs["users/user-a"] = {"uid": "user-a", "plan": "pro", "credit_balance_microusd": 1}
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
    )
    calls = {"smoke": 0}
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-4-hydrogen"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    async def fake_smoke(_settings, model):
        calls["smoke"] += 1
        return SmokeResult(ok=True, method="gemini", detail="ok", input_tokens=10, output_tokens=2)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.agent.llm.smoke_managed_gemini", fake_smoke)
    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            poor = await client.post(
                "/api/settings/smoke-test",
                headers=headers,
                json={"provider": "gemini", "model": "gemini-4-hydrogen"},
            )
            assert poor.status_code == 402
            assert calls["smoke"] == 0
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == 1
            estimate = estimate_smoke_microusd("gemini-4-hydrogen", margin_pct=0)
            backend.docs["users/user-a"]["credit_balance_microusd"] = estimate
            ok = await client.post(
                "/api/settings/smoke-test",
                headers=headers,
                json={"provider": "gemini", "model": "gemini-4-hydrogen"},
            )
            assert ok.status_code == 200
            assert ok.json()["ok"] is True
            assert calls["smoke"] == 1
            cost = actual_turn_microusd(
                services,
                model="gemini-4-hydrogen",
                input_tokens=10,
                output_tokens=2,
                web_calls=0,
                x_calls=0,
            )
            assert backend.docs["users/user-a"]["credit_balance_microusd"] == estimate - cost


class _FlipVault(_Vault):
    def __init__(self) -> None:
        super().__init__("gpt-test", provider="openai", api_key="sk-testsecretvalue12")
        self.provider_reads = 0
        self.model_reads = 0

    async def get(self, name: str) -> str | None:
        if name == "llm.provider":
            self.provider_reads += 1
            return "openai" if self.provider_reads == 1 else "gemini"
        if name == "llm.model":
            self.model_reads += 1
            return "gpt-test" if self.model_reads == 1 else "gemini-4-hydrogen"
        return await super().get(name)


class _OpenAIChunks:
    def __init__(self) -> None:
        self.model = ""

    async def create(self, **kwargs):
        self.model = kwargs.get("model")

        async def generate():
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="ok", tool_calls=None))],
                usage=None,
            )

        return generate()


@pytest.mark.asyncio
async def test_mid_request_provider_flip_cannot_skip_gemini_checks(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        free_daily_managed_turns=0,
    )
    vault = _FlipVault()
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=vault,
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )
    gemini = {"calls": 0}
    completions = _OpenAIChunks()

    def forbid_gemini(*_args, **_kwargs):
        gemini["calls"] += 1
        raise AssertionError("managed Gemini was called without a quota check")

    async def fake_openai(_base: str, _key: str, **_kwargs):
        class Client:
            def __init__(self) -> None:
                self.chat = SimpleNamespace(completions=completions)

            async def close(self) -> None:
                return None

        return Client()

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", forbid_gemini)
    monkeypatch.setattr("app.agent.router.build_openai_client", fake_openai)
    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = _paper("p_7777777777777777")
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "hello", "hello")],
            [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
        )
    backend.docs["users/user-a"]["plan"] = "free"
    backend.docs["users/user-a"]["credit_balance_microusd"] = 0
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Stay on the saved provider."},
            )
    assert response.status_code == 200
    assert gemini["calls"] == 0
    assert completions.model == "gpt-test"
    assert vault.provider_reads == 1
    assert vault.model_reads == 1
    assert "ok" in response.text


class _TwoStep:
    def __init__(self) -> None:
        self.n = 0
        self.aio = SimpleNamespace(models=self)

    async def generate_content(self, **_kwargs):
        self.n += 1
        if self.n == 1:
            return SimpleNamespace(
                text="",
                function_calls=[{"name": "search_paper", "args": {"query": "hello"}}],
                usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=20),
            )
        raise RuntimeError("step 2 failed")


@pytest.mark.asyncio
async def test_step_two_error_reconciles_step_one_tokens(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
        gemini_max_output_tokens=16,
        web_search_microusd=0,
        x_search_microusd=0,
    )
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    def factory(_settings, model):
        provider = ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="us-central1",
            model=model,
            client=_TwoStep(),
            max_output_tokens=16,
        )
        return ManagedGeminiClient(provider)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", factory)
    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = _paper("p_8888888888888888")
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "hello", "hello")],
            [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
        )
    estimate = estimate_turn_microusd("gemini-3.8-flash", max_output_tokens=16, margin_pct=0)
    backend.docs["users/user-a"]["plan"] = "pro"
    backend.docs["users/user-a"]["credit_balance_microusd"] = estimate
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Search then fail."},
            )
    assert response.status_code == 200
    assert "The model request failed." in response.text
    cost = actual_turn_microusd(
        services,
        model="gemini-3.8-flash",
        input_tokens=100,
        output_tokens=20,
        web_calls=0,
        x_calls=0,
    )
    assert cost > 0
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == estimate - cost
    reservations = [data for key, data in backend.docs.items() if "/credit_reservations/" in key]
    assert reservations[-1]["status"] == "settled"


class _OneToken:
    def __init__(self) -> None:
        self.aio = SimpleNamespace(models=self)

    async def generate_content(self, **_kwargs):
        return SimpleNamespace(
            text="Hello",
            function_calls=[],
            usage_metadata=SimpleNamespace(prompt_token_count=80, candidates_token_count=15),
        )


@pytest.mark.asyncio
async def test_sse_disconnect_reconciles_consumed_tokens(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
        gemini_max_output_tokens=16,
        web_search_microusd=0,
        x_search_microusd=0,
    )
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=_Vault("gemini-3.8-flash"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    def factory(_settings, model):
        provider = ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="us-central1",
            model=model,
            client=_OneToken(),
            max_output_tokens=16,
        )
        return ManagedGeminiClient(provider)

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", factory)
    with as_user("user-a", "a@example.com"):
        paper = _paper("p_9999999999999999")
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "hello", "hello")],
            [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
        )
        estimate = estimate_turn_microusd("gemini-3.8-flash", max_output_tokens=16, margin_pct=0)
        backend.docs["users/user-a"]["plan"] = "pro"
        backend.docs["users/user-a"]["credit_balance_microusd"] = estimate
        response = await chat(ChatIn(paper_id=paper.id, message="Stream then disconnect."), services)
        gen = response.body_iterator
        saw_token = False
        while True:
            frame = await gen.__anext__()
            text = frame.decode() if isinstance(frame, bytes) else str(frame)
            if text.startswith("event: token"):
                saw_token = True
                break
        assert saw_token
        await gen.aclose()
    cost = actual_turn_microusd(
        services,
        model="gemini-3.8-flash",
        input_tokens=80,
        output_tokens=15,
        web_calls=0,
        x_calls=0,
    )
    assert cost > 0
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == estimate - cost
    reservations = [data for key, data in backend.docs.items() if "/credit_reservations/" in key]
    assert reservations[-1]["status"] == "settled"


@pytest.mark.asyncio
async def test_equal_timestamp_does_not_revive_a_canceled_subscription() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend)
    catalog = load_catalog(CATALOG)
    data = {
        "id": "sub_12345678",
        "product_id": "prod_managed",
        "metadata": {"uid": "user-a"},
        "customer_id": "cus_1",
    }
    canceled = await apply_polar_event(
        ledger,
        {
            "type": "subscription.canceled",
            "data": {**data, "status": "canceled", "modified_at": 5_000},
            "_webhook_id": "msg_cancel_eq01",
            "_webhook_timestamp": 100,
        },
        catalog,
    )
    assert canceled["applied"] is True
    assert backend.docs["users/user-a"]["plan"] == "free"
    assert backend.docs["users/user-a"]["subscription_status"] == "canceled"
    assert backend.docs["users/user-a"]["subscription_updated_at"] == 5_000
    revived = await apply_polar_event(
        ledger,
        {
            "type": "subscription.active",
            "data": {**data, "status": "active", "updated_at": 5_000},
            "_webhook_id": "msg_active_eq01",
            "_webhook_timestamp": 9_000,
        },
        catalog,
    )
    assert revived["applied"] is False
    assert backend.docs["users/user-a"]["plan"] == "free"
    assert backend.docs["users/user-a"]["subscription_status"] == "canceled"
    older = await apply_polar_event(
        ledger,
        {
            "type": "subscription.active",
            "data": {**data, "status": "active", "modified_at": 1_000},
            "_webhook_id": "msg_active_old1",
            "_webhook_timestamp": 8_000,
        },
        catalog,
    )
    assert older["applied"] is False
    assert backend.docs["users/user-a"]["subscription_updated_at"] == 5_000


@pytest.mark.asyncio
async def test_cancelled_smoke_releases_the_reservation(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    estimate = estimate_smoke_microusd("gemini-4-hydrogen", margin_pct=0)
    backend.docs["users/user-a"] = {"uid": "user-a", "plan": "pro", "credit_balance_microusd": estimate}
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
    )
    services = Services(
        settings=settings,
        store=FirestoreStore(backend),
        blobs=_Blobs(),
        vault=_Vault("gemini-4-hydrogen"),
        billing=FirestoreBillingLedger(backend),
        billing_enabled=True,
    )

    async def cancelled(_settings, _model):
        raise asyncio.CancelledError()

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.agent.llm.smoke_managed_gemini", cancelled)
    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            with pytest.raises(BaseException):
                await client.post(
                    "/api/settings/smoke-test",
                    headers=headers,
                    json={"provider": "gemini", "model": "gemini-4-hydrogen"},
                )
    assert backend.docs["users/user-a"]["credit_balance_microusd"] == estimate
    reservations = [data for key, data in backend.docs.items() if "/credit_reservations/" in key]
    assert reservations
    assert reservations[-1]["status"] == "released"
