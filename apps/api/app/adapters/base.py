"""Typed adapter contracts.

Local mode implements these in ``app.adapters.local``. The GCP module provides
the same methods as stubs and is imported only when ``STORAGE=gcp``, so no
Google Cloud client is imported or constructed for a local run.
"""

from typing import Any, Protocol

from app.models import (
    ChunkRecord,
    MessageRecord,
    MemoryRecord,
    PageRecord,
    PaperRecord,
    SearchHit,
    ThreadRecord,
    UsageEvent,
    UsageSummary,
)


class AdapterNotReady(NotImplementedError):
    """Raised by skeletons that a later milestone fills in."""


class IngestLeaseLost(Exception):
    """Another worker holds the arXiv ingest lease for this paper."""


class Store(Protocol):
    async def save_ingested_paper(
        self,
        paper: PaperRecord,
        pages: list[PageRecord],
        chunks: list[ChunkRecord],
    ) -> None: ...

    async def get_paper(self, paper_id: str) -> PaperRecord | None: ...

    async def get_paper_by_arxiv(self, arxiv_id: str) -> PaperRecord | None: ...

    async def list_papers(self, limit: int = 50) -> list[PaperRecord]: ...

    async def delete_paper(self, paper_id: str) -> None: ...

    async def get_pages(
        self,
        paper_id: str,
        start_page: int,
        end_page: int,
    ) -> list[PageRecord]: ...

    async def search_chunks(
        self,
        paper_id: str,
        query: str,
        top_k: int = 5,
        query_embedding: list[float] | None = None,
    ) -> list[SearchHit]: ...

    async def create_thread(self, thread: ThreadRecord) -> None: ...

    async def get_thread(self, thread_id: str) -> ThreadRecord | None: ...

    async def list_threads(self, paper_id: str) -> list[ThreadRecord]: ...

    async def add_message(self, message: MessageRecord) -> None: ...

    async def list_messages(self, thread_id: str) -> list[MessageRecord]: ...

    async def cache_get(self, key: str) -> str | None: ...

    async def cache_put(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def get_memory(self) -> MemoryRecord: ...

    async def put_memory(
        self,
        *,
        markdown: str | None = None,
        personalization: bool | None = None,
        expected_revision: int | None = None,
    ) -> MemoryRecord: ...


class BlobCache(Protocol):
    async def put_pdf(self, paper_id: str, data: bytes) -> str: ...

    async def get_pdf(self, paper_id: str) -> bytes | None: ...

    async def delete_pdf(self, paper_id: str) -> None: ...


class KeyVault(Protocol):
    async def get(self, name: str) -> str | None: ...

    async def put(self, name: str, value: str) -> None: ...

    async def delete(self, name: str) -> None: ...


class BillingLedger(Protocol):
    async def record(self, event: UsageEvent) -> None: ...

    async def summary(self, subject: str) -> UsageSummary: ...

    async def handle_webhook(self, body: bytes, signature: str | None) -> None: ...

    async def get_account_billing(self, uid: str) -> dict[str, Any]: ...

    async def reserve_credits(
        self,
        uid: str,
        amount_microusd: int,
        reservation_id: str,
        reason: str,
    ) -> dict[str, Any]: ...

    async def reconcile_reservation(
        self,
        uid: str,
        reservation_id: str,
        actual_cost_microusd: int,
        usage_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    async def release_reservation(
        self,
        uid: str,
        reservation_id: str,
        reason: str,
    ) -> dict[str, Any]: ...

    async def grant_credits(
        self,
        uid: str,
        amount_microusd: int,
        idempotency_key: str,
        source: str,
        external_ref: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    async def update_subscription(
        self,
        uid: str,
        plan: str,
        subscription_status: str,
        billing_customer_id: str,
        current_period_end: str | None,
        idempotency_key: str,
        event_time: int | None = None,
    ) -> dict[str, Any]: ...
