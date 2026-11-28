"""Tests for messages-mode streaming (``ChatStreamingBackend.stream_chat``).

``TextBackend.stream`` takes one prompt, so ``AIChatPipeline.stream`` used to
flatten the conversation and the model lost the ``system`` role and the turn
structure. These pin the new path on every backend that implements it, the
pipeline choosing it, and the flattened fallback for backends without it.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.genai import (
    AIChatPipeline,
    AnthropicGenerator,
    ChatStreamingBackend,
    HostedAuthenticationError,
    OllamaError,
    OllamaGenerator,
    OpenAICompatGenerator,
    TextGenerator,
)
from tempest_fastapi_sdk.testing.fakes.genai import FakeTextBackend
from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy

NO_RETRY: RetryPolicy = RetryPolicy(max_attempts=1)

CONVERSATION: list[dict[str, Any]] = [
    {"role": "system", "content": "Responda em português."},
    {"role": "user", "content": "Oi"},
    {"role": "assistant", "content": "Olá!"},
    {"role": "user", "content": "Tudo bem?"},
]


class PromptOnlyGenerator:
    """A generator that can only stream a prompt (no ``stream_chat``).

    Attributes:
        prompts (list[str]): Every prompt :meth:`stream` received.
    """

    def __init__(self) -> None:
        """Start with no prompts recorded."""
        self.prompts: list[str] = []

    async def generate(self, prompt: str, *, config: Any = None) -> str:
        """Return a fixed completion.

        Args:
            prompt (str): Ignored.
            config (Any): Ignored.

        Returns:
            str: ``"g"``.
        """
        return "g"

    async def chat(self, messages: list[dict[str, Any]], *, config: Any = None) -> str:
        """Return a fixed reply.

        Args:
            messages (list[dict[str, Any]]): Ignored.
            config (Any): Ignored.

        Returns:
            str: ``"c"``.
        """
        return "c"

    async def stream(self, prompt: str, *, config: Any = None) -> AsyncIterator[str]:
        """Record the prompt and stream a fixed reply.

        Args:
            prompt (str): The flattened prompt.
            config (Any): Ignored.

        Yields:
            str: Two pieces.
        """
        self.prompts.append(prompt)
        for piece in ("ok", "!"):
            yield piece


def ndjson(*chunks: dict[str, Any]) -> str:
    """Encode chunks as Ollama's newline-delimited stream.

    Args:
        *chunks (dict[str, Any]): The stream objects.

    Returns:
        str: One JSON object per line.
    """
    return "\n".join(json.dumps(chunk) for chunk in chunks)


class TestProtocol:
    """Who implements ``ChatStreamingBackend``."""

    def test_every_chat_backend_implements_it(self) -> None:
        """The SDK's chat generators and the testing fake stream messages."""
        backends: list[object] = [
            OllamaGenerator("m"),
            OpenAICompatGenerator("m", api_key="k"),
            AnthropicGenerator(api_key="sk-ant-test"),
            TextGenerator("m"),
            FakeTextBackend(),
        ]

        for backend in backends:
            assert isinstance(backend, ChatStreamingBackend), type(backend)

    def test_a_prompt_only_generator_does_not(self) -> None:
        """A generator with only ``stream`` stays on the fallback."""
        assert not isinstance(PromptOnlyGenerator(), ChatStreamingBackend)


class TestOllamaStreamChat:
    """``OllamaGenerator.stream_chat`` streams ``/api/chat``."""

    async def test_posts_the_conversation_and_yields_content_only(self) -> None:
        """The body keeps the roles; thinking stays out of the reply."""
        seen: list[httpx.Request] = []
        body = ndjson(
            {"message": {"role": "assistant", "thinking": "hmm"}, "done": False},
            {"message": {"role": "assistant", "content": "Tudo"}, "done": False},
            {"message": {"role": "assistant", "content": " ótimo"}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True},
        )

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the request and answer with the canned stream.

            Args:
                request (httpx.Request): The outgoing request.

            Returns:
                httpx.Response: The NDJSON body.
            """
            seen.append(request)
            return httpx.Response(200, text=body)

        client = HTTPClient(transport=httpx.MockTransport(handler))
        gen = OllamaGenerator(
            "gpt-oss:20b",
            http_client=client,
            num_ctx=16384,
            think="low",
            keep_alive="30m",
        )
        pieces = [piece async for piece in gen.stream_chat(CONVERSATION)]
        await client.aclose()

        assert pieces == ["Tudo", " ótimo"]
        assert str(seen[0].url) == "http://127.0.0.1:11434/api/chat"
        sent = json.loads(seen[0].content)
        assert sent["messages"] == CONVERSATION
        assert sent["stream"] is True
        assert sent["options"]["num_ctx"] == 16384
        assert sent["think"] == "low"
        assert sent["keep_alive"] == "30m"

    async def test_an_error_line_raises_after_the_pieces_already_sent(
        self,
    ) -> None:
        """A mid-stream ``error`` object fails the stream instead of ending it."""
        body = ndjson(
            {"message": {"role": "assistant", "content": "par"}, "done": False},
            {"error": "model ran out of memory"},
        )
        client = HTTPClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text=body)
            )
        )
        gen = OllamaGenerator("m", http_client=client)
        pieces: list[str] = []

        with pytest.raises(OllamaError):
            async for piece in gen.stream_chat(CONVERSATION):
                pieces.append(piece)
        await client.aclose()

        assert pieces == ["par"]


class TestOpenAICompatStreamChat:
    """``OpenAICompatGenerator.stream_chat`` streams ``/chat/completions``."""

    async def test_sends_the_messages_with_the_stream_flag(self) -> None:
        """The system turn reaches the server as its own message."""
        seen: list[dict[str, Any]] = []
        events = (
            'data: {"choices":[{"delta":{"content":"Tudo"}}]}\n'
            "\n"
            'data: {"choices":[{"delta":{"content":" bem"}}]}\n'
            "data: [DONE]\n"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the body and answer with the canned events.

            Args:
                request (httpx.Request): The outgoing request.

            Returns:
                httpx.Response: The SSE body.
            """
            seen.append(json.loads(request.content))
            return httpx.Response(200, content=events.encode())

        gen = OpenAICompatGenerator(
            "gpt-oss:20b",
            api_key="k",
            base_url="https://x.test/v1",
            transport=httpx.MockTransport(handler),
        )
        pieces = [piece async for piece in gen.stream_chat(CONVERSATION)]

        assert "".join(pieces) == "Tudo bem"
        assert seen[0]["messages"] == CONVERSATION
        assert seen[0]["stream"] is True

    async def test_a_refused_key_raises_the_typed_error(self) -> None:
        """A 401 opening the stream is a ``HostedAuthenticationError``."""
        gen = OpenAICompatGenerator(
            "m",
            api_key="k",
            base_url="https://x.test/v1",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    401, json={"error": {"message": "bad key"}}
                )
            ),
            retry_policy=NO_RETRY,
        )

        with pytest.raises(HostedAuthenticationError):
            async for _piece in gen.stream_chat(CONVERSATION):
                pass

    async def test_stream_still_sends_one_user_turn(self) -> None:
        """``stream(prompt)`` keeps its wire shape after the refactor."""
        seen: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the body and answer with the done sentinel.

            Args:
                request (httpx.Request): The outgoing request.

            Returns:
                httpx.Response: A body carrying only the sentinel.
            """
            seen.append(json.loads(request.content))
            return httpx.Response(200, content=b"data: [DONE]\n")

        gen = OpenAICompatGenerator(
            "m",
            api_key="k",
            base_url="https://x.test/v1",
            transport=httpx.MockTransport(handler),
        )
        _ = [piece async for piece in gen.stream("hi")]

        assert seen[0]["messages"] == [{"role": "user", "content": "hi"}]


class TestAnthropicStreamChat:
    """``AnthropicGenerator.stream_chat`` lifts the system turn."""

    async def test_system_goes_to_the_top_level_field(self) -> None:
        """The Messages API body carries ``system`` apart from the turns."""
        seen: list[dict[str, Any]] = []
        events = (
            "event: content_block_delta\n"
            'data: {"type":"content_block_delta","delta":'
            '{"type":"text_delta","text":"Oi"}}\n'
            "\n"
            "event: message_stop\n"
            'data: {"type":"message_stop"}\n'
        )

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the body and answer with the canned events.

            Args:
                request (httpx.Request): The outgoing request.

            Returns:
                httpx.Response: The SSE body.
            """
            seen.append(json.loads(request.content))
            return httpx.Response(200, content=events.encode())

        gen = AnthropicGenerator(
            api_key="sk-ant-test",
            transport=httpx.MockTransport(handler),
            retry_policy=NO_RETRY,
        )
        pieces = [piece async for piece in gen.stream_chat(CONVERSATION)]

        assert pieces == ["Oi"]
        assert seen[0]["stream"] is True
        assert "Responda em português." in json.dumps(
            seen[0]["system"], ensure_ascii=False
        )
        assert all(turn["role"] != "system" for turn in seen[0]["messages"])


class TestPipelineStream:
    """``AIChatPipeline.stream`` picks messages mode when it can."""

    async def test_streams_the_message_list_with_the_system_role(self) -> None:
        """The system prompt and the history arrive as separate turns."""
        backend = FakeTextBackend()
        backend.queue("Tudo ótimo")
        pipeline = AIChatPipeline(backend, base_system_prompt="Você é o Leviathan.")

        pieces = [
            piece
            async for piece in pipeline.stream(
                user_id=None,
                chat_id="c1",
                content="Tudo bem?",
                history=[
                    {"role": "user", "content": "Oi"},
                    {"role": "assistant", "content": "Olá!"},
                ],
            )
        ]

        assert "".join(pieces) == "Tudo ótimo"
        assert backend.calls == ["stream_chat"]
        sent = backend.conversations[0]
        assert sent[0]["role"] == "system"
        assert "Você é o Leviathan." in sent[0]["content"]
        assert [turn["role"] for turn in sent[1:]] == ["user", "assistant", "user"]
        assert sent[-1]["content"] == "Tudo bem?"

    async def test_falls_back_to_the_flattened_prompt(self) -> None:
        """A generator without ``stream_chat`` still streams, as one prompt."""
        generator = PromptOnlyGenerator()
        pipeline = AIChatPipeline(generator, base_system_prompt="Seja breve.")

        pieces = [
            piece
            async for piece in pipeline.stream(user_id=None, chat_id="c1", content="Oi")
        ]

        assert pieces == ["ok", "!"]
        assert len(generator.prompts) == 1
        assert "system: " in generator.prompts[0]
        assert "user: Oi" in generator.prompts[0]
