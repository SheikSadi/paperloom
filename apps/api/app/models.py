"""Shared records passed across the adapter boundary."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class PaperRecord:
    id: str
    source: str
    title: str
    authors: list[str]
    abstract: str
    arxiv_id: str | None
    published: str | None
    page_count: int
    created_at: str
    updated_at: str
    filename: str | None = None


@dataclass(slots=True)
class PageRecord:
    paper_id: str
    page: int
    text: str
    markdown: str


@dataclass(slots=True)
class ChunkRecord:
    id: str
    paper_id: str
    page: int
    chunk_index: int
    text: str
    embedding: list[float] | None = None


@dataclass(slots=True)
class SearchHit:
    chunk_id: str
    paper_id: str
    page: int
    text: str
    score: float
    lexical_score: float
    cosine: float | None = None


@dataclass(slots=True)
class ThreadRecord:
    id: str
    paper_id: str
    title: str
    created_at: str


@dataclass(slots=True)
class MessageRecord:
    id: str
    thread_id: str
    role: str
    content: str
    created_at: str
    citations: list[int] = field(default_factory=list)
    tool_trace: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class MemoryRecord:
    """Per-user Markdown memory. Local installs share one desk-scoped document."""

    markdown: str
    personalization: bool
    updated_at: str
    revision: int = 0
    previous_markdown: str = ""


@dataclass(slots=True)
class UsageEvent:
    subject: str
    kind: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class UsageSummary:
    subject: str
    enabled: bool
    input_tokens: int = 0
    output_tokens: int = 0
    events: int = 0


@dataclass(slots=True)
class PageText:
    page: int
    text: str
    markdown: str


@dataclass(slots=True)
class ChunkDraft:
    page: int
    chunk_index: int
    text: str


@dataclass(frozen=True, slots=True)
class ArxivId:
    """Canonical arXiv identity. `base` dedupes versions; `canonical` fetches a PDF."""

    base: str
    version: str | None = None

    @property
    def canonical(self) -> str:
        return f"{self.base}{self.version or ''}"


@dataclass(slots=True)
class ArxivMetadata:
    arxiv_id: str
    title: str
    authors: list[str]
    summary: str
    published: str | None
