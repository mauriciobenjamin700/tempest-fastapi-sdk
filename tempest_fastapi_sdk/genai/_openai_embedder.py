"""Embeddings over an OpenAI-compatible ``/embeddings`` endpoint.

Split out of :mod:`tempest_fastapi_sdk.genai.openai_compat`, which re-exports
:class:`OpenAICompatEmbedder`; import it from there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx

from tempest_fastapi_sdk.genai._openai_wire import DEFAULT_OPENAI_URL
from tempest_fastapi_sdk.genai.hosted import raise_for_hosted_status

if TYPE_CHECKING:
    from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy


class OpenAICompatEmbedder:
    """Embeddings over an OpenAI-compatible ``/embeddings`` endpoint.

    Satisfies :class:`~tempest_fastapi_sdk.genai.rag.SupportsEmbed`, so it
    takes the place of :class:`~tempest_fastapi_sdk.genai.OllamaEmbedder` in
    a :class:`~tempest_fastapi_sdk.genai.rag.Retriever`. The request and
    response shapes are the ``CreateEmbeddingRequest`` /
    ``CreateEmbeddingResponse`` schemas of the official OpenAPI document
    (https://github.com/openai/openai-openapi): ``input`` is a list of at most
    2048 strings, and each returned item carries its ``index``.

    Models trained with task prefixes (``nomic-embed-text``, the e5
    family) embed better when queries and corpus passages are marked apart;
    pass the model's prefixes (``**NOMIC_EMBED_TEXT_PREFIXES``) and the RAG
    stores route queries through :meth:`embed_query` and indexed text
    through :meth:`embed_passages`, exactly as with
    :class:`~tempest_fastapi_sdk.genai.OllamaEmbedder`. With the default
    empty prefixes both are :meth:`embed`, so nothing changes.

    Attributes:
        model (str): The embedding model id.
        base_url (str): API root, without a trailing slash.
        dimensions (int | None): Requested vector size, for models that
            accept one.
        query_prefix (str): Prepended by :meth:`embed_query`.
        passage_prefix (str): Prepended by :meth:`embed_passages`.
    """

    def __init__(
        self,
        model: str,
        *,
        api_key: str,
        base_url: str = DEFAULT_OPENAI_URL,
        timeout: float = 60.0,
        dimensions: int | None = None,
        extra_headers: dict[str, str] | None = None,
        http_client: HTTPClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_policy: RetryPolicy | None = None,
        provider: str = "openai-compatible",
        query_prefix: str = "",
        passage_prefix: str = "",
    ) -> None:
        """Configure the client. No network call happens here.

        Args:
            model (str): Embedding model id, e.g. ``"text-embedding-3-small"``
                (the example the OpenAI spec uses).
            api_key (str): Bearer token. Empty raises here.
            base_url (str): API root; ``/embeddings`` is appended.
            timeout (float): Per-request HTTP timeout in seconds.
            dimensions (int | None): Sent as ``dimensions`` when set.
            extra_headers (dict[str, str] | None): Headers added to every
                request; ``Authorization`` always comes from ``api_key``.
            http_client (HTTPClient | None): An injected client; one is
                created lazily and owned by this instance when ``None``.
            transport (httpx.AsyncBaseTransport | None): Transport for the
                lazily-created client (tests). Ignored with ``http_client``.
            retry_policy (RetryPolicy | None): Retry configuration for the
                lazily-created client; ``None`` uses the ``HTTPClient``
                defaults.
            provider (str): Label carried by the errors this raises.
            query_prefix (str): Text prepended to every input of
                :meth:`embed_query`; ``nomic-embed-text`` wants
                ``"search_query: "``. :meth:`embed` never applies it.
            passage_prefix (str): Text prepended to every input of
                :meth:`embed_passages`; ``nomic-embed-text`` wants
                ``"search_document: "``.

        Raises:
            ValueError: When ``api_key`` is empty.
        """
        if not api_key:
            raise ValueError(
                "OpenAICompatEmbedder requires an api_key; it was empty.",
            )
        self.query_prefix: str = query_prefix
        self.passage_prefix: str = passage_prefix
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.dimensions = dimensions
        self.provider = provider
        self._api_key = api_key
        self._extra_headers = dict(extra_headers or {})
        self._client: HTTPClient | None = http_client
        self._owns_client: bool = http_client is None
        self._transport = transport
        self._retry_policy = retry_policy

    def _http(self) -> HTTPClient:
        """Return the HTTP client, creating an owned one on first use.

        Returns:
            HTTPClient: The resilient client used for API requests.
        """
        if self._client is None:
            from tempest_fastapi_sdk.utils.http_client import HTTPClient

            self._client = HTTPClient(
                timeout=self.timeout,
                transport=self._transport,
                retry_policy=self._retry_policy,
            )
        return self._client

    def unload(self) -> None:
        """No-op unload hook, for the registry's ``Unloadable`` protocol."""
        return None

    async def aclose(self) -> None:
        """Close the HTTP client when this instance owns it."""
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def embed_query(
        self,
        texts: str | list[str],
        *,
        batch_size: int = 256,
    ) -> list[list[float]]:
        """Embed search queries, prepending ``query_prefix`` to each one.

        The RAG stores call this for the query side when the embedder has
        it.

        Args:
            texts (str | list[str]): A single query or a list of queries.
            batch_size (int): Texts per request (see :meth:`embed`).

        Returns:
            list[list[float]]: One vector per query, in input order.
        """
        items = [texts] if isinstance(texts, str) else list(texts)
        return await self.embed(
            [f"{self.query_prefix}{text}" for text in items],
            batch_size=batch_size,
        )

    async def embed_passages(
        self,
        texts: str | list[str],
        *,
        batch_size: int = 256,
    ) -> list[list[float]]:
        """Embed corpus passages, prepending ``passage_prefix`` to each one.

        The RAG stores call this for the text they index when the embedder
        has it.

        Args:
            texts (str | list[str]): A single passage or a list of passages.
            batch_size (int): Texts per request (see :meth:`embed`).

        Returns:
            list[list[float]]: One vector per passage, in input order.
        """
        items = [texts] if isinstance(texts, str) else list(texts)
        return await self.embed(
            [f"{self.passage_prefix}{text}" for text in items],
            batch_size=batch_size,
        )

    async def embed(
        self,
        texts: str | list[str],
        *,
        batch_size: int = 256,
    ) -> list[list[float]]:
        """Embed one or many texts into vectors.

        Args:
            texts (str | list[str]): A single text or a list of texts.
            batch_size (int): Texts per request, at most 2048 (the spec's
                ``maxItems`` for ``input``).

        Returns:
            list[list[float]]: One vector per input text, in input order —
            ordered by the returned ``index``, not by arrival. ``[]`` for
            empty input.

        Raises:
            ValueError: When ``batch_size`` is outside ``1..2048``.
            HostedAPIError: A typed subclass for any error status.
        """
        if not 1 <= batch_size <= 2048:
            raise ValueError("batch_size must be between 1 and 2048")
        items = [texts] if isinstance(texts, str) else list(texts)
        if not items:
            return []
        headers = dict(self._extra_headers)
        headers["Authorization"] = f"Bearer {self._api_key}"
        vectors: list[list[float]] = []
        for start in range(0, len(items), batch_size):
            batch = items[start : start + batch_size]
            body: dict[str, Any] = {"model": self.model, "input": batch}
            if self.dimensions is not None:
                body["dimensions"] = self.dimensions
            response = await self._http().post(
                f"{self.base_url}/embeddings",
                json=body,
                headers=headers,
            )
            raise_for_hosted_status(self.provider, response)
            data: list[dict[str, Any]] = response.json().get("data") or []
            ordered = sorted(data, key=lambda item: int(item.get("index", 0)))
            vectors.extend(
                [float(x) for x in item.get("embedding") or []] for item in ordered
            )
        return vectors
