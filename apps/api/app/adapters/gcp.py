"""GCP adapter skeleton for Milestone 2.

This module is imported only when ``STORAGE=gcp``. It does not import
``google.cloud`` at load time. Methods raise ``AdapterNotReady`` before any
client would be constructed, so a local process never executes a GCP SDK import.
"""

from dataclasses import dataclass

from app.adapters.base import AdapterNotReady
from app.models import (
    ChunkRecord,
    MessageRecord,
    PageRecord,
    PaperRecord,
    SearchHit,
    ThreadRecord,
)


@dataclass(slots=True)
class Envelope:
    """AES-GCM payload wrapped by a Cloud KMS data-encryption key.

    Milestone 2 encrypts BYOK secrets as:
    ``ciphertext = AES-256-GCM(dek, plaintext, nonce)`` and
    ``encrypted_dek = Cloud KMS Encrypt(dek)`` with ``kek_resource``.
    """

    ciphertext: bytes
    encrypted_dek: bytes
    nonce: bytes
    kek_resource: str


class KmsEnvelopeCipher:
    """Cloud KMS envelope encryption for BYOK secrets. Milestone 2."""

    def __init__(self, kek_resource: str) -> None:
        self.kek_resource = kek_resource

    async def encrypt(self, plaintext: bytes) -> Envelope:
        raise AdapterNotReady("Cloud KMS envelope encryption is implemented in Milestone 2.")

    async def decrypt(self, envelope: Envelope) -> bytes:
        raise AdapterNotReady("Cloud KMS envelope encryption is implemented in Milestone 2.")


class GcpStore:
    """Firestore Native mode store. Milestone 2.

    Intended layout in ``(default)`` database, ``us-central1``:
    ``papers/{id}``, ``papers/{id}/pages/{n}``, ``papers/{id}/chunks/{id}``,
    ``papers/{id}/threads/{id}``, ``threads/{id}/messages/{id}``.
    Chunk search moves to a vector index once embeddings are stored.
    """

    def __init__(self, project: str, database: str = "(default)") -> None:
        self.project = project
        self.database = database

    async def save_ingested_paper(
        self,
        paper: PaperRecord,
        pages: list[PageRecord],
        chunks: list[ChunkRecord],
    ) -> None:
        raise AdapterNotReady("Firestore paper ingest is implemented in Milestone 2.")

    async def get_paper(self, paper_id: str) -> PaperRecord | None:
        raise AdapterNotReady("Firestore paper reads are implemented in Milestone 2.")

    async def get_paper_by_arxiv(self, arxiv_id: str) -> PaperRecord | None:
        raise AdapterNotReady("Firestore paper reads are implemented in Milestone 2.")

    async def list_papers(self, limit: int = 50) -> list[PaperRecord]:
        raise AdapterNotReady("Firestore paper reads are implemented in Milestone 2.")

    async def delete_paper(self, paper_id: str) -> None:
        raise AdapterNotReady("Firestore paper deletes are implemented in Milestone 2.")

    async def get_pages(
        self,
        paper_id: str,
        start_page: int,
        end_page: int,
    ) -> list[PageRecord]:
        raise AdapterNotReady("Firestore page reads are implemented in Milestone 2.")

    async def search_chunks(
        self,
        paper_id: str,
        query: str,
        top_k: int = 5,
        query_embedding: list[float] | None = None,
    ) -> list[SearchHit]:
        raise AdapterNotReady("Firestore chunk search is implemented in Milestone 2.")

    async def create_thread(self, thread: ThreadRecord) -> None:
        raise AdapterNotReady("Firestore threads are implemented in Milestone 2.")

    async def get_thread(self, thread_id: str) -> ThreadRecord | None:
        raise AdapterNotReady("Firestore threads are implemented in Milestone 2.")

    async def list_threads(self, paper_id: str) -> list[ThreadRecord]:
        raise AdapterNotReady("Firestore threads are implemented in Milestone 2.")

    async def add_message(self, message: MessageRecord) -> None:
        raise AdapterNotReady("Firestore messages are implemented in Milestone 2.")

    async def list_messages(self, thread_id: str) -> list[MessageRecord]:
        raise AdapterNotReady("Firestore messages are implemented in Milestone 2.")

    async def cache_get(self, key: str) -> str | None:
        raise AdapterNotReady("Firestore cache reads are implemented in Milestone 2.")

    async def cache_put(self, key: str, value: str, ttl_seconds: int) -> None:
        raise AdapterNotReady("Firestore cache writes are implemented in Milestone 2.")


class GcpBlobCache:
    """GCS paper cache. Milestone 2 writes ``gs://{bucket}/{paper_id}/paper.pdf``."""

    def __init__(self, bucket: str) -> None:
        self.bucket = bucket

    async def put_pdf(self, paper_id: str, data: bytes) -> str:
        raise AdapterNotReady("GCS paper cache writes are implemented in Milestone 2.")

    async def get_pdf(self, paper_id: str) -> bytes | None:
        raise AdapterNotReady("GCS paper cache reads are implemented in Milestone 2.")

    async def delete_pdf(self, paper_id: str) -> None:
        raise AdapterNotReady("GCS paper cache deletes are implemented in Milestone 2.")


class GcpKeyVault:
    """Secret Manager values wrapped with Cloud KMS envelope encryption. Milestone 2."""

    def __init__(self, project: str, cipher: KmsEnvelopeCipher) -> None:
        self.project = project
        self.cipher = cipher

    async def get(self, name: str) -> str | None:
        raise AdapterNotReady("Secret Manager reads are implemented in Milestone 2.")

    async def put(self, name: str, value: str) -> None:
        raise AdapterNotReady("Secret Manager writes are implemented in Milestone 2.")

    async def delete(self, name: str) -> None:
        raise AdapterNotReady("Secret Manager deletes are implemented in Milestone 2.")
