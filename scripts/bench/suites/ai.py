"""AI suite: the CPU-only GenAI helpers, at growing input sizes.

Nothing here downloads a model or calls a provider. Embeddings come from a
deterministic fake (a seeded random vector per text), so the dense half of
retrieval measures the SDK's vector store and fusion, not a model. Each
helper runs at two or three input sizes so a cost that grows faster than
the input shows up as a ratio between rows.
"""

from __future__ import annotations

import random
import zlib
from collections.abc import Mapping
from typing import Any

from scripts.bench.ops_runner import bench_op
from scripts.bench.scenario import OpResult, Suite
from tempest_fastapi_sdk.core.redaction import RedactionPolicy
from tempest_fastapi_sdk.genai.embeddings import InMemoryEmbeddingCache
from tempest_fastapi_sdk.genai.rag import (
    Chunk,
    HybridRetriever,
    InMemoryVectorStore,
    build_context,
    chunk_text,
    reciprocal_rank_fusion,
)
from tempest_fastapi_sdk.genai.tokens import count_message_tokens, truncate_messages
from tempest_fastapi_sdk.text import FuzzyIndex

AREA: str = "ai"
DIM: int = 384
PER_SOURCE: int = 10
WORDS: tuple[str, ...] = (
    "contrato",
    "fatura",
    "cliente",
    "pagamento",
    "boleto",
    "pix",
    "nota",
    "fiscal",
    "cnpj",
    "empresa",
    "entrega",
    "pedido",
    "estoque",
    "produto",
    "prazo",
    "juros",
    "multa",
    "cobranca",
    "banco",
    "conta",
    "saldo",
    "extrato",
    "imposto",
    "tributo",
    "servico",
    "suporte",
    "chamado",
    "protocolo",
)


def _text(words: int, seed: int) -> str:
    """Return ``words`` pseudo-random Portuguese words.

    Args:
        words (int): How many words.
        seed (int): RNG seed, so runs are repeatable.

    Returns:
        str: The words joined by spaces, a period every 12 words.
    """
    rng = random.Random(seed)
    out = [rng.choice(WORDS) + ("." if i % 12 == 11 else "") for i in range(words)]
    return " ".join(out)


def _name(seed: int) -> str:
    """Return a pseudo-random two-word place name made of syllables.

    Args:
        seed (int): RNG seed, so runs are repeatable.

    Returns:
        str: Something like ``"Bata Morilu"``.
    """
    rng = random.Random(seed)
    syllables = ("ba", "ta", "mo", "ri", "lu", "ca", "pe", "so", "ni", "ga", "ve", "du")
    words = [
        "".join(rng.choice(syllables) for _ in range(rng.randint(2, 4)))
        for _ in range(2)
    ]
    return " ".join(word.capitalize() for word in words)


def _vector(text: str) -> list[float]:
    """Return a deterministic unit-scale vector for ``text``.

    Args:
        text (str): The text.

    Returns:
        list[float]: :data:`DIM` floats seeded by the text's CRC32.
    """
    rng = random.Random(zlib.crc32(text.encode()))
    return [rng.random() - 0.5 for _ in range(DIM)]


class FakeEmbedder:
    """Deterministic embedder satisfying ``SupportsEmbed``, no model needed."""

    async def embed(
        self, texts: str | list[str], *, batch_size: int = 32
    ) -> list[list[float]]:
        """Return one vector per text.

        Args:
            texts (str | list[str]): One text or several.
            batch_size (int): Ignored; kept for the protocol.

        Returns:
            list[list[float]]: The vectors.
        """
        items = [texts] if isinstance(texts, str) else texts
        return [_vector(text) for text in items]


class SplitTokenizer:
    """Whitespace tokenizer satisfying ``TokenEncoder``."""

    def encode(self, text: str, /) -> list[str]:
        """Split on whitespace.

        Args:
            text (str): The text.

        Returns:
            list[str]: The tokens.
        """
        return text.split()


def _chunks(count: int) -> list[Chunk]:
    """Build ``count`` chunks of ~80 words across ``count // 10`` sources.

    Args:
        count (int): How many chunks.

    Returns:
        list[Chunk]: The chunks.
    """
    return [
        Chunk(text=_text(80, i), source=f"doc{i // 10}.pdf", index=i % 10)
        for i in range(count)
    ]


async def _chunking(sizes: tuple[int, ...], operations: int) -> list[OpResult]:
    """Measure ``chunk_text`` per input size.

    Args:
        sizes (tuple[int, ...]): Input sizes in words.
        operations (int): Calls per row at the smallest size.

    Returns:
        list[OpResult]: One row per size.
    """
    results: list[OpResult] = []
    for words in sizes:
        text = _text(words, words)

        async def chunk(index: int, text: str = text) -> object:
            """Chunk the text once.

            Args:
                index (int): Operation index (unused).
                text (str): The input.

            Returns:
                object: The chunks.
            """
            return chunk_text(text, source="bench.txt", max_chars=2000, overlap=200)

        n = max(20, operations * sizes[0] // words)
        results.append(
            await bench_op(
                AREA,
                f"chunk_text_{len(text) // 1024}KiB",
                chunk,
                operations=n,
                warmup=min(20, n),
                note=f"{len(text)} chars, max_chars=2000, overlap=200",
            )
        )
    return results


async def _vector_store(sizes: tuple[int, ...], operations: int) -> list[OpResult]:
    """Measure ``InMemoryVectorStore.search`` and per-source ``add``.

    Args:
        sizes (tuple[int, ...]): Stored chunk counts.
        operations (int): Searches per row at the smallest size.

    Returns:
        list[OpResult]: A search row and an incremental-add row per size.
    """
    results: list[OpResult] = []
    query = _vector("consulta de pagamento por pix")
    for count in sizes:
        chunks = _chunks(count)
        vectors = [_vector(c.text) for c in chunks]
        store = InMemoryVectorStore()
        await store.add(chunks, vectors)

        async def search(index: int, store: InMemoryVectorStore = store) -> object:
            """Search the store once.

            Args:
                index (int): Operation index (unused).
                store (InMemoryVectorStore): The filled store.

            Returns:
                object: The top chunks.
            """
            return await store.search(query, top_k=5)

        n = max(10, operations * sizes[0] // count)
        results.append(
            await bench_op(
                AREA,
                f"vector_store_search_n{count}",
                search,
                operations=n,
                warmup=min(5, n),
                note=f"InMemoryVectorStore, dim {DIM}, top_k=5",
            )
        )
        growing = InMemoryVectorStore()

        async def add_source(
            index: int,
            growing: InMemoryVectorStore = growing,
            chunks: list[Chunk] = chunks,
            vectors: list[list[float]] = vectors,
        ) -> object:
            """Add the next source's 10 chunks to a growing store.

            Args:
                index (int): Source index.
                growing (InMemoryVectorStore): The store being filled.
                chunks (list[Chunk]): All chunks.
                vectors (list[list[float]]): Their vectors.

            Returns:
                object: ``None``.
            """
            start = index * PER_SOURCE
            await growing.add(
                chunks[start : start + PER_SOURCE], vectors[start : start + PER_SOURCE]
            )
            return None

        results.append(
            await bench_op(
                AREA,
                f"vector_store_add_by_source_to_n{count}",
                add_source,
                operations=count // PER_SOURCE,
                warmup=0,
                note=f"one add() per source of {PER_SOURCE} chunks until {count}",
            )
        )
    return results


async def _hybrid(sizes: tuple[int, ...], operations: int) -> list[OpResult]:
    """Measure ``HybridRetriever`` search (dense + BM25 + RRF).

    Args:
        sizes (tuple[int, ...]): Indexed chunk counts.
        operations (int): Searches per row at the smallest size.

    Returns:
        list[OpResult]: An index row and a search row per size.
    """
    results: list[OpResult] = []
    for count in sizes:
        chunks = _chunks(count)
        retriever = HybridRetriever(FakeEmbedder(), InMemoryVectorStore())

        async def index_all(
            index: int, retriever: HybridRetriever = retriever, chunks: Any = chunks
        ) -> object:
            """Index every chunk in one call.

            Args:
                index (int): Operation index (unused).
                retriever (HybridRetriever): The retriever.
                chunks (Any): The chunks.

            Returns:
                object: How many were indexed.
            """
            return await retriever.index(chunks)

        results.append(
            await bench_op(
                AREA,
                f"hybrid_index_n{count}",
                index_all,
                operations=3,
                warmup=0,
                note="fake embedder + BM25Okapi rebuild",
            )
        )

        async def search(index: int, retriever: HybridRetriever = retriever) -> object:
            """Run one hybrid search.

            Args:
                index (int): Operation index (unused).
                retriever (HybridRetriever): The indexed retriever.

            Returns:
                object: The fused chunks.
            """
            return await retriever.search("boleto pix pagamento atrasado", top_k=5)

        n = max(10, operations * sizes[0] // count)
        results.append(
            await bench_op(
                AREA,
                f"hybrid_search_n{count}",
                search,
                operations=n,
                warmup=min(5, n),
                note="fake embedder, candidates=20, top_k=5",
            )
        )
    return results


async def _small_helpers(operations: int) -> list[OpResult]:
    """Measure fusion, context building, token budgeting, fuzzy, cache, redaction.

    Args:
        operations (int): Calls per row.

    Returns:
        list[OpResult]: One row per helper and size.
    """
    results: list[OpResult] = []
    rankings = [[f"id{(i * 7 + j) % 500}" for i in range(100)] for j in range(3)]
    chunks = _chunks(20)
    tokenizer = SplitTokenizer()
    names = [_name(i) for i in range(10_000)]
    fuzzy: FuzzyIndex[int] = FuzzyIndex((name, i) for i, name in enumerate(names))
    cache = InMemoryEmbeddingCache(max_entries=1000)
    vector = _vector("x")
    policy = RedactionPolicy()
    log_line = (
        "user joao@example.com paid with token=abc123 Bearer eyJhbGciOiJIUzI1NiJ9."
        "eyJzdWIiOiIxIn0.sig and password=hunter2 " * 4
    )
    payload: dict[str, object] = {
        "user": {"email": "a@b.com", "password": "x", "profile": {"token": "t"}},
        "items": [{"id": i, "secret": "s", "name": "n"} for i in range(20)],
    }

    async def rrf(index: int) -> object:
        """Fuse three rankings of 100 ids.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The fused ids.
        """
        return reciprocal_rank_fusion(rankings)

    async def context(index: int) -> object:
        """Render 20 chunks into a prompt context.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The context string.
        """
        return build_context("como pagar o boleto?", chunks)

    async def fuzzy_search(index: int) -> object:
        """Search a 10k-name index with a typo.

        Args:
            index (int): Operation index, picks the name.

        Returns:
            object: The matches.
        """
        name = names[index % len(names)]
        return fuzzy.search(name[:-1] + "x", limit=5, cutoff=0.8)

    async def cache_cycle(index: int) -> object:
        """Set a key and read it back on a 1000-entry LRU.

        Args:
            index (int): Operation index, part of the key.

        Returns:
            object: The vector.
        """
        cache.set(f"k{index}", vector)
        return cache.get(f"k{index}")

    async def redact_text(index: int) -> object:
        """Redact one log line with secrets in it.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The redacted text.
        """
        return policy.redact_text(log_line)

    async def redact_value(index: int) -> object:
        """Redact a nested payload.

        Args:
            index (int): Operation index (unused).

        Returns:
            object: The redacted copy.
        """
        return policy.redact_value(payload)

    rows: list[tuple[str, Any, str]] = [
        ("rrf_3x100", rrf, "3 rankings of 100 ids"),
        ("build_context_20", context, "20 chunks of ~80 words"),
        ("fuzzy_search_10k", fuzzy_search, "FuzzyIndex of 10k names, one typo"),
        ("embedding_cache_set_get", cache_cycle, "InMemoryEmbeddingCache LRU 1000"),
        ("redact_text", redact_text, f"{len(log_line)} chars, default policy"),
        ("redact_value", redact_value, "nested dict, 20 items"),
    ]
    for turns in (10, 100, 1000):
        messages = [
            {"role": "user" if i % 2 else "assistant", "content": _text(40, i)}
            for i in range(turns)
        ]

        async def count(index: int, messages: Any = messages) -> object:
            """Count the tokens of the history.

            Args:
                index (int): Operation index (unused).
                messages (Any): The history.

            Returns:
                object: The count.
            """
            return count_message_tokens(messages, tokenizer)

        async def truncate(index: int, messages: Any = messages) -> object:
            """Trim the history to 2000 tokens.

            Args:
                index (int): Operation index (unused).
                messages (Any): The history.

            Returns:
                object: The trimmed history.
            """
            return truncate_messages(messages, 2000, tokenizer)

        rows.append((f"count_message_tokens_{turns}", count, f"{turns} turns"))
        rows.append((f"truncate_messages_{turns}", truncate, f"{turns} turns -> 2000"))
    for name, operation, note in rows:
        n = operations
        if name.endswith("_1000"):
            n = max(10, operations // 100)
        elif name.endswith("_100"):
            n = max(100, operations // 4)
        results.append(
            await bench_op(
                AREA, name, operation, operations=n, warmup=min(50, n // 4), note=note
            )
        )
    return results


async def run(env: Mapping[str, str], quick: bool) -> list[OpResult]:
    """Run the AI suite.

    Args:
        env (Mapping[str, str]): Unused; the suite needs no service.
        quick (bool): Small N and sizes.

    Returns:
        list[OpResult]: Every row.
    """
    chunk_sizes = (2_000, 20_000) if quick else (2_000, 20_000, 200_000)
    store_sizes = (200, 1_000) if quick else (1_000, 5_000)
    small = 2_000 if quick else 50_000
    results = await _chunking(chunk_sizes, 200 if quick else 2_000)
    results.extend(await _vector_store(store_sizes, 50 if quick else 500))
    results.extend(await _hybrid(store_sizes, 50 if quick else 500))
    results.extend(await _small_helpers(small))
    return results


SUITES: list[Suite] = [
    Suite(
        name="ai_cpu",
        area=AREA,
        description="Chunking, in-memory vector store, hybrid RAG, tokens, redaction",
        runner="scripts.bench.suites.ai:run",
    ),
]
"""Suites of this area."""

__all__: list[str] = ["SUITES", "run"]
