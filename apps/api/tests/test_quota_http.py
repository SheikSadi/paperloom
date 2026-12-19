"""Hosted chat and settings refuse managed Gemini before Vertex is called."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.adapters.gcp import FirestoreStore
from app.adapters.local import NoOpBillingLedger
from app.config import Settings
from app.factory import Services
from app.main import create_app
from app.models import ChunkRecord, PageRecord, PaperRecord
from app.security.identity import current_email, current_uid
from app.security.internal_auth import sign_user_token
from tests.memory_firestore import MemoryFirestore


class _Vault:
    def __init__(self, model: str) -> None:
        self.model = model

    async def get(self, name: str) -> str | None:
        values = {
            "llm.provider": "gemini",
            "llm.model": self.model,
            "llm.base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        }
        return values.get(name)

    async def put(self, name: str, value: str) -> None:
        return None

    async def delete(self, name: str) -> None:
        return None

    async def secret_origin(self, name: str) -> str:
        if name == "exa.api_key":
            return "platform"
        return "none"

    async def user_secret_hint(self, name: str) -> str | None:
        return None


class _Blobs:
    async def put_pdf(self, paper_id: str, data: bytes) -> str:
        return paper_id

    async def get_pdf(self, paper_id: str) -> bytes | None:
        return None

    async def delete_pdf(self, paper_id: str) -> None:
        return None


def _services(tmp_path, store: FirestoreStore, *, model: str, limit: int) -> Services:
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        free_daily_managed_turns=limit,
        gcs_bucket="papers",
        kms_key="projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
    )
    return Services(
        settings=settings,
        store=store,
        blobs=_Blobs(),
        vault=_Vault(model),
        billing=NoOpBillingLedger(),
        billing_enabled=False,
    )


@pytest.mark.asyncio
async def test_chat_returns_403_and_429_without_calling_vertex(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = FirestoreStore(MemoryFirestore())
    services = _services(tmp_path, store, model="gemini-4-hydrogen", limit=20)
    called = {"vertex": False}

    def forbid_vertex(*_args, **_kwargs):
        called["vertex"] = True
        raise AssertionError("Vertex was called")

    monkeypatch.setattr("app.agent.llm.managed_gemini_client", forbid_vertex)

    async def fake_build(_settings):
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)

    uid = current_uid.set("user-a")
    email = current_email.set("a@example.com")
    try:
        paper = PaperRecord(
            id="p_aaaaaaaaaaaaaaaa",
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
        await store.save_ingested_paper(
            paper,
            [PageRecord(paper.id, 1, "hello", "hello")],
            [ChunkRecord("c_chunk0000000001", paper.id, 1, 0, "hello")],
        )
    finally:
        current_uid.reset(uid)
        current_email.reset(email)

    app = create_app(services.settings)
    token = sign_user_token("test-secret", "user-a", "a@example.com")
    headers = {"X-PaperLoom-User-Token": token}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            pro = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": "p_aaaaaaaaaaaaaaaa", "message": "Explain the page."},
            )
            assert pro.status_code == 403
            assert "gemini-4-hydrogen" in pro.json()["detail"]

            services.vault.model = "gemini-3.8-flash"
            services.settings.free_daily_managed_turns = 0
            capped = await client.post(
                "/api/agent/chat",
                headers=headers,
                json={"paper_id": "p_aaaaaaaaaaaaaaaa", "message": "Explain the page."},
            )
            assert capped.status_code == 429

            smoke = await client.post(
                "/api/settings/smoke-test",
                headers=headers,
                json={"provider": "gemini", "model": "gemini-3.8-flash"},
            )
            assert smoke.status_code == 429
            view = await client.get("/api/settings", headers=headers)
            body = view.json()
            assert body["has_exa_api_key"] is True
            assert body["exa_api_key_hint"] is None
            assert "9999" not in view.text
    assert called["vertex"] is False
