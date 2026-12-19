"""Firestore collection/document paths must keep odd/even segment parity.

Real ``google-cloud-firestore`` rejects a document path with an odd number of
segments and a collection path with an even number. The in-memory test double
now raises the same ``ValueError``, so a layout bug like
``platform/managed_spend_holds`` cannot hide behind unit tests.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.adapters.gcp import require_collection_path, require_document_path
from tests.memory_firestore import MemoryFirestore

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
DOCUMENT_METHODS = {"get", "set", "delete"}
COLLECTION_METHODS = {"list_collection", "query_equal", "find_nearest"}
PATH_NAMES = {"path", "claim", "collection"}


def _literal_path(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append("x")
        return "".join(parts)
    return None


_FIRESTORE_ROOTS = {"users", "papers", "platform", "billing_webhook_events", "topup_trx"}


def _looks_like_firestore_path(path: str) -> bool:
    if not path or path.startswith("/") or "://" in path or path.startswith("gs:"):
        return False
    return path.split("/", 1)[0] in _FIRESTORE_ROOTS


def _segment_count(path: str) -> int:
    return len([part for part in path.split("/") if part])


def _assigned_name(target: ast.AST) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    return None


def _is_path_name(name: str) -> bool:
    return name in PATH_NAMES or name.endswith("_path")


def _collect_paths(tree: ast.AST) -> list[tuple[str, str, int]]:
    found: list[tuple[str, str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            path = _literal_path(node.value)
            if path is None or not _looks_like_firestore_path(path):
                continue
            for target in node.targets:
                name = _assigned_name(target)
                if name and _is_path_name(name):
                    kind = "collection" if name == "collection" else "document"
                    found.append((kind, path, node.lineno))
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not node.args:
            continue
        method = node.func.attr
        path = _literal_path(node.args[0])
        if path is None or not _looks_like_firestore_path(path):
            continue
        if method in DOCUMENT_METHODS:
            found.append(("document", path, node.lineno))
        elif method in COLLECTION_METHODS:
            found.append(("collection", path, node.lineno))
    return found


def test_api_firestore_paths_obey_segment_parity() -> None:
    violations: list[str] = []
    scanned = 0
    for source in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(source.read_text(), filename=str(source))
        for kind, path, lineno in _collect_paths(tree):
            scanned += 1
            count = _segment_count(path)
            relative = source.relative_to(APP_ROOT.parent)
            if kind == "document" and (count < 2 or count % 2 != 0):
                violations.append(f"{relative}:{lineno} document path {path!r} has {count} segments")
            if kind == "collection" and (count < 1 or count % 2 == 0):
                violations.append(f"{relative}:{lineno} collection path {path!r} has {count} segments")
    assert scanned > 20
    assert violations == []


def test_path_helpers_reject_the_production_hold_layout() -> None:
    with pytest.raises(ValueError, match="Not a collection path"):
        require_collection_path("platform/managed_spend_holds")
    with pytest.raises(ValueError, match="Not a document path"):
        require_document_path("platform/managed_spend_holds/s_hold0000000001")
    assert require_collection_path("platform/managed_spend/holds") == [
        "platform",
        "managed_spend",
        "holds",
    ]
    assert require_document_path("platform/managed_spend/holds/s_hold0000000001") == [
        "platform",
        "managed_spend",
        "holds",
        "s_hold0000000001",
    ]
    assert require_document_path("platform/managed_spend") == ["platform", "managed_spend"]


@pytest.mark.asyncio
async def test_memory_firestore_rejects_invalid_path_parity() -> None:
    backend = MemoryFirestore()
    invalid_documents = [
        "platform",
        "platform/managed_spend_holds/s_hold0000000001",
        "users/user-a/threads",
        "",
        "/",
    ]
    invalid_collections = [
        "platform/managed_spend",
        "platform/managed_spend_holds",
        "users/user-a",
        "users/user-a/threads/t1",
        "",
        "/",
    ]

    for path in invalid_documents:
        with pytest.raises(ValueError, match="Not a document path"):
            await backend.get(path)
        with pytest.raises(ValueError, match="Not a document path"):
            await backend.set(path, {"ok": True})
        with pytest.raises(ValueError, match="Not a document path"):
            await backend.delete(path)

        async def op(txn, bad=path):
            with pytest.raises(ValueError, match="Not a document path"):
                await txn.get(bad)
            with pytest.raises(ValueError, match="Not a document path"):
                txn.set(bad, {"ok": True})
            with pytest.raises(ValueError, match="Not a document path"):
                txn.delete(bad)

        await backend.transaction(op)

    for path in invalid_collections:
        with pytest.raises(ValueError, match="Not a collection path"):
            await backend.list_collection(path)
        with pytest.raises(ValueError, match="Not a collection path"):
            await backend.query_equal(path, "status", "pending", 1)

    await backend.set("platform/managed_spend", {"spent_microusd": 0})
    await backend.set("platform/managed_spend/holds/s_hold0000000001", {"status": "pending"})
    assert await backend.get("platform/managed_spend") == {"spent_microusd": 0}
    rows = await backend.list_collection("platform/managed_spend/holds")
    assert rows == [("s_hold0000000001", {"status": "pending"})]
    await backend.delete("platform/managed_spend/holds/s_hold0000000001")
    assert await backend.get("platform/managed_spend/holds/s_hold0000000001") is None
