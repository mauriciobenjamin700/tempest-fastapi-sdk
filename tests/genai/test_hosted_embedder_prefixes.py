"""Tests for task prefixes on ``OpenAICompatEmbedder`` and ``reembed_all``.

``nomic-embed-text`` embeds better when queries and indexed passages are
marked apart; an OpenAI-wire server (tempest-ai) exposes the same model, so
the hosted embedder takes the same ``query_prefix``/``passage_prefix`` as
``OllamaEmbedder``. Switching the prefixes on moves every stored vector, so
the Chroma stores gain ``reembed_all`` to rebuild a collection in place.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.genai import NOMIC_EMBED_TEXT_PREFIXES, OpenAICompatEmbedder
from tempest_fastapi_sdk.genai.rag import ChatMemory, ChromaVectorStore
from tempest_fastapi_sdk.genai.rag.retriever import _embed_passages, _embed_query

_HAS_CHROMA: bool = importlib.util.find_spec("chromadb") is not None


class RecordingTransport:
    """Answers ``/embeddings`` with one vector per input, recording inputs.

    Attributes:
        inputs (list[list[str]]): The ``input`` of every request, in order.
    """

    def __init__(self) -> None:
        """Start with no requests recorded."""
        self.inputs: list[list[str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record the inputs and answer with unit vectors.

        Args:
            request (httpx.Request): The outgoing request.

        Returns:
            httpx.Response: An OpenAI embeddings response.
        """
        body: dict[str, Any] = json.loads(request.content)
        texts: list[str] = list(body["input"])
        self.inputs.append(texts)
        data = [
            {"object": "embedding", "index": index, "embedding": [1.0, 0.0, 0.0]}
            for index, _text in enumerate(texts)
        ]
        return httpx.Response(200, json={"object": "list", "data": data})


class CountingEmbedder:
    """A role-aware embedder that marks each vector with its call number.

    Attributes:
        passages (list[str]): Every passage embedded, in order.
        version (float): Written into each vector's first component.
    """

    def __init__(self, version: float) -> None:
        """Start empty.

        Args:
            version (float): Value of the first vector component.
        """
        self.passages: list[str] = []
        self.version: float = version

    async def embed(self, texts: str | list[str]) -> list[list[float]]:
        """Embed without a role.

        Args:
            texts (str | list[str]): The texts.

        Returns:
            list[list[float]]: One vector per text.
        """
        items = [texts] if isinstance(texts, str) else list(texts)
        return [[self.version, 1.0, 0.0] for _ in items]

    async def embed_query(self, texts: str | list[str]) -> list[list[float]]:
        """Embed queries.

        Args:
            texts (str | list[str]): The queries.

        Returns:
            list[list[float]]: One vector per query.
        """
        return await self.embed(texts)

    async def embed_passages(self, texts: str | list[str]) -> list[list[float]]:
        """Embed passages, recording them.

        Args:
            texts (str | list[str]): The passages.

        Returns:
            list[list[float]]: One vector per passage.
        """
        items = [texts] if isinstance(texts, str) else list(texts)
        self.passages.extend(items)
        return await self.embed(items)


def hosted(transport: RecordingTransport, **kwargs: Any) -> OpenAICompatEmbedder:
    """Build a hosted embedder over the recording transport.

    Args:
        transport (RecordingTransport): The recorder.
        **kwargs (Any): Extra constructor arguments.

    Returns:
        OpenAICompatEmbedder: The embedder.
    """
    return OpenAICompatEmbedder(
        "nomic-embed-text",
        api_key="k",
        base_url="https://x.test/v1",
        transport=httpx.MockTransport(transport),
        **kwargs,
    )


class TestHostedPrefixes:
    """Queries and passages carry their own prefix."""

    async def test_nomic_prefixes_mark_each_side(self) -> None:
        """``search_query:`` on queries, ``search_document:`` on passages."""
        transport = RecordingTransport()
        embedder = hosted(transport, **NOMIC_EMBED_TEXT_PREFIXES)

        await embedder.embed_query(["onde fica Brasília?"])
        await embedder.embed_passages("Brasília é a capital.")
        await embedder.embed(["sem papel"])

        assert transport.inputs == [
            ["search_query: onde fica Brasília?"],
            ["search_document: Brasília é a capital."],
            ["sem papel"],
        ]

    async def test_without_prefixes_nothing_changes(self) -> None:
        """The default empty prefixes send the text as ``embed`` would."""
        transport = RecordingTransport()
        embedder = hosted(transport)

        await embedder.embed_query("q")
        await embedder.embed_passages(["p"])

        assert transport.inputs == [["q"], ["p"]]

    async def test_the_rag_helpers_route_by_role(self) -> None:
        """Retriever and memory pick ``embed_query``/``embed_passages``."""
        transport = RecordingTransport()
        embedder = hosted(transport, **NOMIC_EMBED_TEXT_PREFIXES)

        await _embed_query(embedder, ["q"])
        await _embed_passages(embedder, ["p"])

        assert transport.inputs == [["search_query: q"], ["search_document: p"]]


@pytest.mark.skipif(not _HAS_CHROMA, reason="chromadb not installed")
class TestReembedAll:
    """Rebuilding a collection keeps ids, text and metadata."""

    async def test_chat_memory_reembeds_every_message(self) -> None:
        """Every row gets a vector from the new embedder; nothing else moves."""
        import chromadb

        client = chromadb.EphemeralClient(
            settings=chromadb.config.Settings(anonymized_telemetry=False)
        )
        name = f"reembed_{datetime.now(UTC).timestamp():.0f}"
        old = ChatMemory(CountingEmbedder(0.0), client=client, collection_name=name)
        stamp = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
        for index in range(5):
            await old.index(
                user_id="u1",
                chat_id="c1",
                message_id=f"m{index}",
                role="user",
                content=f"mensagem número {index}",
                created_at=stamp,
            )

        new_embedder = CountingEmbedder(1.0)
        memory = ChatMemory(new_embedder, client=client, collection_name=name)
        done = await memory.reembed_all(batch_size=2)

        assert done == 5
        assert sorted(new_embedder.passages) == sorted(
            f"mensagem número {index}" for index in range(5)
        )
        stored = client.get_collection(name).get(
            include=["embeddings", "metadatas", "documents"]
        )
        assert sorted(stored["ids"]) == [f"m{index}" for index in range(5)]
        assert all(vector[0] > 0.5 for vector in stored["embeddings"])
        assert all(meta["user_id"] == "u1" for meta in stored["metadatas"])

    async def test_vector_store_reembeds_with_the_given_embedder(self) -> None:
        """The store has no embedder of its own, so it takes one."""
        import chromadb

        from tempest_fastapi_sdk.genai.rag import Chunk

        client = chromadb.EphemeralClient(
            settings=chromadb.config.Settings(anonymized_telemetry=False)
        )
        name = f"store_{datetime.now(UTC).timestamp():.0f}"
        store = ChromaVectorStore(client=client, collection_name=name)
        chunks = [
            Chunk(source="doc", index=index, text=f"t{index}") for index in range(3)
        ]
        await store.add(chunks, [[0.0, 1.0, 0.0]] * 3)

        done = await store.reembed_all(CountingEmbedder(1.0))

        assert done == 3
        stored = client.get_collection(name).get(include=["embeddings"])
        assert all(vector[0] > 0.5 for vector in stored["embeddings"])

    async def test_a_batch_below_one_is_refused(self) -> None:
        """``batch_size`` must move the cursor."""
        memory = ChatMemory(CountingEmbedder(0.0), collection_name="unused")

        with pytest.raises(ValueError, match="batch_size"):
            await memory.reembed_all(batch_size=0)
