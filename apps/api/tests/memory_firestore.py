"""In-memory Firestore stand-in for adapter tests.

The production backend is ``GoogleFirestoreBackend``. These tests talk to the
same methods the store calls, including a lock around transactions so a lease
cannot be taken twice.

Path rules match real ``google-cloud-firestore``: document operations require
an even number of non-empty segments, and collection operations require an
odd number. Invalid paths raise ``ValueError`` instead of silently succeeding.
"""

import asyncio
import copy
from collections.abc import Awaitable, Callable
from typing import Any

from app.adapters.gcp import cosine_similarity, require_collection_path, require_document_path


class MemoryFirestore:
    def __init__(self) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    async def get(self, path: str) -> dict[str, Any] | None:
        require_document_path(path)
        async with self._lock:
            data = self.docs.get(path)
            return None if data is None else copy.deepcopy(data)

    async def set(self, path: str, data: dict[str, Any], merge: bool = False) -> None:
        require_document_path(path)
        async with self._lock:
            self._set(path, data, merge)

    def _set(self, path: str, data: dict[str, Any], merge: bool) -> None:
        if merge and path in self.docs:
            self.docs[path] = copy.deepcopy({**self.docs[path], **data})
        else:
            self.docs[path] = copy.deepcopy(data)

    async def delete(self, path: str) -> None:
        require_document_path(path)
        async with self._lock:
            self.docs.pop(path, None)

    async def list_collection(self, path: str) -> list[tuple[str, dict[str, Any]]]:
        require_collection_path(path)
        async with self._lock:
            return self._list(path)

    def _list(self, path: str) -> list[tuple[str, dict[str, Any]]]:
        prefix = path.strip("/") + "/"
        found: list[tuple[str, dict[str, Any]]] = []
        for key, data in self.docs.items():
            if not key.startswith(prefix):
                continue
            rest = key[len(prefix) :]
            if "/" in rest:
                continue
            found.append((rest, copy.deepcopy(data)))
        return found

    async def query_equal(
        self,
        collection: str,
        field: str,
        value: object,
        limit: int,
    ) -> list[tuple[str, dict[str, Any]]]:
        rows = []
        for doc_id, data in await self.list_collection(collection):
            if data.get(field) == value:
                rows.append((doc_id, data))
                if len(rows) >= limit:
                    break
        return rows

    async def find_nearest(
        self,
        collection: str,
        field: str,
        vector: list[float],
        limit: int,
    ) -> list[tuple[str, dict[str, Any], float]]:
        scored: list[tuple[str, dict[str, Any], float]] = []
        for doc_id, data in await self.list_collection(collection):
            embedding = data.get(field)
            if not isinstance(embedding, list):
                continue
            similarity = cosine_similarity(vector, [float(item) for item in embedding])
            if similarity is None:
                continue
            scored.append((doc_id, data, similarity))
        scored.sort(key=lambda item: item[2], reverse=True)
        return scored[:limit]

    async def transaction(self, callback: Callable[..., Awaitable[Any]]) -> Any:
        async with self._lock:
            backend = self

            class Txn:
                async def get(self, path: str) -> dict[str, Any] | None:
                    require_document_path(path)
                    data = backend.docs.get(path)
                    return None if data is None else copy.deepcopy(data)

                def set(self, path: str, data: dict[str, Any], merge: bool = True) -> None:
                    require_document_path(path)
                    backend._set(path, data, merge)

                def delete(self, path: str) -> None:
                    require_document_path(path)
                    backend.docs.pop(path, None)

            return await callback(Txn())
