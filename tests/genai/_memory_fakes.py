"""Chroma and embedder fakes shared by the edge tests of ``genai.rag``.

Kept from ``tests/genai/test_chat_memory.py`` when that file moved to
``tempest-agents`` (#1099): the Postgres memory tests and the identity
tests of the SDK still feed these fakes to the core classes.
"""

from __future__ import annotations

import importlib.util
import math
from typing import Any

_HAS_CHROMA: bool = importlib.util.find_spec("chromadb") is not None


class _FakeEmbedder:
    """Deterministic embedder: maps text to a canned vector."""

    def __init__(self, table: dict[str, list[float]]) -> None:
        self.table = table

    async def embed(
        self,
        texts: str | list[str],
        *,
        batch_size: int = 32,
    ) -> list[list[float]]:
        items = [texts] if isinstance(texts, str) else list(texts)
        return [list(self.table.get(t, [0.001, 0.001])) for t in items]


def _cosine_distance(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 1.0
    return 1.0 - dot / (norm_a * norm_b)


def _match(meta: dict[str, Any], where: dict[str, Any] | None) -> bool:
    """Evaluate the subset of Chroma ``where`` syntax the SDK emits."""
    if not where:
        return True
    if "$and" in where:
        return all(_match(meta, clause) for clause in where["$and"])
    for key, cond in where.items():
        value = meta.get(key)
        if isinstance(cond, dict):
            if "$ne" in cond and value == cond["$ne"]:
                return False
            if "$in" in cond and value not in cond["$in"]:
                return False
        elif value != cond:
            return False
    return True


class _FakeCollection:
    """In-memory stand-in for a Chroma collection (records + real cosine)."""

    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}
        self.upserts: list[dict[str, Any]] = []

    def upsert(
        self,
        *,
        ids: list[str],
        documents: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict[str, Any]],
    ) -> None:
        self.upserts.append({"ids": list(ids)})
        for entry_id, doc, vec, meta in zip(
            ids, documents, embeddings, metadatas, strict=True
        ):
            self._store[entry_id] = {
                "document": doc,
                "embedding": list(vec),
                "metadata": dict(meta),
            }

    def get(
        self,
        *,
        ids: list[str] | None = None,
        where: dict[str, Any] | None = None,
        include: list[str] | None = None,
    ) -> dict[str, Any]:
        wanted = ids
        ids = []
        metadatas: list[dict[str, Any]] = []
        for entry_id, row in self._store.items():
            if wanted is not None and entry_id not in wanted:
                continue
            if _match(row["metadata"], where):
                ids.append(entry_id)
                metadatas.append(row["metadata"])
        return {"ids": ids, "metadatas": metadatas}

    def query(
        self,
        *,
        query_embeddings: list[list[float]],
        n_results: int,
        where: dict[str, Any] | None = None,
        include: list[str] | None = None,
    ) -> dict[str, Any]:
        query_vec = query_embeddings[0]
        scored: list[tuple[float, str, dict[str, Any]]] = []
        for entry_id, row in self._store.items():
            if not _match(row["metadata"], where):
                continue
            distance = _cosine_distance(query_vec, row["embedding"])
            scored.append((distance, entry_id, row))
        scored.sort(key=lambda item: item[0])
        scored = scored[:n_results]
        return {
            "ids": [[entry_id for _, entry_id, _ in scored]],
            "documents": [[row["document"] for _, _, row in scored]],
            "metadatas": [[row["metadata"] for _, _, row in scored]],
            "distances": [[dist for dist, _, _ in scored]],
        }

    def delete(
        self,
        *,
        where: dict[str, Any] | None = None,
        ids: list[str] | None = None,
    ) -> None:
        if ids is not None:
            for entry_id in ids:
                self._store.pop(entry_id, None)
            return
        for entry_id in [
            eid for eid, row in self._store.items() if _match(row["metadata"], where)
        ]:
            self._store.pop(entry_id, None)

    def count(self) -> int:
        return len(self._store)


class _FakeChromaClient:
    """Returns a shared fake collection per name."""

    def __init__(self) -> None:
        self._collections: dict[str, _FakeCollection] = {}

    def get_or_create_collection(
        self,
        *,
        name: str,
        metadata: dict[str, Any] | None = None,
    ) -> _FakeCollection:
        return self._collections.setdefault(name, _FakeCollection())
