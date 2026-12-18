import stat
from pathlib import Path

import pytest

from app.adapters.local import (
    LocalBlobCache,
    LocalDatabase,
    LocalKeyVault,
    LocalStore,
    cosine_similarity,
)
from app.models import ChunkRecord, MessageRecord, PageRecord, PaperRecord, ThreadRecord


def _paper(paper_id: str = "p_abc123abc123abcd") -> PaperRecord:
    return PaperRecord(
        id=paper_id,
        source="upload",
        title="Attention Is All You Need",
        authors=["Vaswani"],
        abstract="A transformer paper.",
        arxiv_id="1706.03762",
        published="2017-06-12T00:00:00Z",
        page_count=2,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        filename="attention.pdf",
    )


def _pages(paper_id: str) -> list[PageRecord]:
    return [
        PageRecord(paper_id, 1, "Transformers replace recurrence with self-attention.", "# Attention"),
        PageRecord(paper_id, 2, "A recipe for tomato soup belongs in a different document.", "Soup"),
    ]


def _chunks(paper_id: str) -> list[ChunkRecord]:
    return [
        ChunkRecord(
            id="c_attention0000001",
            paper_id=paper_id,
            page=1,
            chunk_index=0,
            text="Transformers replace recurrence with self-attention.",
            embedding=[1.0, 0.0],
        ),
        ChunkRecord(
            id="c_soup00000000001",
            paper_id=paper_id,
            page=2,
            chunk_index=1,
            text="A recipe for tomato soup belongs in a different document.",
            embedding=[0.0, 1.0],
        ),
    ]


@pytest.fixture
async def store(tmp_path):
    database = LocalDatabase(tmp_path / "paperloom.db")
    await database.connect()
    try:
        yield LocalStore(database), LocalKeyVault(database)
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_sqlite_crud_and_bm25_search(store) -> None:
    papers, vault = store
    paper = _paper()
    await papers.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))

    loaded = await papers.get_paper(paper.id)
    assert loaded is not None
    assert loaded.title == paper.title
    assert loaded.authors == ["Vaswani"]
    by_arxiv = await papers.get_paper_by_arxiv("1706.03762")
    assert by_arxiv is not None and by_arxiv.id == paper.id
    listed = await papers.list_papers()
    assert [item.id for item in listed] == [paper.id]

    pages = await papers.get_pages(paper.id, 1, 1)
    assert pages[0].markdown == "# Attention"

    hits = await papers.search_chunks(paper.id, "self-attention", top_k=2)
    assert hits
    assert hits[0].page == 1
    assert "self-attention" in hits[0].text
    assert hits[0].lexical_score > 0

    cosine_hits = await papers.search_chunks(
        paper.id,
        "zzzz-not-in-the-paper",
        top_k=1,
        query_embedding=[0.0, 1.0],
    )
    assert cosine_hits[0].page == 2
    assert cosine_hits[0].cosine is not None
    assert cosine_hits[0].cosine > 0.9

    thread = ThreadRecord(
        id="t_thread0000000001",
        paper_id=paper.id,
        title="What is attention?",
        created_at="2026-01-02T00:00:00+00:00",
    )
    await papers.create_thread(thread)
    await papers.add_message(
        MessageRecord(
            id="m_user000000000001",
            thread_id=thread.id,
            role="user",
            content="Explain attention.",
            created_at="2026-01-02T00:00:01+00:00",
        )
    )
    await papers.add_message(
        MessageRecord(
            id="m_asst000000000001",
            thread_id=thread.id,
            role="assistant",
            content="It replaces recurrence [p. 1].",
            created_at="2026-01-02T00:00:02+00:00",
            citations=[1],
            tool_trace=[{"tool": "search_paper", "status": "done"}],
        )
    )
    messages = await papers.list_messages(thread.id)
    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[1].citations == [1]
    assert messages[1].tool_trace[0]["tool"] == "search_paper"

    await vault.put("llm.model", "gpt-4o-mini")
    assert await vault.get("llm.model") == "gpt-4o-mini"
    await vault.delete("llm.model")
    assert await vault.get("llm.model") is None

    await papers.cache_put("x:demo", '{"tweets": []}', ttl_seconds=-1)
    assert await papers.cache_get("x:demo") is None
    await papers.cache_put("x:demo", '{"tweets": [1]}', ttl_seconds=3600)
    assert await papers.cache_get("x:demo") == '{"tweets": [1]}'

    await papers.delete_paper(paper.id)
    assert await papers.get_paper(paper.id) is None
    assert await papers.search_chunks(paper.id, "attention") == []


@pytest.mark.asyncio
async def test_vault_falls_back_to_environment(store, monkeypatch: pytest.MonkeyPatch) -> None:
    _papers, vault = store
    monkeypatch.setenv("EXA_API_KEY", "exa-from-env")
    assert await vault.get("exa.api_key") == "exa-from-env"
    await vault.put("exa.api_key", "exa-from-db")
    assert await vault.get("exa.api_key") == "exa-from-db"
    await vault.put("exa.api_key", "")
    assert await vault.get("exa.api_key") is None
    await vault.delete("exa.api_key")
    assert await vault.get("exa.api_key") == "exa-from-env"


@pytest.mark.asyncio
async def test_database_files_are_private(tmp_path) -> None:
    database = LocalDatabase(tmp_path / "paperloom.db")
    await database.connect()
    try:
        assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
        assert stat.S_IMODE(database.path.stat().st_mode) == 0o600
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_failed_ingest_rolls_back(store) -> None:
    papers, _vault = store
    paper = _paper()
    await papers.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))
    duplicate = _chunks(paper.id)
    duplicate.append(duplicate[0])
    renamed = _paper()
    renamed.title = "Should not stick"
    with pytest.raises(Exception):
        await papers.save_ingested_paper(renamed, _pages(paper.id), duplicate)
    loaded = await papers.get_paper(paper.id)
    assert loaded is not None
    assert loaded.title == "Attention Is All You Need"
    await papers.save_ingested_paper(paper, _pages(paper.id), _chunks(paper.id))


@pytest.mark.asyncio
async def test_blob_cache_roundtrip(tmp_path) -> None:
    cache = LocalBlobCache(tmp_path / "papers")
    paper_id = "p_abc123abc123abcd"
    path = await cache.put_pdf(paper_id, b"%PDF-1.4 sample")
    assert path.endswith(f"{paper_id}/paper.pdf")
    assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
    assert await cache.get_pdf(paper_id) == b"%PDF-1.4 sample"
    await cache.delete_pdf(paper_id)
    assert await cache.get_pdf(paper_id) is None
    with pytest.raises(ValueError):
        await cache.get_pdf("../etc/passwd")


def test_cosine_similarity_rejects_mismatched_vectors() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0], [1.0, 0.0]) is None
