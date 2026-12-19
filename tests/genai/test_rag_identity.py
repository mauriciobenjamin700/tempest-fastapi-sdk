"""Chunk identity, reindex semantics and fusion edge cases across RAG stores.

Regression suite for the audit that found ``source#index`` / ``source::index``
used as the chunk key: :func:`chunk_text` restarts ``index`` at 0 on every
call, so two batches from one source collided — the hybrid retriever answered
``"alpha"`` with ``beta`` texts, Chroma kept 2 of 4 rows, and re-indexing a
source duplicated it. The contract now is: a chunk is identified by
``(source, index, text)``, and indexing a batch **replaces** every chunk
previously stored for the sources the batch names.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.genai.rag import (
    PgVectorStore,
)


class TestPgVectorStoreIdentifier:
    @pytest.mark.parametrize(
        "table",
        [
            "rag; DROP TABLE users",
            "rag chunks",
            '"quoted"',
            "1starts_with_digit",
            "a.b.c",
            "",
            "x" * 64,
        ],
    )
    def test_rejects_an_unsafe_table_name(self, table: str) -> None:
        with pytest.raises(ValueError, match="table"):
            PgVectorStore(object(), dim=3, table=table)  # type: ignore[arg-type]

    @pytest.mark.parametrize("table", ["rag_chunks", "kb.rag_chunks", "_T1"])
    def test_accepts_a_plain_or_schema_qualified_name(self, table: str) -> None:
        store = PgVectorStore(object(), dim=3, table=table)  # type: ignore[arg-type]
        assert store.table == table

    @pytest.mark.parametrize("dim", [0, -1])
    def test_rejects_a_non_positive_dimension(self, dim: int) -> None:
        with pytest.raises(ValueError, match="dim"):
            PgVectorStore(object(), dim=dim)  # type: ignore[arg-type]
