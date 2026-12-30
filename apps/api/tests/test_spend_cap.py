"""Managed Vertex spend is capped at $1.00 and hard-blocked at 90%."""

import json

import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore
from app.agent.llm import ManagedGeminiClient, ManagedGeminiProvider
from app.billing.ledger import FirestoreBillingLedger
from app.billing.spend_cap import (
    block_microusd,
    cap_microusd,
    snapshot_for_settings,
)
from app.config import Settings
from app.factory import Services
from app.main import create_app
from app.models import ChunkRecord, PageRecord, PaperRecord
from app.security.internal_auth import sign_user_token
from tests.memory_firestore import MemoryFirestore
from tests.test_milestone3 import KEK, _Blobs, _SDK, _Vault, as_user


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        free_daily_managed_turns=20,
        gcs_bucket="papers",
        kms_key=KEK,
        managed_margin_pct=0,
        gemini_max_output_tokens=16,
        web_search_microusd=0,
        x_search_microusd=0,
        managed_ai_spend_cap_usd=1.00,
        managed_ai_spend_block_ratio=0.90,
    )
    values.update(overrides)
    return Settings(**values)


def _install_gemini(monkeypatch: pytest.MonkeyPatch, calls: dict[str, int]) -> None:
    def factory(settings, model, **_kwargs):
        provider = ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model=model,
            client=_SDK(blow=False, calls=calls, input_tokens=120, output_tokens=30),
            max_output_tokens=settings.gemini_max_output_tokens,
        )
        return ManagedGeminiClient(provider)

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", factory)


async def _seed_paper(store: FirestoreStore, paper_id: str) -> PaperRecord:
    paper = PaperRecord(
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
    await store.save_ingested_paper(
        paper,
        [PageRecord(paper.id, 1, "hello", "hello")],
        [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
    )
    return paper


def test_default_cap_is_one_dollar_blocked_at_ninety_cents() -> None:
    settings = Settings()
    assert settings.managed_ai_spend_cap_usd == 1.00
    assert settings.managed_ai_spend_block_ratio == 0.90
    assert cap_microusd(settings) == 1_000_000
    assert block_microusd(settings) == 900_000
    under = snapshot_for_settings(
        settings,
        {
            "user_spent_microusd": 899_999,
            "user_reserved_microusd": 0,
            "global_spent_microusd": 899_999,
            "global_reserved_microusd": 0,
        },
    )
    blocked = snapshot_for_settings(
        settings,
        {
            "user_spent_microusd": 900_000,
            "user_reserved_microusd": 0,
            "global_spent_microusd": 100,
            "global_reserved_microusd": 0,
        },
    )
    assert under["managed_spend_blocked"] is False
    assert blocked["managed_spend_blocked"] is True
    assert blocked["managed_spend_scope"] == "user"


@pytest.mark.asyncio
async def test_zero_spend_managed_chat_is_allowed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A $0.00 managed turn must reserve a hold. Invalid Firestore paths used to 503 here."""

    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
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
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa0")
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "What is on the page?"},
            )
            assert response.status_code == 200
            assert calls["vertex"] == 1
            holds = [path for path in backend.docs if path.startswith("platform/managed_spend/holds/")]
            assert holds
            assert all(backend.docs[path]["status"] == "settled" for path in holds)
            assert int(backend.docs["platform/managed_spend"]["spent_microusd"]) > 0
            assert int(backend.docs["platform/managed_spend"].get("reserved_microusd") or 0) == 0


@pytest.mark.asyncio
async def test_spend_under_ninety_percent_is_allowed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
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
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa1")
    backend.docs["users/user-a"]["managed_spend_microusd"] = 100_000
    backend.docs["platform/managed_spend"] = {"spent_microusd": 100_000, "reserved_microusd": 0}
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "What is on the page?"},
            )
            assert response.status_code == 200
            assert calls["vertex"] == 1
            assert backend.docs["users/user-a"]["managed_spend_microusd"] > 100_000
            assert backend.docs["platform/managed_spend"]["spent_microusd"] > 100_000
            assert backend.docs["platform/managed_spend"]["spent_microusd"] <= 1_000_000


@pytest.mark.asyncio
async def test_user_and_global_caps_hard_block_managed_gemini(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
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
        paper_a = await _seed_paper(store, "p_aaaaaaaaaaaaaaa2")
    with as_user("user-b"):
        paper_b = await _seed_paper(store, "p_bbbbbbbbbbbbbbb2")
    backend.docs["users/user-a"]["managed_spend_microusd"] = 900_000
    backend.docs["platform/managed_spend"] = {"spent_microusd": 900_000, "reserved_microusd": 0}

    app = create_app(settings)
    headers_a = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    headers_b = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-b", "b@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            blocked_user = await client.post(
                "/api/agent/chat",
                headers=headers_a,
                json={"paper_id": paper_a.id, "message": "Still managed?"},
            )
            assert blocked_user.status_code == 402
            detail = blocked_user.json()["detail"]
            assert detail["code"] == "managed_ai_credit_limit"
            assert "own API key" in detail["message"]
            assert calls["vertex"] == 0

            blocked_global = await client.post(
                "/api/agent/chat",
                headers=headers_b,
                json={"paper_id": paper_b.id, "message": "Second account"},
            )
            assert blocked_global.status_code == 402
            assert blocked_global.json()["detail"]["scope"] == "global"
            assert calls["vertex"] == 0

            smoke = await client.post(
                "/api/settings/smoke-test",
                headers=headers_a,
                json={"provider": "gemini", "model": "gemini-3.8-flash"},
            )
            assert smoke.status_code == 402
            assert calls["vertex"] == 0


@pytest.mark.asyncio
async def test_byok_still_works_after_managed_cap(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
    vault = _Vault("gpt-test", provider="openai", api_key="sk-testsecretvalue12")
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

    class Closable:
        def __init__(self) -> None:
            self.chat = None

        async def close(self) -> None:
            return None

    async def fake_openai(_base: str, _key: str, **_kwargs) -> Closable:
        return Closable()

    async def fake_react(**_kwargs):
        yield "token", {"text": "BYOK still answers."}
        yield "citations", {"pages": []}

    monkeypatch.setattr("app.agent.router.build_openai_client", fake_openai)
    monkeypatch.setattr("app.agent.router.iter_react_events", fake_react)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa3")
    backend.docs["users/user-a"]["managed_spend_microusd"] = 950_000
    backend.docs["platform/managed_spend"] = {"spent_microusd": 950_000, "reserved_microusd": 0}
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Use my key."},
            )
            assert response.status_code == 200
            assert "BYOK still answers." in response.text
            assert calls["vertex"] == 0


@pytest.mark.asyncio
async def test_unreadable_spend_state_fails_closed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path)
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

    async def boom(*_args, **_kwargs):
        raise RuntimeError("firestore unavailable")

    monkeypatch.setattr(ledger, "reserve_managed_spend", boom)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa4")
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Hello"},
            )
            assert response.status_code == 503
            assert response.json()["detail"]["code"] == "managed_ai_spend_unavailable"
            assert calls["vertex"] == 0


@pytest.mark.asyncio
async def test_local_storage_is_not_blocked_by_the_gcp_cap(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.factory import build_services

    settings = Settings(storage="local", data_dir=tmp_path)
    services = await build_services(settings)
    paper = PaperRecord(
        id="p_localcap00000001",
        source="upload",
        title="Note",
        authors=[],
        abstract="",
        arxiv_id=None,
        published=None,
        page_count=1,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    await services.store.save_ingested_paper(
        paper,
        [PageRecord(paper.id, 1, "hello", "hello")],
        [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
    )
    await services.vault.put("llm.base_url", "http://127.0.0.1:11434/v1")
    await services.vault.put("llm.model", "llama3.2")

    async def fake_react(**_kwargs):
        yield "token", {"text": "Local Ollama answers."}
        yield "citations", {"pages": []}

    class Closable:
        async def close(self) -> None:
            return None

    async def fake_openai(base_url: str, api_key: str, **kwargs):
        assert "11434" in base_url
        assert api_key == "ollama"
        assert kwargs.get("allow_local") is True
        return Closable()

    monkeypatch.setattr("app.agent.router.iter_react_events", fake_react)
    monkeypatch.setattr("app.agent.router.build_openai_client", fake_openai)

    async def fake_build(_settings: Settings):
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper.id, "message": "Hello"},
            )
            assert response.status_code == 200
            assert "Local Ollama answers." in response.text
    await services.close()


def test_cap_payload_is_json_serializable() -> None:
    settings = Settings()
    snap = snapshot_for_settings(settings, None)
    json.dumps(snap)


def test_hold_covers_thinking_tokens_and_tool_fees() -> None:
    from app.billing.spend_cap import estimate_managed_hold_microusd

    settings = Settings(
        managed_margin_pct=25,
        gemini_max_output_tokens=4096,
        web_search_microusd=5_000,
        x_search_microusd=10_000,
    )
    flash = estimate_managed_hold_microusd(settings, "gemini-3.8-flash")
    hydrogen = estimate_managed_hold_microusd(settings, "gemini-4-hydrogen")
    assert flash > 0
    assert hydrogen >= flash
    assert hydrogen <= 900_000
    bare = estimate_managed_hold_microusd(
        Settings(managed_margin_pct=25, gemini_max_output_tokens=4096, web_search_microusd=0, x_search_microusd=0),
        "gemini-4-hydrogen",
    )
    assert hydrogen == bare + 6 * 5_000 + 6 * 10_000


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupt", [None, True, -100, "abc", [], {}])
async def test_corrupt_spend_counters_fail_closed_without_overwrite(corrupt: object) -> None:
    from app.billing.spend_cap import ManagedSpendUnavailable

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    original_user = {
        "managed_spend_microusd": corrupt,
        "managed_spend_reserved_microusd": 0,
    }
    original_global = {"spent_microusd": 12_000, "reserved_microusd": 0}
    backend.docs["users/user-a"] = dict(original_user)
    backend.docs["platform/managed_spend"] = dict(original_global)
    with pytest.raises(ManagedSpendUnavailable):
        await ledger.get_managed_spend("user-a")
    with pytest.raises(ManagedSpendUnavailable):
        await ledger.reserve_managed_spend(
            "user-a",
            10_000,
            "s_corruptcounter001",
            "managed_turn",
            cap_microusd=1_000_000,
            block_microusd=900_000,
        )
    assert backend.docs["users/user-a"] == original_user
    assert backend.docs["platform/managed_spend"] == original_global
    assert "platform/managed_spend/holds/s_corruptcounter001" not in backend.docs


@pytest.mark.asyncio
async def test_managed_spend_hold_lifecycle_uses_valid_firestore_paths() -> None:
    from datetime import datetime, timedelta, timezone

    from app.billing.spend_cap import ManagedSpendCapReached

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    reserved = await ledger.reserve_managed_spend(
        "user-a",
        40_000,
        "s_lifecycle0000001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    hold_path = "platform/managed_spend/holds/s_lifecycle0000001"
    assert backend.docs[hold_path]["status"] == "pending"
    listed = await backend.list_collection("platform/managed_spend/holds")
    assert [doc_id for doc_id, _data in listed] == ["s_lifecycle0000001"]

    settled = await ledger.reconcile_managed_spend("user-a", "s_lifecycle0000001", 12_000)
    assert settled["status"] == "settled"
    assert backend.docs[hold_path]["status"] == "settled"
    assert backend.docs["platform/managed_spend"]["spent_microusd"] == 12_000
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0

    reserved = await ledger.reserve_managed_spend(
        "user-a",
        20_000,
        "s_lifecycle0000002",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    released = await ledger.release_managed_spend("user-a", "s_lifecycle0000002", "cancelled")
    assert released["status"] == "released"
    assert backend.docs["platform/managed_spend/holds/s_lifecycle0000002"]["status"] == "released"
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0
    assert backend.docs["platform/managed_spend"]["spent_microusd"] == 12_000

    reserved = await ledger.reserve_managed_spend(
        "user-a",
        15_000,
        "s_lifecycle0000003",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    expired = await ledger.expire_managed_spend_hold("user-a", "s_lifecycle0000003")
    assert expired["status"] == "expired"
    assert backend.docs["platform/managed_spend/holds/s_lifecycle0000003"]["status"] == "expired"
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0

    stale = (datetime.now(timezone.utc) - timedelta(minutes=20)).replace(microsecond=0).isoformat()
    backend.docs["users/user-a"]["managed_spend_reserved_microusd"] = 25_000
    backend.docs["platform/managed_spend"]["reserved_microusd"] = 25_000
    backend.docs["platform/managed_spend/holds/s_lifecycle0000004"] = {
        "id": "s_lifecycle0000004",
        "uid": "user-a",
        "amount_microusd": 25_000,
        "status": "pending",
        "created_at": stale,
    }
    reclaimed = await ledger.reclaim_stale_managed_spend_holds()
    assert reclaimed == 1
    assert backend.docs["platform/managed_spend/holds/s_lifecycle0000004"]["status"] == "expired"
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0

    backend.docs["users/user-a"]["managed_spend_microusd"] = 900_000
    backend.docs["platform/managed_spend"]["spent_microusd"] = 900_000
    with pytest.raises(ManagedSpendCapReached) as blocked:
        await ledger.reserve_managed_spend(
            "user-a",
            10_000,
            "s_lifecycle0000005",
            "managed_turn",
            cap_microusd=1_000_000,
            block_microusd=900_000,
        )
    assert blocked.value.status_code == 402
    assert blocked.value.payload["code"] == "managed_ai_credit_limit"


@pytest.mark.asyncio
async def test_missing_spend_fields_still_start_at_zero() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    state = await ledger.get_managed_spend("user-a")
    assert state["user_spent_microusd"] == 0
    assert state["global_spent_microusd"] == 0
    reserved = await ledger.reserve_managed_spend(
        "user-a",
        10_000,
        "s_missingfields0001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"


@pytest.mark.asyncio
async def test_stale_pending_hold_is_reclaimed_and_unwedges_the_cap() -> None:
    from datetime import datetime, timedelta, timezone

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    stale = (datetime.now(timezone.utc) - timedelta(minutes=20)).replace(microsecond=0).isoformat()
    backend.docs["users/user-a"] = {
        "managed_spend_microusd": 0,
        "managed_spend_reserved_microusd": 900_000,
    }
    backend.docs["platform/managed_spend"] = {"spent_microusd": 0, "reserved_microusd": 900_000}
    backend.docs["platform/managed_spend/holds/s_stalehold0000001"] = {
        "id": "s_stalehold0000001",
        "uid": "user-a",
        "amount_microusd": 900_000,
        "status": "pending",
        "created_at": stale,
    }
    reserved = await ledger.reserve_managed_spend(
        "user-a",
        50_000,
        "s_freshhold0000001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    assert backend.docs["platform/managed_spend/holds/s_stalehold0000001"]["status"] == "expired"
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 50_000


@pytest.mark.asyncio
async def test_late_settlement_after_stale_reclaim_records_actual_cost() -> None:
    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    reserved = await ledger.reserve_managed_spend(
        "user-a",
        80_000,
        "s_latesettle000001",
        "managed_turn",
        cap_microusd=1_000_000,
        block_microusd=900_000,
    )
    assert reserved["status"] == "pending"
    expired = await ledger.expire_managed_spend_hold("user-a", "s_latesettle000001")
    assert expired["status"] == "expired"
    assert backend.docs["users/user-a"]["managed_spend_reserved_microusd"] == 0
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0
    assert backend.docs["users/user-a"].get("managed_spend_microusd", 0) == 0

    settled = await ledger.reconcile_managed_spend("user-a", "s_latesettle000001", 12_345)
    assert settled["status"] == "settled"
    assert settled["idempotent"] is False
    assert backend.docs["users/user-a"]["managed_spend_microusd"] == 12_345
    assert backend.docs["platform/managed_spend"]["spent_microusd"] == 12_345
    assert backend.docs["users/user-a"]["managed_spend_reserved_microusd"] == 0
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0
    assert backend.docs["platform/managed_spend/holds/s_latesettle000001"]["status"] == "settled"

    again = await ledger.reconcile_managed_spend("user-a", "s_latesettle000001", 99_999)
    assert again["status"] == "settled"
    assert again["idempotent"] is True
    assert backend.docs["users/user-a"]["managed_spend_microusd"] == 12_345
    assert backend.docs["platform/managed_spend"]["spent_microusd"] == 12_345
    assert backend.docs["platform/managed_spend"]["reserved_microusd"] == 0


@pytest.mark.asyncio
async def test_twenty_concurrent_flash_holds_cannot_pass_the_block_threshold() -> None:
    import asyncio

    from app.billing.spend_cap import ManagedSpendCapReached, estimate_managed_hold_microusd

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = Settings(managed_margin_pct=0, gemini_max_output_tokens=4096, web_search_microusd=0, x_search_microusd=0)
    hold = estimate_managed_hold_microusd(settings, "gemini-3.8-flash")
    assert hold < 900_000

    async def one(index: int):
        try:
            await ledger.reserve_managed_spend(
                "user-a",
                hold,
                f"s_flashhold{index:07d}",
                "managed_turn",
                cap_microusd=1_000_000,
                block_microusd=900_000,
            )
            return "ok"
        except ManagedSpendCapReached:
            return "blocked"

    results = await asyncio.gather(*[one(index) for index in range(20)])
    accepted = results.count("ok")
    reserved = int(backend.docs.get("platform/managed_spend", {}).get("reserved_microusd") or 0)
    assert accepted == results.count("ok")
    assert accepted < 20
    assert reserved <= 900_000
    assert reserved + hold > 900_000 or accepted == 0


@pytest.mark.asyncio
async def test_eighty_five_cents_plus_five_concurrent_users_are_blocked() -> None:
    import asyncio

    from app.billing.spend_cap import ManagedSpendCapReached, estimate_managed_hold_microusd

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = Settings(managed_margin_pct=0, gemini_max_output_tokens=4096, web_search_microusd=0, x_search_microusd=0)
    hold = estimate_managed_hold_microusd(settings, "gemini-3.8-flash")
    backend.docs["platform/managed_spend"] = {"spent_microusd": 850_000, "reserved_microusd": 0}

    async def one(index: int):
        uid = f"user-{index}"
        backend.docs[f"users/{uid}"] = {"managed_spend_microusd": 0, "managed_spend_reserved_microusd": 0}
        try:
            await ledger.reserve_managed_spend(
                uid,
                hold,
                f"s_userhold{index:07d}",
                "managed_turn",
                cap_microusd=1_000_000,
                block_microusd=900_000,
            )
            return "ok"
        except ManagedSpendCapReached:
            return "blocked"

    results = await asyncio.gather(*[one(index) for index in range(5)])
    assert results == ["blocked"] * 5
    assert int(backend.docs["platform/managed_spend"]["spent_microusd"]) == 850_000
    assert int(backend.docs["platform/managed_spend"].get("reserved_microusd") or 0) == 0


@pytest.mark.asyncio
async def test_eighty_nine_cents_plus_one_flash_turn_is_blocked(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path, gemini_max_output_tokens=4096)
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
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa5")
    backend.docs["users/user-a"]["managed_spend_microusd"] = 890_000
    backend.docs["platform/managed_spend"] = {"spent_microusd": 890_000, "reserved_microusd": 0}
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    day_before = [key for key in backend.docs if "/quotas/" in key]
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "One more turn"},
            )
            assert response.status_code == 402
            assert response.json()["detail"]["code"] == "managed_ai_credit_limit"
            assert calls["vertex"] == 0
    day_after = [key for key in backend.docs if "/quotas/" in key]
    assert day_after == day_before
    assert backend.docs["platform/managed_spend"]["spent_microusd"] == 890_000


@pytest.mark.asyncio
async def test_sequential_hydrogen_turns_stop_at_or_under_ninety_cents(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path, gemini_max_output_tokens=4096, managed_margin_pct=0)
    vault = _Vault("gemini-4-hydrogen")
    services = Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=vault,
        billing=ledger,
        billing_enabled=True,
    )
    calls = {"vertex": 0}

    class _HeavySDK:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(models=self)

        async def generate_content(self, **_kwargs):
            calls["vertex"] += 1
            return SimpleNamespace(
                text="See [p. 1].",
                function_calls=[],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=20_000,
                    candidates_token_count=20_000,
                    thoughts_token_count=10_000,
                ),
            )

    def factory(given, model):
        provider = ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model=model,
            client=_HeavySDK(),
            max_output_tokens=given.gemini_max_output_tokens,
        )
        return ManagedGeminiClient(provider)

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", factory)

    async def fake_build(_settings: Settings) -> Services:
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    with as_user("user-a"):
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa6")
    backend.docs["users/user-a"]["plan"] = "managed"
    backend.docs["users/user-a"]["credit_balance_microusd"] = 50_000_000
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    statuses: list[int] = []
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for _ in range(8):
                response = await client.post(
                    "/api/agent/chat",
                    headers=headers,
                    json={"paper_id": paper.id, "message": "Hydrogen turn"},
                )
                statuses.append(response.status_code)
                if response.status_code == 402:
                    break
    assert statuses == [200] * 8
    assert 402 not in statuses
    assert calls["vertex"] == 8
    assert int(backend.docs["platform/managed_spend"].get("spent_microusd") or 0) == 0
    assert int(backend.docs["platform/managed_spend"].get("paid_spent_microusd") or 0) > 900_000
    assert int(backend.docs["users/user-a"].get("managed_spend_microusd") or 0) == 0
    assert int(backend.docs["users/user-a"]["credit_balance_microusd"]) < 50_000_000


def test_flash_hold_and_settlement_keep_the_call_time_price() -> None:
    from datetime import datetime, timezone

    from app.billing.metering import actual_turn_microusd, prices_from_settings, turn_priced_at
    from app.billing.spend_cap import estimate_managed_hold_microusd

    settings = Settings(managed_margin_pct=0, gemini_max_output_tokens=4096, web_search_microusd=0, x_search_microusd=0)
    before = datetime(2026, 12, 31, 23, 59, 0, tzinfo=timezone.utc)
    after = datetime(2027, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    token = turn_priced_at.set(before)
    try:
        hold = estimate_managed_hold_microusd(settings, "gemini-3.8-flash")
        settled = actual_turn_microusd(
            type("S", (), {"settings": settings})(),
            model="gemini-3.8-flash",
            input_tokens=1000,
            output_tokens=1000,
            web_calls=0,
            x_calls=0,
        )
    finally:
        turn_priced_at.reset(token)
    intro = prices_from_settings(settings, at=before)
    standard = prices_from_settings(settings, at=after)
    assert intro["gemini-3.8-flash"] == (750_000, 3_750_000)
    assert standard["gemini-3.8-flash"] == (1_500_000, 7_500_000)
    from app.billing.spend_cap import turn_hold_microusd

    assert hold == turn_hold_microusd(
        settings, "gemini-3.8-flash", steps=6, max_output_tokens=4096, prices=intro
    )
    token = turn_priced_at.set(before)
    try:
        again = actual_turn_microusd(
            type("S", (), {"settings": settings})(),
            model="gemini-3.8-flash",
            input_tokens=1000,
            output_tokens=1000,
            web_calls=0,
            x_calls=0,
        )
    finally:
        turn_priced_at.reset(token)
    assert again == settled
    assert again < token_cost_after(settings, after)


def token_cost_after(settings, when):
    from app.billing.metering import prices_from_settings, token_cost_microusd

    return token_cost_microusd(
        "gemini-3.8-flash",
        1000,
        1000,
        margin_pct=0,
        prices=prices_from_settings(settings, at=when),
    )


def test_free_turn_budget_clamps_and_refuses_below_the_minimum() -> None:
    from app.billing.spend_cap import (
        MIN_TURN_OUTPUT_TOKENS,
        fit_turn_to_budget,
        turn_hold_microusd,
    )

    settings = Settings(
        managed_margin_pct=25,
        gemini_max_output_tokens=4096,
        web_search_microusd=5_000,
        x_search_microusd=10_000,
    )
    full = turn_hold_microusd(settings, "gemini-3.8-flash", steps=6, max_output_tokens=4096)
    fresh = fit_turn_to_budget(settings, "gemini-3.8-flash", 900_000)
    assert fresh is not None
    assert fresh[0] == 6
    assert fresh[1] == 4096
    assert fresh[2] == full
    assert fresh[2] <= 900_000
    clamped = fit_turn_to_budget(settings, "gemini-3.8-flash", full - 1)
    assert clamped is not None
    assert clamped[2] <= full - 1
    assert clamped[0] < 6 or clamped[1] < 4096
    minimum = turn_hold_microusd(
        settings,
        "gemini-3.8-flash",
        steps=1,
        max_output_tokens=MIN_TURN_OUTPUT_TOKENS,
    )
    assert fit_turn_to_budget(settings, "gemini-3.8-flash", minimum) is not None
    assert fit_turn_to_budget(settings, "gemini-3.8-flash", minimum - 1) is None


@pytest.mark.asyncio
async def test_concurrent_clamped_holds_cannot_pass_the_block() -> None:
    import asyncio

    from app.billing.spend_cap import fit_turn_to_budget

    backend = MemoryFirestore()
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = Settings(managed_margin_pct=0, gemini_max_output_tokens=4096, web_search_microusd=0, x_search_microusd=0)
    fitted = fit_turn_to_budget(settings, "gemini-3.8-flash", 900_000)
    assert fitted is not None
    hold = fitted[2]

    async def one(index: int):
        try:
            await ledger.reserve_managed_spend(
                "user-a",
                hold,
                f"s_clamp{index:08d}",
                "managed_turn",
                cap_microusd=1_000_000,
                block_microusd=900_000,
            )
            return "ok"
        except Exception:
            return "blocked"

    results = await asyncio.gather(*[one(index) for index in range(8)])
    reserved = int(backend.docs.get("platform/managed_spend", {}).get("reserved_microusd") or 0)
    assert reserved <= 900_000
    accepted = [index for index, result in enumerate(results) if result == "ok"]
    assert accepted
    await ledger.reconcile_managed_spend("user-a", f"s_clamp{accepted[0]:08d}", hold + 50_000)
    spent = int(backend.docs.get("platform/managed_spend", {}).get("spent_microusd") or 0)
    assert spent <= hold


@pytest.mark.asyncio
async def test_free_chat_hold_follows_remaining_budget(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.billing.spend_cap import MIN_TURN_OUTPUT_TOKENS, fit_turn_to_budget, turn_hold_microusd

    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path, gemini_max_output_tokens=4096, managed_margin_pct=25)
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
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa7")
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    full = turn_hold_microusd(settings, "gemini-3.8-flash", steps=6, max_output_tokens=4096)
    minimum = turn_hold_microusd(
        settings, "gemini-3.8-flash", steps=1, max_output_tokens=MIN_TURN_OUTPUT_TOKENS
    )

    async def chat():
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                return await client.post(
                    "/api/agent/chat",
                    headers=headers,
                    json={"paper_id": paper.id, "message": "Budget turn"},
                )

    fresh = await chat()
    assert fresh.status_code == 200
    holds = [doc for path, doc in backend.docs.items() if path.startswith("platform/managed_spend/holds/")]
    assert holds[-1]["amount_microusd"] == full
    assert full <= 900_000

    spent_near = 900_000 - (full // 2)
    backend.docs["users/user-a"]["managed_spend_microusd"] = spent_near
    backend.docs["users/user-a"]["managed_spend_reserved_microusd"] = 0
    backend.docs["platform/managed_spend"] = {"spent_microusd": spent_near, "reserved_microusd": 0}
    remaining = 900_000 - spent_near
    fitted = fit_turn_to_budget(settings, "gemini-3.8-flash", remaining)
    assert fitted is not None and fitted[2] < full
    near = await chat()
    assert near.status_code == 200
    holds = [doc for path, doc in backend.docs.items() if path.startswith("platform/managed_spend/holds/")]
    clamped = [doc for doc in holds if doc.get("amount_microusd") == fitted[2]]
    assert clamped
    assert int(backend.docs["platform/managed_spend"]["spent_microusd"]) <= 900_000

    backend.docs["users/user-a"]["managed_spend_microusd"] = 900_000 - (minimum - 1)
    backend.docs["platform/managed_spend"] = {
        "spent_microusd": 900_000 - (minimum - 1),
        "reserved_microusd": 0,
    }
    before = calls["vertex"]
    refused = await chat()
    assert refused.status_code == 402
    assert calls["vertex"] == before


@pytest.mark.asyncio
async def test_in_flight_hold_returns_busy_instead_of_the_limit(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.billing.spend_cap import MIN_TURN_OUTPUT_TOKENS, turn_hold_microusd

    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path, gemini_max_output_tokens=4096, managed_margin_pct=25)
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
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa8")
    minimum = turn_hold_microusd(
        settings, "gemini-3.8-flash", steps=1, max_output_tokens=MIN_TURN_OUTPUT_TOKENS
    )
    reserved = 900_000 - (minimum - 1)
    backend.docs["users/user-a"]["managed_spend_microusd"] = 0
    backend.docs["users/user-a"]["managed_spend_reserved_microusd"] = reserved
    backend.docs["platform/managed_spend"] = {"spent_microusd": 0, "reserved_microusd": reserved}
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": paper.id, "message": "Busy turn"},
            )
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "managed_ai_spend_busy"
    assert "Retry in a moment" in response.json()["detail"]["message"]
    assert calls["vertex"] == 0


@pytest.mark.asyncio
async def test_hold_stores_the_call_time_price_for_settlement(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timezone

    from app.billing.metering import turn_priced_at

    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreBillingLedger(backend, daily_limit=20)
    settings = _settings(tmp_path, gemini_max_output_tokens=16, managed_margin_pct=0)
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
    monkeypatch.setattr(
        "app.billing.spend_cap.utcnow",
        lambda: datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc),
    )
    with as_user("user-a"):
        paper = await _seed_paper(store, "p_aaaaaaaaaaaaaaa9")
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    token = turn_priced_at.set(None)
    try:
        async with app.router.lifespan_context(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post(
                    "/api/agent/chat",
                    headers=headers,
                    json={"paper_id": paper.id, "message": "Price turn"},
                )
    finally:
        turn_priced_at.reset(token)
    assert response.status_code == 200
    holds = [doc for path, doc in backend.docs.items() if path.startswith("platform/managed_spend/holds/")]
    assert holds
    assert holds[0]["price_input_microusd"] == 750_000
    assert holds[0]["price_output_microusd"] == 3_750_000
    spent = int(backend.docs["users/user-a"]["managed_spend_microusd"])
    from app.billing.metering import token_cost_microusd

    assert spent == token_cost_microusd(
        "gemini-3.8-flash",
        120,
        30,
        margin_pct=0,
        prices={"gemini-3.8-flash": (750_000, 3_750_000)},
    )
