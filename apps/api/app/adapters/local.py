"""SQLite + filesystem adapters for STORAGE=local.

Nothing in this module imports a Google Cloud client. Secrets fall back to
the process environment when they have not been saved in the local vault.
"""

import asyncio
import json
import math
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite

from app.clock import utcnow, utcnow_iso

from app.models import (
    ChunkRecord,
    MessageRecord,
    PageRecord,
    PaperRecord,
    SearchHit,
    ThreadRecord,
    UsageEvent,
    UsageSummary,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL,
    abstract TEXT NOT NULL DEFAULT '',
    arxiv_id TEXT,
    published TEXT,
    page_count INTEGER NOT NULL DEFAULT 0,
    filename TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_papers_arxiv
    ON papers(arxiv_id) WHERE arxiv_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pages (
    paper_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    markdown TEXT NOT NULL,
    PRIMARY KEY (paper_id, page),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    embedding_json TEXT,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    chunk_id UNINDEXED,
    paper_id UNINDEXED,
    page UNINDEXED,
    tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""

# Vault names that may be satisfied by the environment when unset in SQLite.
ENV_FALLBACK = {
    "llm.api_key": "OPENAI_API_KEY",
    "llm.base_url": "OPENAI_BASE_URL",
    "llm.model": "OPENAI_MODEL",
    "llm.provider": "LLM_PROVIDER",
    "exa.api_key": "EXA_API_KEY",
    "x.bearer_token": "X_BEARER_TOKEN",
}

_PAPER_ID = re.compile(r"^p_[a-f0-9]{16,64}$")
_FTS_TOKEN = re.compile(r"[\w]{2,}", re.UNICODE)


def cosine_similarity(left: list[float], right: list[float]) -> float | None:
    """Cosine similarity, or None when the vectors cannot be compared."""

    if not left or not right or len(left) != len(right):
        return None
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right, strict=True):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return None
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


def fts_match_query(query: str) -> str | None:
    """Turn free text into a quoted OR query so user punctuation cannot break FTS."""

    tokens = _FTS_TOKEN.findall(query.lower())
    if not tokens:
        return None
    parts = []
    for token in tokens[:24]:
        safe = token.replace('"', "")
        if safe:
            parts.append(f'"{safe}"')
    if not parts:
        return None
    return " OR ".join(parts)


class LocalDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA foreign_keys=ON")
        await self.conn.executescript(SCHEMA)
        await self.commit()

    def _restrict(self) -> None:
        """Keep the data directory and the database unreadable by other users."""

        os.chmod(self.path.parent, 0o700)
        for candidate in (
            self.path,
            Path(f"{self.path}-wal"),
            Path(f"{self.path}-shm"),
        ):
            if candidate.exists():
                os.chmod(candidate, 0o600)

    async def commit(self) -> None:
        await self.db.commit()
        self._restrict()

    async def rollback(self) -> None:
        await self.db.rollback()

    async def close(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None

    @property
    def db(self) -> aiosqlite.Connection:
        if self.conn is None:
            raise RuntimeError("Local database is not connected")
        return self.conn


def _paper_from_row(row: aiosqlite.Row) -> PaperRecord:
    return PaperRecord(
        id=row["id"],
        source=row["source"],
        title=row["title"],
        authors=json.loads(row["authors_json"]),
        abstract=row["abstract"],
        arxiv_id=row["arxiv_id"],
        published=row["published"],
        page_count=row["page_count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        filename=row["filename"],
    )


class LocalStore:
    def __init__(self, database: LocalDatabase) -> None:
        self.database = database

    async def save_ingested_paper(
        self,
        paper: PaperRecord,
        pages: list[PageRecord],
        chunks: list[ChunkRecord],
    ) -> None:
        async with self.database.lock:
            conn = self.database.db
            try:
                await self._write_ingested(conn, paper, pages, chunks)
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise

    async def _write_ingested(self, conn, paper: PaperRecord, pages, chunks) -> None:
        await conn.execute(
                """
                INSERT INTO papers (
                    id, source, title, authors_json, abstract, arxiv_id,
                    published, page_count, filename, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    source=excluded.source,
                    title=excluded.title,
                    authors_json=excluded.authors_json,
                    abstract=excluded.abstract,
                    arxiv_id=excluded.arxiv_id,
                    published=excluded.published,
                    page_count=excluded.page_count,
                    filename=excluded.filename,
                    updated_at=excluded.updated_at
                """,
                (
                    paper.id,
                    paper.source,
                    paper.title,
                    json.dumps(paper.authors),
                    paper.abstract,
                    paper.arxiv_id,
                    paper.published,
                    paper.page_count,
                    paper.filename,
                    paper.created_at,
                    paper.updated_at,
                ),
            )
        await conn.execute("DELETE FROM chunks_fts WHERE paper_id = ?", (paper.id,))
        await conn.execute("DELETE FROM chunks WHERE paper_id = ?", (paper.id,))
        await conn.execute("DELETE FROM pages WHERE paper_id = ?", (paper.id,))
        for page in pages:
            await conn.execute(
                "INSERT INTO pages (paper_id, page, text, markdown) VALUES (?, ?, ?, ?)",
                (paper.id, page.page, page.text, page.markdown),
            )
        for chunk in chunks:
            embedding = json.dumps(chunk.embedding) if chunk.embedding is not None else None
            await conn.execute(
                """
                INSERT INTO chunks (id, paper_id, page, chunk_index, text, embedding_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    chunk.id,
                    paper.id,
                    chunk.page,
                    chunk.chunk_index,
                    chunk.text,
                    embedding,
                ),
            )
            await conn.execute(
                "INSERT INTO chunks_fts (text, chunk_id, paper_id, page) VALUES (?, ?, ?, ?)",
                (chunk.text, chunk.id, paper.id, chunk.page),
            )

    async def get_paper(self, paper_id: str) -> PaperRecord | None:
        cursor = await self.database.db.execute("SELECT * FROM papers WHERE id = ?", (paper_id,))
        row = await cursor.fetchone()
        return _paper_from_row(row) if row else None

    async def get_paper_by_arxiv(self, arxiv_id: str) -> PaperRecord | None:
        cursor = await self.database.db.execute(
            "SELECT * FROM papers WHERE arxiv_id = ?",
            (arxiv_id,),
        )
        row = await cursor.fetchone()
        return _paper_from_row(row) if row else None

    async def list_papers(self, limit: int = 50) -> list[PaperRecord]:
        cursor = await self.database.db.execute(
            "SELECT * FROM papers ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        rows = await cursor.fetchall()
        return [_paper_from_row(row) for row in rows]

    async def delete_paper(self, paper_id: str) -> None:
        async with self.database.lock:
            conn = self.database.db
            try:
                await conn.execute("DELETE FROM chunks_fts WHERE paper_id = ?", (paper_id,))
                await conn.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise

    async def get_pages(
        self,
        paper_id: str,
        start_page: int,
        end_page: int,
    ) -> list[PageRecord]:
        cursor = await self.database.db.execute(
            """
            SELECT paper_id, page, text, markdown FROM pages
            WHERE paper_id = ? AND page >= ? AND page <= ?
            ORDER BY page ASC
            """,
            (paper_id, start_page, end_page),
        )
        rows = await cursor.fetchall()
        return [
            PageRecord(
                paper_id=row["paper_id"],
                page=row["page"],
                text=row["text"],
                markdown=row["markdown"],
            )
            for row in rows
        ]

    async def search_chunks(
        self,
        paper_id: str,
        query: str,
        top_k: int = 5,
        query_embedding: list[float] | None = None,
    ) -> list[SearchHit]:
        top_k = max(1, min(top_k, 20))
        match = fts_match_query(query)
        lexical: dict[str, float] = {}
        if match:
            cursor = await self.database.db.execute(
                """
                SELECT chunk_id, bm25(chunks_fts) AS rank
                FROM chunks_fts
                WHERE chunks_fts MATCH ? AND paper_id = ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (match, paper_id, max(top_k * 5, 20)),
            )
            for row in await cursor.fetchall():
                # bm25() is more negative for better matches.
                lexical[row["chunk_id"]] = -float(row["rank"])

        cursor = await self.database.db.execute(
            """
            SELECT id, paper_id, page, text, embedding_json
            FROM chunks WHERE paper_id = ?
            """,
            (paper_id,),
        )
        rows = await cursor.fetchall()
        if not rows:
            return []

        max_lex = max(lexical.values()) if lexical else 1.0
        if max_lex <= 0:
            max_lex = 1.0

        hits: list[SearchHit] = []
        for row in rows:
            chunk_id = row["id"]
            lex = lexical.get(chunk_id, 0.0)
            embedding = json.loads(row["embedding_json"]) if row["embedding_json"] else None
            cosine = None
            if query_embedding and embedding:
                cosine = cosine_similarity(query_embedding, embedding)
            if lex <= 0 and cosine is None:
                continue
            lex_norm = lex / max_lex if lex > 0 else 0.0
            if query_embedding is not None and cosine is not None:
                score = (0.65 * lex_norm) + (0.35 * cosine)
            else:
                score = lex_norm if lex > 0 else 0.0
            if score <= 0 and lex <= 0:
                continue
            hits.append(
                SearchHit(
                    chunk_id=chunk_id,
                    paper_id=row["paper_id"],
                    page=row["page"],
                    text=row["text"],
                    score=score,
                    lexical_score=lex,
                    cosine=cosine,
                )
            )
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]

    async def create_thread(self, thread: ThreadRecord) -> None:
        async with self.database.lock:
            try:
                await self.database.db.execute(
                    "INSERT INTO threads (id, paper_id, title, created_at) VALUES (?, ?, ?, ?)",
                    (thread.id, thread.paper_id, thread.title, thread.created_at),
                )
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise

    async def get_thread(self, thread_id: str) -> ThreadRecord | None:
        cursor = await self.database.db.execute(
            "SELECT * FROM threads WHERE id = ?",
            (thread_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return ThreadRecord(
            id=row["id"],
            paper_id=row["paper_id"],
            title=row["title"],
            created_at=row["created_at"],
        )

    async def list_threads(self, paper_id: str) -> list[ThreadRecord]:
        cursor = await self.database.db.execute(
            "SELECT * FROM threads WHERE paper_id = ? ORDER BY created_at DESC",
            (paper_id,),
        )
        rows = await cursor.fetchall()
        return [
            ThreadRecord(
                id=row["id"],
                paper_id=row["paper_id"],
                title=row["title"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def add_message(self, message: MessageRecord) -> None:
        async with self.database.lock:
            try:
                await self.database.db.execute(
                    """
                    INSERT INTO messages (
                        id, thread_id, role, content, citations_json, tool_trace_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        message.id,
                        message.thread_id,
                        message.role,
                        message.content,
                        json.dumps(message.citations),
                        json.dumps(message.tool_trace),
                        message.created_at,
                    ),
                )
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise

    async def list_messages(self, thread_id: str) -> list[MessageRecord]:
        cursor = await self.database.db.execute(
            """
            SELECT * FROM messages
            WHERE thread_id = ?
            ORDER BY created_at ASC, rowid ASC
            """,
            (thread_id,),
        )
        rows = await cursor.fetchall()
        return [
            MessageRecord(
                id=row["id"],
                thread_id=row["thread_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
                citations=json.loads(row["citations_json"] or "[]"),
                tool_trace=json.loads(row["tool_trace_json"] or "[]"),
            )
            for row in rows
        ]

    async def cache_get(self, key: str) -> str | None:
        cursor = await self.database.db.execute(
            "SELECT value, expires_at FROM cache WHERE key = ?",
            (key,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        expires = datetime.fromisoformat(row["expires_at"])
        if expires < utcnow():
            async with self.database.lock:
                try:
                    await self.database.db.execute("DELETE FROM cache WHERE key = ?", (key,))
                    await self.database.commit()
                except Exception:
                    await self.database.rollback()
                    raise
            return None
        return row["value"]

    async def cache_put(self, key: str, value: str, ttl_seconds: int) -> None:
        expires = (utcnow() + timedelta(seconds=ttl_seconds)).replace(microsecond=0).isoformat()
        async with self.database.lock:
            try:
                await self.database.db.execute(
                    """
                    INSERT INTO cache (key, value, expires_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value=excluded.value,
                        expires_at=excluded.expires_at
                    """,
                    (key, value, expires),
                )
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise


class LocalBlobCache:
    """Filesystem PDF cache at ``./data/papers/{paper_id}/paper.pdf``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, paper_id: str) -> Path:
        if not _PAPER_ID.fullmatch(paper_id):
            raise ValueError("Invalid paper id")
        return self.root / paper_id / "paper.pdf"

    async def put_pdf(self, paper_id: str, data: bytes) -> str:
        path = self._path(paper_id)
        await asyncio.to_thread(_write_bytes, path, data)
        return str(path)

    async def get_pdf(self, paper_id: str) -> bytes | None:
        path = self._path(paper_id)
        if not path.exists():
            return None
        return await asyncio.to_thread(path.read_bytes)

    async def delete_pdf(self, paper_id: str) -> None:
        path = self._path(paper_id)
        await asyncio.to_thread(_remove_file, path)


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if path.parent.parent.exists():
        os.chmod(path.parent.parent, 0o700)
    path.write_bytes(data)
    os.chmod(path, 0o600)


def _remove_file(path: Path) -> None:
    if path.exists():
        path.unlink()
    parent = path.parent
    if parent.exists() and not any(parent.iterdir()):
        parent.rmdir()


class LocalKeyVault:
    """SQLite settings with an environment-variable fallback. Never logs values."""

    def __init__(self, database: LocalDatabase) -> None:
        self.database = database

    async def get(self, name: str) -> str | None:
        cursor = await self.database.db.execute(
            "SELECT value FROM settings WHERE key = ?",
            (name,),
        )
        row = await cursor.fetchone()
        if row is not None:
            # An explicit empty value is a cleared secret and must not fall back to the environment.
            return str(row["value"]).strip() or None
        env_name = ENV_FALLBACK.get(name)
        if not env_name:
            return None
        env_value = os.environ.get(env_name, "").strip()
        return env_value or None

    async def put(self, name: str, value: str) -> None:
        async with self.database.lock:
            try:
                await self.database.db.execute(
                    """
                    INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value=excluded.value,
                        updated_at=excluded.updated_at
                    """,
                    (name, value, utcnow_iso()),
                )
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise

    async def delete(self, name: str) -> None:
        async with self.database.lock:
            try:
                await self.database.db.execute("DELETE FROM settings WHERE key = ?", (name,))
                await self.database.commit()
            except Exception:
                await self.database.rollback()
                raise


class NoOpBillingLedger:
    """Local mode does not meter usage. The call sites stay identical to GCP."""

    enabled = False

    async def record(self, event: UsageEvent) -> None:
        return None

    async def summary(self, subject: str) -> UsageSummary:
        return UsageSummary(subject=subject, enabled=False)

    async def handle_webhook(self, body: bytes, signature: str | None) -> None:
        return None
