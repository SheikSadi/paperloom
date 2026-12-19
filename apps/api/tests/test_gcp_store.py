"""FirestoreStore, the shared GCS cache, and the usage log, against a fake backend."""

import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app.adapters.base import IngestLeaseLost
from app.adapters.gcp import (
    FirestoreStore,
    FirestoreUsageLedger,
    GcsBlobCache,
    arxiv_paper_id,
)
from app.agent.access import ManagedAccessError
from app.config import Settings
from app.factory import build_services
from app.models import ChunkRecord, PageRecord, PaperRecord, ThreadRecord, MessageRecord, UsageEvent
from app.security.identity import current_email, current_uid, lease_owner
from tests.memory_firestore import MemoryFirestore


class _StealLease(MemoryFirestore):
    """Flip the ingest lock once this worker starts writing its generation."""

    def __init__(self, generation: str, thief: str) -> None:
        super().__init__()
        self.generation = generation
        self.thief = thief

    async def set(self, path: str, data: dict, merge: bool = False) -> None:
        await super().set(path, data, merge)
        if data.get("ingest_generation") == self.generation and path.startswith("papers/"):
            paper_id = path.split("/")[1]
            lock = self.docs.get(f"papers/{paper_id}")
            if lock is not None:
                lock["lock_owner"] = self.thief


@contextmanager
def as_user(uid: str, email: str = ""):
    uid_token = current_uid.set(uid)
    email_token = current_email.set(email)
    try:
        yield
    finally:
        current_uid.reset(uid_token)
        current_email.reset(email_token)


def _paper(paper_id: str, *, source: str = "upload", arxiv_id: str | None = None) -> PaperRecord:
    return PaperRecord(
        id=paper_id,
        source=source,
        title="Attention",
        authors=["Vaswani"],
        abstract="Transformers.",
        arxiv_id=arxiv_id,
        published="2017-06-12",
        page_count=1,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-02T00:00:00+00:00",
        filename="attention.pdf",
    )


def _pages(paper_id: str) -> list[PageRecord]:
    return [PageRecord(paper_id, 1, "Self-attention replaces recurrence.", "# Attention")]


def _chunks(paper_id: str, embedding: list[float] | None = None) -> list[ChunkRecord]:
    return [
        ChunkRecord(
            id="c_chunk0000000001",
            paper_id=paper_id,
            page=1,
            chunk_index=0,
            text="Self-attention replaces recurrence.",
            embedding=embedding,
        )
    ]


@pytest.mark.asyncio
async def test_uploads_are_scoped_to_the_signed_in_user() -> None:
    store = FirestoreStore(MemoryFirestore())
    paper = _paper("p_aaaaaaaaaaaaaaaa")
    with as_user("user-a", "a@example.com"):
        await store.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))
        assert (await store.get_paper(paper.id)).title == "Attention"
        listed = await store.list_papers()
        assert [item.id for item in listed] == [paper.id]
        profile = store.backend.docs["users/user-a"]
        assert profile["plan"] == "free"
        assert profile["credit_balance_microusd"] == 0
        assert profile["profile"]["email"] == "a@example.com"
    with as_user("user-b"):
        assert await store.get_paper(paper.id) is None
        assert await store.list_papers() == []
        await store.delete_paper(paper.id)
    with as_user("user-a"):
        assert await store.get_paper(paper.id) is not None


@pytest.mark.asyncio
async def test_arxiv_papers_are_shared_and_listed_per_user() -> None:
    store = FirestoreStore(MemoryFirestore())
    paper_id = arxiv_paper_id("1706.03762")
    paper = _paper(paper_id, source="arxiv", arxiv_id="1706.03762")
    with as_user("user-a"):
        await store.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))
        assert [item.id for item in await store.list_papers()] == [paper_id]
    with as_user("user-b"):
        visible = await store.get_paper(paper_id)
        assert visible is not None
        assert await store.list_papers() == []
        await store.remember_paper(visible)
        assert [item.id for item in await store.list_papers()] == [paper_id]
        await store.delete_paper(paper_id)
        assert await store.list_papers() == []
    with as_user("user-a"):
        assert await store.get_paper(paper_id) is not None


@pytest.mark.asyncio
async def test_arxiv_lease_rejects_a_second_writer_until_it_expires() -> None:
    clock = {"now": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    store = FirestoreStore(MemoryFirestore(), clock=lambda: clock["now"])
    with as_user("user-a"):
        first, second = await _both(
            store.acquire_arxiv_lease("1706.03762", "owner-a", ttl_seconds=60),
            store.acquire_arxiv_lease("1706.03762", "owner-b", ttl_seconds=60),
        )
        states = sorted(item["state"] for item in (first, second))
        assert states == ["acquired", "busy"]
        assert first["paper_id"] == second["paper_id"] == arxiv_paper_id("1706.03762")
        other = "owner-b" if first["state"] == "acquired" else "owner-a"
        again = await store.acquire_arxiv_lease("1706.03762", other, ttl_seconds=60)
        assert again["state"] == "busy"
        clock["now"] = clock["now"] + timedelta(seconds=61)
        expired = await store.acquire_arxiv_lease("1706.03762", other, ttl_seconds=60)
        assert expired["state"] == "acquired"


async def _both(left, right):
    import asyncio

    return await asyncio.gather(left, right)


@pytest.mark.asyncio
async def test_ready_paper_skips_a_second_parse() -> None:
    store = FirestoreStore(MemoryFirestore())
    paper_id = arxiv_paper_id("1706.03762")
    paper = _paper(paper_id, source="arxiv", arxiv_id="1706.03762")
    with as_user("user-a"):
        lease = await store.acquire_arxiv_lease("1706.03762", "owner-a")
        assert lease["state"] == "acquired"
        found = await store.get_paper_by_arxiv("1706.03762")
        assert found is not None
        assert found.id == paper_id
        token = lease_owner.set("owner-a")
        try:
            await store.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))
        finally:
            lease_owner.reset(token)
        ready = await store.acquire_arxiv_lease("1706.03762", "owner-b")
        assert ready["state"] == "ready"
        pages = await store.get_pages(paper_id, 1, 1)
        assert pages[0].markdown == "# Attention"


@pytest.mark.asyncio
async def test_lost_ingest_lease_does_not_commit_or_clobber_the_successor() -> None:
    paper_id = arxiv_paper_id("1706.03762")
    backend = _StealLease("owner-a", "owner-b")
    store = FirestoreStore(backend)
    await backend.set(
        f"papers/{paper_id}/chunks/owner-b_keep",
        {
            "id": "c_keep000000000001",
            "paper_id": paper_id,
            "page": 1,
            "chunk_index": 0,
            "text": "successor text",
            "ingest_generation": "owner-b",
        },
    )
    with as_user("user-a"):
        lease = await store.acquire_arxiv_lease("1706.03762", "owner-a")
        assert lease["state"] == "acquired"
        token = lease_owner.set("owner-a")
        try:
            with pytest.raises(IngestLeaseLost):
                await store.save_ingested_paper(
                    _paper(paper_id, source="arxiv", arxiv_id="1706.03762"),
                    _pages(paper_id),
                    _chunks(paper_id),
                )
        finally:
            lease_owner.reset(token)
    paper = backend.docs[f"papers/{paper_id}"]
    assert paper.get("status") != "ready"
    assert paper.get("lock_owner") == "owner-b"
    assert paper.get("active_generation") != "owner-a"
    assert backend.docs[f"papers/{paper_id}/chunks/owner-b_keep"]["text"] == "successor text"
    assert not any(
        isinstance(data, dict) and data.get("ingest_generation") == "owner-a"
        for data in backend.docs.values()
    )


@pytest.mark.asyncio
async def test_touch_user_does_not_clear_a_key_saved_during_the_race() -> None:
    class Race(MemoryFirestore):
        async def get(self, path: str):
            data = await super().get(path)
            if path == "users/user-a" and data is None:
                await super().set(
                    path,
                    {"uid": "user-a", "plan": "free", "key_last4": "1234"},
                    merge=True,
                )
                return None
            return data

    backend = Race()
    store = FirestoreStore(backend)
    with as_user("user-a", "a@example.com"):
        await store.ensure_user()
    assert backend.docs["users/user-a"]["key_last4"] == "1234"


@pytest.mark.asyncio
async def test_free_quota_blocks_pro_and_extra_turns() -> None:
    store = FirestoreStore(MemoryFirestore())
    with as_user("user-a", "a@example.com"):
        with pytest.raises(ManagedAccessError) as pro:
            await store.consume_managed_turn(
                model="gemini-4-hydrogen",
                email="a@example.com",
                daily_limit=2,
                allowlist=set(),
            )
        assert pro.value.status_code == 403
        first = await store.consume_managed_turn(
            model="gemini-3.8-flash",
            email="a@example.com",
            daily_limit=1,
            allowlist=set(),
        )
        assert first == "gemini-3.8-flash"
        with pytest.raises(ManagedAccessError) as capped:
            await store.consume_managed_turn(
                model="gemini-3.8-flash",
                email="a@example.com",
                daily_limit=1,
                allowlist=set(),
            )
        assert capped.value.status_code == 429
        allowed = await store.consume_managed_turn(
            model="gemini-4-hydrogen",
            email="Ada@Example.com",
            daily_limit=1,
            allowlist={"ada@example.com"},
        )
        assert allowed == "gemini-4-hydrogen"
        user = store.backend.docs.setdefault("users/user-a", {"uid": "user-a"})
        user["plan"] = "pro"
        paid = await store.consume_managed_turn(
            model="gemini-4-hydrogen",
            email="someone-else@example.com",
            daily_limit=1,
            allowlist=set(),
        )
        assert paid == "gemini-4-hydrogen"


@pytest.mark.asyncio
async def test_vector_search_uses_nearest_and_falls_back_without_embeddings() -> None:
    store = FirestoreStore(MemoryFirestore())
    paper = _paper("p_bbbbbbbbbbbbbbbb")
    chunks = [
        ChunkRecord("c_near00000000001", paper.id, 1, 0, "attention heads", [1.0, 0.0]),
        ChunkRecord("c_far000000000001", paper.id, 2, 1, "cooking pasta", [0.0, 1.0]),
    ]
    with as_user("user-a"):
        await store.save_ingested_paper(
            paper,
            [
                PageRecord(paper.id, 1, "attention heads", "attention"),
                PageRecord(paper.id, 2, "cooking pasta", "cooking"),
            ],
            chunks,
        )
        nearest = await store.search_chunks(paper.id, "attention", query_embedding=[1.0, 0.0])
        assert nearest[0].chunk_id == "c_near00000000001"
        assert nearest[0].cosine == pytest.approx(1.0)

        plain = _paper("p_cccccccccccccccc")
        await store.save_ingested_paper(
            plain,
            [PageRecord(plain.id, 1, "Self-attention replaces recurrence.", "attention")],
            _chunks(plain.id),
        )
        hits = await store.search_chunks(plain.id, "attention")
        assert hits
        assert "attention" in hits[0].text.lower()
        assert hits[0].cosine is None


@pytest.mark.asyncio
async def test_threads_and_usage_stay_under_the_user() -> None:
    backend = MemoryFirestore()
    store = FirestoreStore(backend)
    ledger = FirestoreUsageLedger(backend)
    paper = _paper("p_dddddddddddddddd")
    with as_user("user-a"):
        await store.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))
        await store.create_thread(
            ThreadRecord("t_thread0000000001", paper.id, "Read", "2026-01-01T00:00:00+00:00")
        )
        await store.add_message(
            MessageRecord(
                "m_msg0000000000001",
                "t_thread0000000001",
                "user",
                "What is attention?",
                "2026-01-01T00:00:01+00:00",
            )
        )
        await ledger.record(
            UsageEvent(subject="user-a", kind="agent_turn", model="gemini-3.8-flash", input_tokens=11, output_tokens=7)
        )
        first_id = next(path for path in backend.docs if "/usage_events/" in path)
        first_body = dict(backend.docs[first_id])
        await ledger.record(
            UsageEvent(subject="user-a", kind="agent_turn", model="gemini-3.8-flash", input_tokens=1, output_tokens=1)
        )
        assert backend.docs[first_id] == first_body
        summary = await ledger.summary("user-a")
        assert summary.events == 2
        assert summary.input_tokens == 12
        assert summary.output_tokens == 8
    with as_user("user-b"):
        assert await store.get_thread("t_thread0000000001") is None
        assert await store.list_messages("t_thread0000000001") == []
        assert (await ledger.summary("user-b")).events == 0


class _Bucket:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def blob(self, name: str) -> "_Blob":
        return _Blob(self, name)


class _Blob:
    def __init__(self, bucket: _Bucket, name: str) -> None:
        self.bucket = bucket
        self.name = name

    def upload_from_string(self, data, content_type=None) -> None:
        if isinstance(data, str):
            data = data.encode()
        self.bucket.objects[self.name] = bytes(data)

    def download_as_bytes(self) -> bytes:
        return self.bucket.objects[self.name]

    def exists(self) -> bool:
        return self.name in self.bucket.objects

    def delete(self) -> None:
        self.bucket.objects.pop(self.name, None)


@pytest.mark.asyncio
async def test_gcs_cache_stores_pdf_and_markdown_once() -> None:
    bucket = _Bucket()
    cache = GcsBlobCache("sheiksadi-dev-paperloom-papers", client=bucket)
    paper_id = "p_eeeeeeeeeeeeeeee"
    uri = await cache.put_pdf(paper_id, b"%PDF-1.4")
    await cache.put_markdown(paper_id, "# Shared\n\nOnce.")
    assert uri == f"gs://sheiksadi-dev-paperloom-papers/papers/{paper_id}/paper.pdf"
    assert bucket.objects[f"papers/{paper_id}/paper.pdf"] == b"%PDF-1.4"
    assert await cache.get_markdown(paper_id) == "# Shared\n\nOnce."
    await cache.delete_pdf(paper_id)
    assert await cache.get_pdf(paper_id) is None
    assert await cache.get_markdown(paper_id) is None
    with pytest.raises(ValueError):
        await cache.put_pdf("../etc/passwd", b"nope")


@pytest.mark.asyncio
async def test_gcp_factory_does_not_import_a_google_sdk(tmp_path) -> None:
    services = await build_services(
        Settings(
            storage="gcp",
            data_dir=tmp_path,
            gcs_bucket="sheiksadi-dev-paperloom-papers",
            kms_key="projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
            internal_auth_secret="secret",
        )
    )
    try:
        assert services.billing_enabled is True
        assert services.store.__class__.__name__ == "FirestoreStore"
        assert not any(
            name == "google" or name.startswith("google.cloud") or name.startswith("google.genai")
            for name in sys.modules
        )
    finally:
        await services.close()
