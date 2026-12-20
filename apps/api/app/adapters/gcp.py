"""Firestore, GCS, and Cloud KMS adapters for STORAGE=gcp.

Nothing in this module imports a Google Cloud client at import time. Clients
are constructed on the first call, and only when ``STORAGE=gcp`` loads this
module. Local mode never imports it.

Layout:
  users/{uid}
      profile, plan, credit_balance_microusd, key_last4, verified_at
      secrets.{name} = {encrypted_dek, encrypted_api_key, nonce, key_last4}
  users/{uid}/library/{paper_id}
  users/{uid}/threads/{thread_id}/messages/{msg_id}
  users/{uid}/usage_events/{event_id}   immutable
  users/{uid}/credit_reservations/{reservation_id}
  users/{uid}/credit_ledger/{entry_id}
  users/{uid}/topup_requests/{request_id}
      users/{uid}/memory/profile
      users/{uid}/cache/{digest}
  billing_webhook_events/{idempotency_key}
  platform/managed_spend
  platform/managed_spend/holds/{hold_id}
  papers/{paper_id}
  papers/{paper_id}/pages/{n}
  papers/{paper_id}/chunks/{chunk_id}   embedding is a Firestore vector when present
  gs://{bucket}/papers/{paper_id}/paper.pdf
  gs://{bucket}/papers/{paper_id}/paper.md
"""

import asyncio
import base64
import hashlib
import logging
import math
import os
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from app.adapters.base import IngestLeaseLost
from app.agent.access import PRO_MODEL, ManagedAccessError, turn_billing_mode
from app.agent.llm import resolve_gemini_model
from app.billing.plans import PAID_PLANS
from app.billing.secrets import is_configured_secret
from app.clock import utcnow, utcnow_iso
from app.models import (
    ChunkRecord,
    MemoryRecord,
    MessageRecord,
    PageRecord,
    PaperRecord,
    SearchHit,
    ThreadRecord,
)
from app.security.identity import current_email, lease_owner, require_uid

logger = logging.getLogger(__name__)

_PAPER_ID = re.compile(r"^p_[a-f0-9]{16,64}$")
_TOKEN = re.compile(r"\w{2,}", re.UNICODE)
_PLATFORM_ENV = {
    "exa.api_key": "EXA_API_KEY",
    "x.bearer_token": "X_BEARER_TOKEN",
}
# Model choice and base URL are not secrets. They must not round-trip through KMS.
_PLAIN_PREFS = {"llm.provider", "llm.base_url", "llm.model"}


@dataclass(slots=True)
class Envelope:
    """AES-GCM payload wrapped by a Cloud KMS data-encryption key."""

    ciphertext: bytes
    encrypted_dek: bytes
    nonce: bytes
    kek_resource: str


def arxiv_paper_id(arxiv_base: str) -> str:
    """Stable paper id so concurrent ingests lock the same Firestore document."""

    digest = hashlib.sha256(f"arxiv:{arxiv_base}".encode()).hexdigest()[:16]
    return f"p_{digest}"


def cosine_similarity(left: list[float], right: list[float]) -> float | None:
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


def _lexical(query: str, text: str) -> float:
    tokens = list(dict.fromkeys(_TOKEN.findall(query.lower())))
    if not tokens:
        return 0.0
    words = _TOKEN.findall(text.lower())
    if not words:
        return 0.0
    counts: dict[str, int] = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1
    matched = sum(counts.get(token, 0) for token in tokens)
    if matched <= 0:
        return 0.0
    return matched / len(tokens)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64decode(value: object) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError("missing envelope field")
    return base64.b64decode(value)


def _last4(value: str) -> str:
    trimmed = value.strip()
    if len(trimmed) < 4:
        return trimmed
    return trimmed[-4:]


def _aes_encrypt(dek: bytes, nonce: bytes, plaintext: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(dek).encrypt(nonce, plaintext, aad)


def _aes_decrypt(dek: bytes, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(dek).decrypt(nonce, ciphertext, aad)


def _require_paper_id(paper_id: str) -> str:
    if not _PAPER_ID.fullmatch(paper_id or ""):
        raise ValueError("Invalid paper id")
    return paper_id


def _paper_dict(paper: PaperRecord, *, status: str, owner_uid: str | None) -> dict[str, Any]:
    return {
        "id": paper.id,
        "source": paper.source,
        "title": paper.title,
        "authors": list(paper.authors),
        "abstract": paper.abstract,
        "arxiv_id": paper.arxiv_id,
        "published": paper.published,
        "page_count": paper.page_count,
        "filename": paper.filename,
        "created_at": paper.created_at,
        "updated_at": paper.updated_at,
        "status": status,
        "owner_uid": owner_uid,
        "lock_owner": None,
        "lock_expires_at": None,
    }


def _paper_from(data: dict[str, Any]) -> PaperRecord:
    return PaperRecord(
        id=str(data.get("id") or ""),
        source=str(data.get("source") or "upload"),
        title=str(data.get("title") or ""),
        authors=list(data.get("authors") or []),
        abstract=str(data.get("abstract") or ""),
        arxiv_id=data.get("arxiv_id"),
        published=data.get("published"),
        page_count=int(data.get("page_count") or 0),
        created_at=str(data.get("created_at") or ""),
        updated_at=str(data.get("updated_at") or ""),
        filename=data.get("filename"),
    )


def _visible(data: dict[str, Any] | None, uid: str) -> bool:
    if not data:
        return False
    status = data.get("status")
    if status not in (None, "ready"):
        return False
    owner = data.get("owner_uid")
    if owner and owner != uid:
        return False
    return True


class KmsEnvelopeCipher:
    """AES-256-GCM with a fresh DEK, wrapped by Cloud KMS.

    ``kms`` is an object with async ``wrap(dek) -> bytes`` and
    ``unwrap(wrapped) -> bytes``. Production leaves it unset and calls
    ``google.cloud.kms`` inside the method.
    """

    def __init__(self, kek_resource: str, kms: Any | None = None) -> None:
        self.kek_resource = kek_resource
        self._kms = kms
        self._client: Any | None = None

    async def encrypt(self, plaintext: bytes, aad: bytes | None = None) -> Envelope:
        dek = secrets.token_bytes(32)
        nonce = secrets.token_bytes(12)
        try:
            ciphertext = _aes_encrypt(dek, nonce, plaintext, aad or b"")
            encrypted_dek = await self._wrap(dek)
        finally:
            del dek
        return Envelope(
            ciphertext=ciphertext,
            encrypted_dek=encrypted_dek,
            nonce=nonce,
            kek_resource=self.kek_resource,
        )

    async def decrypt(self, envelope: Envelope, aad: bytes | None = None) -> bytes:
        dek = await self._unwrap(envelope.encrypted_dek, envelope.kek_resource or self.kek_resource)
        try:
            return _aes_decrypt(dek, envelope.nonce, envelope.ciphertext, aad or b"")
        finally:
            del dek

    async def _wrap(self, dek: bytes) -> bytes:
        if self._kms is not None:
            return await self._kms.wrap(dek)
        return await asyncio.to_thread(self._wrap_sync, dek)

    async def _unwrap(self, wrapped: bytes, kek_resource: str | None = None) -> bytes:
        if self._kms is not None:
            return await self._kms.unwrap(wrapped)
        return await asyncio.to_thread(self._unwrap_sync, wrapped, kek_resource)

    def _client_sync(self) -> Any:
        if self._client is None:
            from google.cloud import kms

            self._client = kms.KeyManagementServiceClient()
        return self._client

    def _wrap_sync(self, dek: bytes) -> bytes:
        response = self._client_sync().encrypt(
            request={"name": self.kek_resource, "plaintext": dek}
        )
        return bytes(response.ciphertext)

    def _kek_allowed(self, name: str) -> bool:
        base = self.kek_resource
        if not base or not name:
            return False
        if name == base:
            return True
        prefix = f"{base}/cryptoKeyVersions/"
        if not name.startswith(prefix):
            return False
        version = name[len(prefix) :]
        return re.fullmatch(r"[A-Za-z0-9_-]{1,64}", version) is not None

    def _unwrap_sync(self, wrapped: bytes, kek_resource: str | None = None) -> bytes:
        name = kek_resource or self.kek_resource
        if not self._kek_allowed(name):
            raise ValueError("Refusing to unwrap with a foreign KMS key.")
        response = self._client_sync().decrypt(request={"name": name, "ciphertext": wrapped})
        return bytes(response.plaintext)


class GoogleFirestoreBackend:
    """Async Firestore client. The SDK import happens on first use."""

    def __init__(self, project: str, database: str = "(default)") -> None:
        self.project = project
        self.database = database
        self._client: Any | None = None

    def _db(self) -> Any:
        if self._client is None:
            from google.cloud import firestore

            self._client = firestore.AsyncClient(project=self.project, database=self.database)
        return self._client

    async def get(self, path: str) -> dict[str, Any] | None:
        snap = await _document(self._db(), path).get()
        if not snap.exists:
            return None
        return _plain(snap.to_dict() or {})

    async def set(self, path: str, data: dict[str, Any], merge: bool = False) -> None:
        await _document(self._db(), path).set(_encode(data), merge=merge)

    async def delete(self, path: str) -> None:
        await _document(self._db(), path).delete()

    async def list_collection(self, path: str) -> list[tuple[str, dict[str, Any]]]:
        rows: list[tuple[str, dict[str, Any]]] = []
        async for snap in _collection(self._db(), path).stream():
            rows.append((snap.id, _plain(snap.to_dict() or {})))
        return rows

    async def query_equal(
        self,
        collection: str,
        field: str,
        value: object,
        limit: int,
    ) -> list[tuple[str, dict[str, Any]]]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        query = (
            _collection(self._db(), collection)
            .where(filter=FieldFilter(field, "==", value))
            .limit(limit)
        )
        rows: list[tuple[str, dict[str, Any]]] = []
        async for snap in query.stream():
            rows.append((snap.id, _plain(snap.to_dict() or {})))
        return rows

    async def find_nearest(
        self,
        collection: str,
        field: str,
        vector: list[float],
        limit: int,
    ) -> list[tuple[str, dict[str, Any], float]]:
        from google.cloud.firestore_v1.base_vector_query import DistanceMeasure
        from google.cloud.firestore_v1.vector import Vector

        query = _collection(self._db(), collection).find_nearest(
            vector_field=field,
            query_vector=Vector(vector),
            distance_measure=DistanceMeasure.COSINE,
            limit=limit,
            distance_result_field="vector_distance",
        )
        rows: list[tuple[str, dict[str, Any], float]] = []
        async for snap in query.stream():
            data = _plain(snap.to_dict() or {})
            distance = data.pop("vector_distance", None)
            similarity = 0.0 if distance is None else 1.0 - float(distance)
            rows.append((snap.id, data, similarity))
        return rows

    async def transaction(self, callback: Callable[..., Awaitable[Any]]) -> Any:
        from google.cloud import firestore

        client = self._db()
        txn = client.transaction()

        @firestore.async_transactional
        async def _run(transaction: Any) -> Any:
            class Txn:
                async def get(self, path: str) -> dict[str, Any] | None:
                    snap = await _document(client, path).get(transaction=transaction)
                    if not snap.exists:
                        return None
                    return _plain(snap.to_dict() or {})

                def set(self, path: str, data: dict[str, Any], merge: bool = True) -> None:
                    transaction.set(_document(client, path), _encode(data), merge=merge)

            return await callback(Txn())

        return await _run(txn)


def firestore_segments(path: str) -> list[str]:
    """Split a Firestore path, dropping empty segments from leading or doubled slashes."""

    return [part for part in path.split("/") if part]


def require_document_path(path: str) -> list[str]:
    """Documents have an even number of non-empty segments (2, 4, 6, …)."""

    parts = firestore_segments(path)
    if len(parts) < 2 or len(parts) % 2 != 0:
        raise ValueError(f"Not a document path: {path}")
    return parts


def require_collection_path(path: str) -> list[str]:
    """Collections have an odd number of non-empty segments (1, 3, 5, …)."""

    parts = firestore_segments(path)
    if not parts or len(parts) % 2 == 0:
        raise ValueError(f"Not a collection path: {path}")
    return parts


def _document(client: Any, path: str) -> Any:
    parts = require_document_path(path)
    ref = client.collection(parts[0]).document(parts[1])
    for index in range(2, len(parts), 2):
        ref = ref.collection(parts[index]).document(parts[index + 1])
    return ref


def _collection(client: Any, path: str) -> Any:
    parts = require_collection_path(path)
    if len(parts) == 1:
        return client.collection(parts[0])
    return _document(client, "/".join(parts[:-1])).collection(parts[-1])


def _encode(data: dict[str, Any]) -> dict[str, Any]:
    encoded = dict(data)
    embedding = encoded.get("embedding")
    if (
        isinstance(embedding, list)
        and embedding
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in embedding)
    ):
        from google.cloud.firestore_v1.vector import Vector

        encoded["embedding"] = Vector([float(item) for item in embedding])
    return encoded


def _plain(data: dict[str, Any]) -> dict[str, Any]:
    plain: dict[str, Any] = {}
    for key, value in data.items():
        if key == "embedding" and value is not None and not isinstance(value, list):
            plain[key] = _vector_to_list(value)
        else:
            plain[key] = value
    return plain


def _vector_to_list(value: Any) -> list[float]:
    inner = getattr(value, "value", None)
    if inner is None:
        inner = getattr(value, "_value", None)
    if inner is None:
        inner = list(value)
    return [float(item) for item in inner]


class FirestoreStore:
    """User-scoped Firestore store. Shared arXiv papers live under ``papers/``."""

    def __init__(self, backend: Any, clock: Callable[[], datetime] | None = None) -> None:
        self.backend = backend
        self.clock = clock or utcnow

    async def _touch_user(self) -> str:
        uid = require_uid()
        path = f"users/{uid}"
        existing = await self.backend.get(path)
        if existing:
            return uid
        email = current_email.get() or ""
        now = self.clock().replace(microsecond=0).isoformat()

        async def op(txn: Any) -> None:
            # Re-read inside the transaction. A concurrent key save may have
            # created the user doc after the read above; writing key_last4=None
            # here would wipe it.
            current = await txn.get(path)
            if current:
                return
            txn.set(
                path,
                {
                    "uid": uid,
                    "profile": {"email": email},
                    "plan": "free",
                    "credit_balance_microusd": 0,
                    "verified_at": now,
                },
                merge=True,
            )

        await self.backend.transaction(op)
        return uid

    async def ensure_user(self) -> str:
        return await self._touch_user()

    async def consume_managed_turn(
        self,
        *,
        model: str,
        email: str,
        daily_limit: int,
        allowlist: set[str],
        allowlist_daily_limit: int = 200,
        prefer_credits: bool = False,
    ) -> str:
        """Atomically spend one free-tier managed turn, or refuse before Vertex."""

        resolved = resolve_gemini_model(model)
        uid = require_uid()
        privileged_email = (email or "").strip().lower() in {item.strip().lower() for item in allowlist}
        day = self.clock().astimezone(timezone.utc).date().isoformat()
        user_path = f"users/{uid}"
        quota_path = f"users/{uid}/quotas/{day}"
        turn_billing_mode.set("free")

        async def op(txn: Any) -> tuple[str, str]:
            user = await txn.get(user_path) or {}
            plan = str(user.get("plan") or "free").strip().lower()
            paid = plan in PAID_PLANS
            balance = int(user.get("credit_balance_microusd") or 0)
            quota = await txn.get(quota_path) or {}
            if prefer_credits and (paid or balance > 0):
                return resolved, "credits"
            if privileged_email:
                used = int(quota.get("allowlist_turns") or 0)
                limit = max(0, int(allowlist_daily_limit))
                if used >= limit:
                    raise ManagedAccessError(
                        429,
                        f"Daily managed Gemini limit of {limit} turns is reached. It resets at 00:00 UTC.",
                    )
                txn.set(quota_path, {"day": day, "allowlist_turns": used + 1}, merge=True)
                return resolved, "allowlist"
            if paid:
                return resolved, "credits"
            if resolved == PRO_MODEL:
                if balance <= 0:
                    raise ManagedAccessError(
                        403,
                        f"{PRO_MODEL} is available on a paid plan.",
                    )
                return resolved, "credits"
            used = int(quota.get("turns") or 0)
            limit = max(0, int(daily_limit))
            if used < limit:
                txn.set(quota_path, {"day": day, "turns": used + 1}, merge=True)
                return resolved, "free"
            if balance > 0:
                return resolved, "credits"
            raise ManagedAccessError(
                429,
                f"Daily managed Gemini limit of {limit} turns is reached. It resets at 00:00 UTC.",
            )

        model_name, mode = await self.backend.transaction(op)
        turn_billing_mode.set(mode)
        return model_name

    async def save_ingested_paper(
        self,
        paper: PaperRecord,
        pages: list[PageRecord],
        chunks: list[ChunkRecord],
    ) -> None:
        uid = await self._touch_user()
        path = f"papers/{paper.id}"
        owner = lease_owner.get()
        generation = owner or f"g_{uuid4().hex[:16]}"
        existing = await self.backend.get(path) or {}
        if paper.source == "arxiv" and owner and existing.get("lock_owner") not in {None, owner}:
            raise IngestLeaseLost(paper.arxiv_id or paper.id)
        await self._write_generation(paper.id, generation, pages, chunks)
        try:
            await self._commit_generation(path, paper, uid, owner, generation, existing)
        except IngestLeaseLost:
            await self._drop_generation(paper.id, generation)
            raise
        await self._drop_other_generations(paper.id, generation)
        await self.remember_paper(paper)

    async def _commit_generation(
        self,
        path: str,
        paper: PaperRecord,
        uid: str,
        owner: str | None,
        generation: str,
        existing: dict[str, Any],
    ) -> None:
        async def op(txn: Any) -> None:
            doc = await txn.get(path) or {}
            if paper.source == "arxiv" and owner and doc.get("lock_owner") != owner:
                raise IngestLeaseLost(paper.arxiv_id or paper.id)
            owner_uid = uid if paper.source != "arxiv" else None
            if doc.get("owner_uid") and paper.source != "arxiv":
                owner_uid = doc["owner_uid"]
            elif existing.get("owner_uid") and paper.source != "arxiv":
                owner_uid = existing["owner_uid"]
            body = _paper_dict(paper, status="ready", owner_uid=owner_uid)
            created = doc.get("created_at") or existing.get("created_at")
            if created and not paper.created_at:
                body["created_at"] = created
            elif created:
                body["created_at"] = created
            body["active_generation"] = generation
            txn.set(path, body, merge=True)

        await self.backend.transaction(op)

    async def _write_generation(
        self,
        paper_id: str,
        generation: str,
        pages: list[PageRecord],
        chunks: list[ChunkRecord],
    ) -> None:
        for page in pages:
            await self.backend.set(
                f"papers/{paper_id}/pages/{generation}_{page.page}",
                {
                    "paper_id": paper_id,
                    "page": page.page,
                    "text": page.text,
                    "markdown": page.markdown,
                    "ingest_generation": generation,
                },
            )
        for chunk in chunks:
            body: dict[str, Any] = {
                "id": chunk.id,
                "paper_id": paper_id,
                "page": chunk.page,
                "chunk_index": chunk.chunk_index,
                "text": chunk.text,
                "ingest_generation": generation,
            }
            if chunk.embedding:
                body["embedding"] = list(chunk.embedding)
            await self.backend.set(f"papers/{paper_id}/chunks/{generation}_{chunk.id}", body)

    async def _drop_generation(self, paper_id: str, generation: str) -> None:
        await self._drop_generations(paper_id, keep=None, only=generation)

    async def _drop_other_generations(self, paper_id: str, generation: str) -> None:
        await self._drop_generations(paper_id, keep=generation, only=None)

    async def _drop_generations(self, paper_id: str, *, keep: str | None, only: str | None) -> None:
        for collection in ("pages", "chunks"):
            rows = await self.backend.list_collection(f"papers/{paper_id}/{collection}")
            for doc_id, data in rows:
                generation = data.get("ingest_generation")
                if only is not None and generation != only:
                    continue
                if keep is not None and generation == keep:
                    continue
                await self.backend.delete(f"papers/{paper_id}/{collection}/{doc_id}")

    async def remember_paper(self, paper: PaperRecord) -> None:
        uid = await self._touch_user()
        await self.backend.set(
            f"users/{uid}/library/{paper.id}",
            _paper_dict(paper, status="ready", owner_uid=None),
            merge=True,
        )

    async def get_paper(self, paper_id: str) -> PaperRecord | None:
        uid = await self._touch_user()
        data = await self.backend.get(f"papers/{paper_id}")
        if not _visible(data, uid):
            return None
        return _paper_from(data or {})

    async def get_paper_by_arxiv(self, arxiv_id: str) -> PaperRecord | None:
        await self._touch_user()
        rows = await self.backend.query_equal("papers", "arxiv_id", arxiv_id, 1)
        data = rows[0][1] if rows else await self.backend.get(f"papers/{arxiv_paper_id(arxiv_id)}")
        if not data or data.get("arxiv_id") != arxiv_id:
            return None
        return _paper_from(data)

    async def list_papers(self, limit: int = 50) -> list[PaperRecord]:
        uid = await self._touch_user()
        rows = await self.backend.list_collection(f"users/{uid}/library")
        papers = [_paper_from(data) for _doc_id, data in rows]
        papers.sort(key=lambda paper: paper.updated_at, reverse=True)
        return papers[: max(1, limit)]

    async def delete_paper(self, paper_id: str) -> None:
        uid = await self._touch_user()
        data = await self.backend.get(f"papers/{paper_id}") or {}
        threads = await self.list_threads(paper_id)
        for thread in threads:
            await self._delete_thread(uid, thread.id)
        await self.backend.delete(f"users/{uid}/library/{paper_id}")
        if data.get("owner_uid") == uid:
            for collection in ("pages", "chunks"):
                rows = await self.backend.list_collection(f"papers/{paper_id}/{collection}")
                for doc_id, _row in rows:
                    await self.backend.delete(f"papers/{paper_id}/{collection}/{doc_id}")
            await self.backend.delete(f"papers/{paper_id}")

    async def _delete_thread(self, uid: str, thread_id: str) -> None:
        rows = await self.backend.list_collection(f"users/{uid}/threads/{thread_id}/messages")
        for doc_id, _row in rows:
            await self.backend.delete(f"users/{uid}/threads/{thread_id}/messages/{doc_id}")
        await self.backend.delete(f"users/{uid}/threads/{thread_id}")

    async def get_pages(
        self,
        paper_id: str,
        start_page: int,
        end_page: int,
    ) -> list[PageRecord]:
        if await self.get_paper(paper_id) is None:
            return []
        paper_doc = await self.backend.get(f"papers/{paper_id}") or {}
        generation = paper_doc.get("active_generation")
        pages: list[PageRecord] = []
        for number in range(start_page, end_page + 1):
            doc_id = f"{generation}_{number}" if generation else str(number)
            data = await self.backend.get(f"papers/{paper_id}/pages/{doc_id}")
            if not data:
                continue
            if generation and data.get("ingest_generation") not in {None, generation}:
                continue
            pages.append(
                PageRecord(
                    paper_id=paper_id,
                    page=int(data.get("page") or number),
                    text=str(data.get("text") or ""),
                    markdown=str(data.get("markdown") or ""),
                )
            )
        return pages

    async def search_chunks(
        self,
        paper_id: str,
        query: str,
        top_k: int = 5,
        query_embedding: list[float] | None = None,
    ) -> list[SearchHit]:
        if await self.get_paper(paper_id) is None:
            return []
        paper_doc = await self.backend.get(f"papers/{paper_id}") or {}
        generation = paper_doc.get("active_generation")

        def _current(data: dict[str, Any]) -> bool:
            if not generation:
                return True
            return data.get("ingest_generation") == generation

        top_k = max(1, min(top_k, 20))
        collection = f"papers/{paper_id}/chunks"
        if query_embedding:
            try:
                nearest = await self.backend.find_nearest(
                    collection,
                    "embedding",
                    query_embedding,
                    max(top_k * 3, top_k + 10),
                )
            except Exception:
                logger.info("firestore vector search fell back to lexical scoring")
                nearest = []
            if nearest:
                hits = [
                    SearchHit(
                        chunk_id=str(data.get("id") or doc_id),
                        paper_id=paper_id,
                        page=int(data.get("page") or 0),
                        text=str(data.get("text") or ""),
                        score=float(similarity),
                        lexical_score=0.0,
                        cosine=float(similarity),
                    )
                    for doc_id, data, similarity in nearest
                    if _current(data)
                ]
                if hits:
                    hits.sort(key=lambda hit: hit.score, reverse=True)
                    return hits[:top_k]
        rows = await self.backend.list_collection(collection)
        hits = []
        for doc_id, data in rows:
            if not _current(data):
                continue
            text = str(data.get("text") or "")
            lexical = _lexical(query, text)
            embedding = data.get("embedding")
            cosine = None
            if query_embedding and isinstance(embedding, list):
                cosine = cosine_similarity(query_embedding, [float(item) for item in embedding])
            if lexical <= 0 and cosine is None:
                continue
            if cosine is not None and lexical > 0:
                score = (0.65 * lexical) + (0.35 * cosine)
            elif cosine is not None:
                score = cosine
            else:
                score = lexical
            hits.append(
                SearchHit(
                    chunk_id=str(data.get("id") or doc_id),
                    paper_id=paper_id,
                    page=int(data.get("page") or 0),
                    text=text,
                    score=score,
                    lexical_score=lexical,
                    cosine=cosine,
                )
            )
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:top_k]

    async def acquire_arxiv_lease(self, arxiv_base: str, owner: str, ttl_seconds: int = 180) -> dict[str, str]:
        await self._touch_user()
        paper_id = arxiv_paper_id(arxiv_base)
        path = f"papers/{paper_id}"
        now = self.clock()

        async def op(txn: Any) -> dict[str, str]:
            doc = await txn.get(path) or {}
            if doc.get("status") == "ready" and int(doc.get("page_count") or 0) > 0:
                return {"state": "ready", "paper_id": paper_id}
            expires = _parse_time(doc.get("lock_expires_at"))
            holder = doc.get("lock_owner")
            if holder and holder != owner and expires is not None and expires > now:
                return {"state": "busy", "paper_id": paper_id}
            until = (now + timedelta(seconds=ttl_seconds)).replace(microsecond=0)
            doc.update(
                {
                    "id": paper_id,
                    "arxiv_id": arxiv_base,
                    "source": doc.get("source") or "arxiv",
                    "status": "leasing",
                    "lock_owner": owner,
                    "lock_expires_at": until.isoformat(),
                    "title": doc.get("title") or "",
                    "authors": doc.get("authors") or [],
                    "abstract": doc.get("abstract") or "",
                    "published": doc.get("published"),
                    "page_count": int(doc.get("page_count") or 0),
                    "filename": doc.get("filename"),
                    "created_at": doc.get("created_at") or now.replace(microsecond=0).isoformat(),
                    "updated_at": now.replace(microsecond=0).isoformat(),
                    "owner_uid": None,
                }
            )
            txn.set(path, doc, merge=True)
            return {"state": "acquired", "paper_id": paper_id}

        return await self.backend.transaction(op)

    async def release_arxiv_lease(self, paper_id: str, owner: str) -> None:
        path = f"papers/{paper_id}"

        async def op(txn: Any) -> None:
            doc = await txn.get(path) or {}
            if doc.get("lock_owner") != owner or doc.get("status") == "ready":
                return
            doc["lock_owner"] = None
            doc["lock_expires_at"] = None
            doc["status"] = "idle"
            txn.set(path, doc, merge=True)

        await self.backend.transaction(op)

    async def create_thread(self, thread: ThreadRecord) -> None:
        uid = await self._touch_user()
        await self.backend.set(
            f"users/{uid}/threads/{thread.id}",
            {
                "id": thread.id,
                "paper_id": thread.paper_id,
                "title": thread.title,
                "created_at": thread.created_at,
                "uid": uid,
            },
        )

    async def get_thread(self, thread_id: str) -> ThreadRecord | None:
        uid = await self._touch_user()
        data = await self.backend.get(f"users/{uid}/threads/{thread_id}")
        if not data:
            return None
        return ThreadRecord(
            id=str(data["id"]),
            paper_id=str(data["paper_id"]),
            title=str(data.get("title") or ""),
            created_at=str(data.get("created_at") or ""),
        )

    async def list_threads(self, paper_id: str) -> list[ThreadRecord]:
        uid = await self._touch_user()
        rows = await self.backend.list_collection(f"users/{uid}/threads")
        threads = [
            ThreadRecord(
                id=str(data["id"]),
                paper_id=str(data["paper_id"]),
                title=str(data.get("title") or ""),
                created_at=str(data.get("created_at") or ""),
            )
            for _doc_id, data in rows
            if data.get("paper_id") == paper_id
        ]
        threads.sort(key=lambda thread: thread.created_at, reverse=True)
        return threads

    async def add_message(self, message: MessageRecord) -> None:
        uid = await self._touch_user()
        thread = await self.backend.get(f"users/{uid}/threads/{message.thread_id}")
        if thread is None:
            raise KeyError(message.thread_id)
        await self.backend.set(
            f"users/{uid}/threads/{message.thread_id}/messages/{message.id}",
            {
                "id": message.id,
                "thread_id": message.thread_id,
                "role": message.role,
                "content": message.content,
                "citations": list(message.citations),
                "tool_trace": list(message.tool_trace),
                "created_at": message.created_at,
            },
        )

    async def list_messages(self, thread_id: str) -> list[MessageRecord]:
        uid = await self._touch_user()
        if await self.backend.get(f"users/{uid}/threads/{thread_id}") is None:
            return []
        rows = await self.backend.list_collection(f"users/{uid}/threads/{thread_id}/messages")
        messages = [
            MessageRecord(
                id=str(data["id"]),
                thread_id=thread_id,
                role=str(data.get("role") or ""),
                content=str(data.get("content") or ""),
                created_at=str(data.get("created_at") or ""),
                citations=list(data.get("citations") or []),
                tool_trace=list(data.get("tool_trace") or []),
            )
            for _doc_id, data in rows
        ]
        messages.sort(key=lambda message: message.created_at)
        return messages

    async def cache_get(self, key: str) -> str | None:
        uid = await self._touch_user()
        path = _cache_path(uid, key)
        data = await self.backend.get(path)
        if not data or data.get("key") != key:
            return None
        expires = _parse_time(data.get("expires_at"))
        if expires is None or expires < self.clock():
            await self.backend.delete(path)
            return None
        value = data.get("value")
        return str(value) if value is not None else None

    async def cache_put(self, key: str, value: str, ttl_seconds: int) -> None:
        uid = await self._touch_user()
        expires = (self.clock() + timedelta(seconds=ttl_seconds)).replace(microsecond=0)
        await self.backend.set(
            _cache_path(uid, key),
            {"key": key, "value": value, "expires_at": expires.isoformat()},
        )

    async def get_memory(self) -> MemoryRecord:
        uid = await self._touch_user()
        data = await self.backend.get(f"users/{uid}/memory/profile")
        if not data:
            return MemoryRecord(markdown="", personalization=True, updated_at="")
        personalization = data.get("personalization")
        return MemoryRecord(
            markdown=str(data.get("markdown") or ""),
            personalization=True if personalization is None else bool(personalization),
            updated_at=str(data.get("updated_at") or ""),
            revision=int(data.get("revision") or 0),
            previous_markdown=str(data.get("previous_markdown") or ""),
        )

    async def put_memory(
        self,
        *,
        markdown: str | None = None,
        personalization: bool | None = None,
        expected_revision: int | None = None,
    ) -> MemoryRecord:
        from app.agent.memory import MemoryConflict

        uid = await self._touch_user()
        path = f"users/{uid}/memory/profile"

        async def op(txn: Any) -> MemoryRecord:
            data = await txn.get(path) or {}
            personalization_now = data.get("personalization")
            current = MemoryRecord(
                markdown=str(data.get("markdown") or ""),
                personalization=True if personalization_now is None else bool(personalization_now),
                updated_at=str(data.get("updated_at") or ""),
                revision=int(data.get("revision") or 0),
                previous_markdown=str(data.get("previous_markdown") or ""),
            )
            if expected_revision is not None and int(expected_revision) != current.revision:
                raise MemoryConflict(current)
            next_markdown = current.markdown if markdown is None else markdown
            next_personalization = (
                current.personalization if personalization is None else bool(personalization)
            )
            markdown_changed = markdown is not None and next_markdown != current.markdown
            next_revision = current.revision + 1 if markdown_changed else current.revision
            previous = current.markdown if markdown_changed else current.previous_markdown
            updated_at = self.clock().replace(microsecond=0).isoformat()
            txn.set(
                path,
                {
                    "markdown": next_markdown,
                    "personalization": next_personalization,
                    "updated_at": updated_at,
                    "revision": next_revision,
                    "previous_markdown": previous,
                    "uid": uid,
                },
            )
            return MemoryRecord(
                markdown=next_markdown,
                personalization=next_personalization,
                updated_at=updated_at,
                revision=next_revision,
                previous_markdown=previous,
            )

        return await self.backend.transaction(op)


def _cache_path(uid: str, key: str) -> str:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"users/{uid}/cache/{digest}"


class GcsBlobCache:
    """Shared PDF and Markdown cache at ``gs://{bucket}/papers/{paper_id}/``."""

    def __init__(self, bucket: str, client: Any | None = None) -> None:
        self.bucket_name = bucket
        self._client = client
        self._bucket_handle: Any | None = None

    def _bucket(self) -> Any:
        if self._client is not None:
            if hasattr(self._client, "blob"):
                return self._client
            return self._client.bucket(self.bucket_name)
        if self._bucket_handle is None:
            from google.cloud import storage

            self._bucket_handle = storage.Client().bucket(self.bucket_name)
        return self._bucket_handle

    async def put_pdf(self, paper_id: str, data: bytes) -> str:
        name = _object_name(paper_id, "paper.pdf")
        await asyncio.to_thread(self._write, name, data, "application/pdf")
        return f"gs://{self.bucket_name}/{name}"

    async def get_pdf(self, paper_id: str) -> bytes | None:
        return await asyncio.to_thread(self._read, _object_name(paper_id, "paper.pdf"))

    async def delete_pdf(self, paper_id: str) -> None:
        await asyncio.to_thread(self._delete, _object_name(paper_id, "paper.pdf"))
        await asyncio.to_thread(self._delete, _object_name(paper_id, "paper.md"))

    async def put_markdown(self, paper_id: str, markdown: str) -> str:
        name = _object_name(paper_id, "paper.md")
        await asyncio.to_thread(self._write, name, markdown.encode("utf-8"), "text/markdown; charset=utf-8")
        return f"gs://{self.bucket_name}/{name}"

    async def get_markdown(self, paper_id: str) -> str | None:
        data = await asyncio.to_thread(self._read, _object_name(paper_id, "paper.md"))
        if data is None:
            return None
        return data.decode("utf-8")

    def _write(self, name: str, data: bytes, content_type: str) -> None:
        blob = self._bucket().blob(name)
        blob.upload_from_string(data, content_type=content_type)

    def _read(self, name: str) -> bytes | None:
        blob = self._bucket().blob(name)
        if not blob.exists():
            return None
        return bytes(blob.download_as_bytes())

    def _delete(self, name: str) -> None:
        blob = self._bucket().blob(name)
        if blob.exists():
            blob.delete()


def _object_name(paper_id: str, filename: str) -> str:
    return f"papers/{_require_paper_id(paper_id)}/{filename}"


class KmsKeyVault:
    """Per-user BYOK envelopes stored on ``users/{uid}`` and unwrapped per request."""

    def __init__(self, backend: Any, cipher: KmsEnvelopeCipher) -> None:
        self.backend = backend
        self.cipher = cipher

    async def get(self, name: str) -> str | None:
        uid = require_uid()
        doc = await self.backend.get(f"users/{uid}") or {}
        if name in _PLAIN_PREFS:
            prefs = doc.get("prefs") or {}
            value = prefs.get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()
            return None
        secret = (doc.get("secrets") or {}).get(name)
        if isinstance(secret, dict) and secret.get("cleared"):
            return None
        if isinstance(secret, dict) and secret.get("encrypted_api_key"):
            opened = await self._open(uid, name, secret)
            if opened is None:
                return None
            return opened
        env_name = _PLATFORM_ENV.get(name)
        if not env_name:
            return None
        value = os.environ.get(env_name, "")
        if not is_configured_secret(value):
            return None
        return value.strip()

    async def secret_origin(self, name: str) -> str:
        """``user`` for an envelope, ``platform`` for a project env key, else ``none``.

        Settings uses this so a platform Exa or X key is reported as configured
        without revealing its last four characters.
        """

        if name in _PLAIN_PREFS:
            return "none"
        uid = require_uid()
        doc = await self.backend.get(f"users/{uid}") or {}
        secret = (doc.get("secrets") or {}).get(name)
        if isinstance(secret, dict) and secret.get("cleared"):
            return "none"
        if isinstance(secret, dict) and secret.get("encrypted_api_key"):
            return "user"
        env_name = _PLATFORM_ENV.get(name)
        if env_name and is_configured_secret(os.environ.get(env_name)):
            return "platform"
        return "none"

    async def user_secret_hint(self, name: str) -> str | None:
        uid = require_uid()
        doc = await self.backend.get(f"users/{uid}") or {}
        secret = (doc.get("secrets") or {}).get(name) or {}
        if not isinstance(secret, dict) or not secret.get("encrypted_api_key"):
            return None
        last4 = secret.get("key_last4")
        if not isinstance(last4, str) or not last4:
            return "••••"
        return f"••••{last4}"

    async def put(self, name: str, value: str) -> None:
        uid = require_uid()
        path = f"users/{uid}"
        if name in _PLAIN_PREFS:
            await self._put_pref(path, uid, name, value.strip())
            return
        stored: dict[str, Any] | None
        last4: str | None
        if value.strip() == "":
            stored = {"cleared": True}
            last4 = None
        else:
            envelope = await self.cipher.encrypt(value.encode("utf-8"), aad=_aad(uid, name))
            last4 = _last4(value)
            stored = {
                "encrypted_dek": _b64(envelope.encrypted_dek),
                "encrypted_api_key": _b64(envelope.ciphertext),
                "nonce": _b64(envelope.nonce),
                "key_last4": last4,
                "kek_resource": envelope.kek_resource,
            }

        async def op(txn: Any) -> None:
            doc = await txn.get(path) or {}
            secrets = dict(doc.get("secrets") or {})
            secrets[name] = stored
            doc["secrets"] = secrets
            doc["uid"] = uid
            if name == "llm.api_key":
                doc["key_last4"] = last4
            if "plan" not in doc:
                doc["plan"] = "free"
            if "credit_balance_microusd" not in doc:
                doc["credit_balance_microusd"] = 0
            if "profile" not in doc:
                doc["profile"] = {"email": current_email.get() or ""}
            if "verified_at" not in doc:
                doc["verified_at"] = utcnow_iso()
            txn.set(path, doc, merge=True)

        await self.backend.transaction(op)

    async def _put_pref(self, path: str, uid: str, name: str, value: str) -> None:
        async def op(txn: Any) -> None:
            doc = await txn.get(path) or {}
            prefs = dict(doc.get("prefs") or {})
            prefs[name] = value
            doc["prefs"] = prefs
            doc["uid"] = uid
            if "plan" not in doc:
                doc["plan"] = "free"
            if "credit_balance_microusd" not in doc:
                doc["credit_balance_microusd"] = 0
            if "profile" not in doc:
                doc["profile"] = {"email": current_email.get() or ""}
            if "verified_at" not in doc:
                doc["verified_at"] = utcnow_iso()
            txn.set(path, doc, merge=True)

        await self.backend.transaction(op)

    async def delete(self, name: str) -> None:
        await self.put(name, "")

    async def _open(self, uid: str, name: str, secret: dict[str, Any]) -> str | None:
        try:
            envelope = Envelope(
                ciphertext=_b64decode(secret.get("encrypted_api_key")),
                encrypted_dek=_b64decode(secret.get("encrypted_dek")),
                nonce=_b64decode(secret.get("nonce")),
                kek_resource=str(secret.get("kek_resource") or self.cipher.kek_resource),
            )
            plaintext = await self.cipher.decrypt(envelope, aad=_aad(uid, name))
        except Exception:
            logger.info("byok envelope could not be opened name=%s", name)
            return None
        return plaintext.decode("utf-8")


def _aad(uid: str, name: str) -> bytes:
    return f"{uid}:{name}".encode("utf-8")


class FirestoreUsageLedger:
    """Append-only usage log plus the Milestone 3 credit ledger.

    Kept under this name so existing call sites stay stable. The transaction
    logic lives in ``app.billing.ledger`` and does not import a Google SDK.
    """

    enabled = True

    def __init__(self, backend: Any, *, daily_limit: int = 20) -> None:
        from app.billing.ledger import FirestoreBillingLedger

        self.backend = backend
        self._inner = FirestoreBillingLedger(backend, daily_limit=daily_limit)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


# Names imported by the factory and the Milestone 1 boundary checks.
GcpStore = FirestoreStore
GcpBlobCache = GcsBlobCache
GcpKeyVault = KmsKeyVault
