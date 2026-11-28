"""Tests for single-pass streaming with tools (``ToolStreamingBackend``).

``AIChatPipeline.stream`` with tools used to resolve them with a
non-streamed ``chat_with_tools`` loop and then generate the answer again with
``stream_chat`` — two generations per turn, the second without the tool
specs (a model that still wanted a tool wrote a call Ollama failed to
parse). These pin each backend streaming the one generation with tools
attached, the pipeline running tools between single passes, the text-call
holdback, the iteration cap and the fallback.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from tempest_fastapi_sdk.genai import (
    AIChatPipeline,
    ChatStreamEvent,
    OllamaGenerator,
    OpenAICompatGenerator,
    StreamTextDelta,
    StreamToolCalls,
    Tool,
    ToolStreamingBackend,
)
from tempest_fastapi_sdk.testing.fakes.genai import (
    FakeTextBackend,
    FakeToolStreamingBackend,
)
from tempest_fastapi_sdk.utils.http_client import HTTPClient

CONVERSATION: list[dict[str, Any]] = [
    {"role": "system", "content": "Use as ferramentas."},
    {"role": "user", "content": "Que horas são?"},
]

CLOCK_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "hora",
        "description": "Hora atual.",
        "parameters": {"type": "object", "properties": {}},
    },
}


class ClockRecorder:
    """Records the arguments each ``hora`` call received.

    Attributes:
        calls (list[dict[str, Any]]): Arguments of each call, in order.
    """

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[dict[str, Any]] = []

    async def handle(self, arguments: dict[str, Any]) -> str:
        """Answer the time.

        Args:
            arguments (dict[str, Any]): The call's arguments.

        Returns:
            str: A fixed time.
        """
        self.calls.append(arguments)
        return "10:30"

    def tool(self) -> Tool:
        """Build the ``hora`` tool bound to this recorder.

        Returns:
            Tool: The tool.
        """
        return Tool(
            name="hora",
            description="Hora atual.",
            parameters={"type": "object", "properties": {}},
            handler=self.handle,
        )


def ndjson(*chunks: dict[str, Any]) -> str:
    """Encode chunks as Ollama's newline-delimited stream.

    Args:
        *chunks (dict[str, Any]): The stream objects.

    Returns:
        str: One JSON object per line.
    """
    return "\n".join(json.dumps(chunk) for chunk in chunks)


async def collect(events: AsyncIterator[ChatStreamEvent]) -> list[ChatStreamEvent]:
    """Drain a tool stream into a list.

    Args:
        events (AsyncIterator[ChatStreamEvent]): The stream.

    Returns:
        list[ChatStreamEvent]: Every event, in order.
    """
    return [event async for event in events]


async def reply_of(pipeline: AIChatPipeline) -> str:
    """Stream one pipeline turn and join the pieces.

    Args:
        pipeline (AIChatPipeline): The pipeline.

    Returns:
        str: The streamed reply.
    """
    pieces = [
        piece
        async for piece in pipeline.stream(
            user_id=None, chat_id="c1", content="Que horas são?"
        )
    ]
    return "".join(pieces)


class TestProtocol:
    """Who implements ``ToolStreamingBackend``."""

    def test_the_hosted_backends_and_the_fake_implement_it(self) -> None:
        """Ollama, the OpenAI wire and the testing fake stream with tools."""
        backends: list[object] = [
            OllamaGenerator("m"),
            OpenAICompatGenerator("m", api_key="k"),
            FakeToolStreamingBackend(),
        ]

        for backend in backends:
            assert isinstance(backend, ToolStreamingBackend), type(backend)

    def test_the_plain_fake_does_not(self) -> None:
        """``FakeTextBackend`` keeps the old path for its consumers."""
        assert not isinstance(FakeTextBackend(), ToolStreamingBackend)


class TestOllama:
    """``OllamaGenerator.stream_chat_with_tools`` streams ``/api/chat``."""

    async def test_sends_tools_streams_text_and_closes_with_the_calls(
        self,
    ) -> None:
        """Text arrives as deltas; the tool calls come once, at the end."""
        seen: list[httpx.Request] = []
        call = {"function": {"name": "hora", "arguments": {}}}
        body = ndjson(
            {"message": {"role": "assistant", "thinking": "hmm"}, "done": False},
            {"message": {"role": "assistant", "content": "Vou ver"}, "done": False},
            {
                "message": {"role": "assistant", "content": "", "tool_calls": [call]},
                "done": False,
            },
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
            "gpt-oss:20b", http_client=client, num_ctx=16384, think="low"
        )
        events = await collect(gen.stream_chat_with_tools(CONVERSATION, [CLOCK_SPEC]))
        await client.aclose()

        assert events == [StreamTextDelta("Vou ver"), StreamToolCalls([call])]
        sent = json.loads(seen[0].content)
        assert str(seen[0].url).endswith("/api/chat")
        assert sent["stream"] is True
        assert sent["tools"] == [CLOCK_SPEC]
        assert sent["messages"] == CONVERSATION
        assert sent["options"]["num_ctx"] == 16384
        assert sent["think"] == "low"

    async def test_a_reply_without_tools_has_no_calls_event(self) -> None:
        """A plain answer is only text."""
        body = ndjson(
            {"message": {"role": "assistant", "content": "São 10h"}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True},
        )
        client = HTTPClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, text=body)
            )
        )
        gen = OllamaGenerator("m", http_client=client)
        events = await collect(gen.stream_chat_with_tools(CONVERSATION, [CLOCK_SPEC]))
        await client.aclose()

        assert events == [StreamTextDelta("São 10h")]


class TestOpenAICompat:
    """``OpenAICompatGenerator.stream_chat_with_tools`` merges SSE fragments."""

    async def test_merges_tool_call_fragments_by_index(self) -> None:
        """Name and id from the first piece, arguments concatenated."""
        seen: list[dict[str, Any]] = []
        lines = [
            {"choices": [{"delta": {"content": "Um momento."}}]},
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "hora", "arguments": '{"fu'},
                                }
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "function": {"arguments": 'so": "BR"}'}},
                                {
                                    "index": 1,
                                    "id": "call_2",
                                    "function": {"name": "hora", "arguments": "{}"},
                                },
                            ]
                        }
                    }
                ]
            },
        ]
        events_body = (
            "".join(f"data: {json.dumps(line)}\n\n" for line in lines)
            + "data: [DONE]\n"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            """Record the body and answer with the canned events.

            Args:
                request (httpx.Request): The outgoing request.

            Returns:
                httpx.Response: The SSE body.
            """
            seen.append(json.loads(request.content))
            return httpx.Response(200, content=events_body.encode())

        gen = OpenAICompatGenerator(
            "gpt-oss:20b",
            api_key="k",
            base_url="https://x.test/v1",
            transport=httpx.MockTransport(handler),
        )
        events = await collect(gen.stream_chat_with_tools(CONVERSATION, [CLOCK_SPEC]))

        assert events[0] == StreamTextDelta("Um momento.")
        assert events[1] == StreamToolCalls(
            [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "hora", "arguments": '{"fuso": "BR"}'},
                },
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {"name": "hora", "arguments": "{}"},
                },
            ]
        )
        assert seen[0]["stream"] is True
        assert seen[0]["tools"] == [CLOCK_SPEC]


class TestPipeline:
    """``AIChatPipeline.stream`` runs tools between single passes."""

    async def test_a_turn_without_tools_is_one_generation(self) -> None:
        """No second generation when the model answers directly."""
        backend = FakeToolStreamingBackend()
        backend.queue("São dez e meia.")
        clock = ClockRecorder()
        pipeline = AIChatPipeline(backend, tools=[clock.tool()])

        reply = await reply_of(pipeline)

        assert reply == "São dez e meia."
        assert backend.calls == ["stream_chat_with_tools"]
        assert backend.tool_specs == [[clock.tool().to_spec()]]
        assert clock.calls == []

    async def test_a_tool_runs_and_the_next_step_streams(self) -> None:
        """Text before the call reaches the client; the result feeds step 2."""
        backend = FakeToolStreamingBackend()
        backend.queue_tool_calls(
            {"function": {"name": "hora", "arguments": '{"fuso": "BR"}'}},
            preface="Vou ver.",
        )
        backend.queue("São 10:30.")
        clock = ClockRecorder()
        pipeline = AIChatPipeline(backend, tools=[clock.tool()])

        reply = await reply_of(pipeline)

        assert reply == "Vou ver.São 10:30."
        assert clock.calls == [{"fuso": "BR"}]
        assert backend.calls == [
            "stream_chat_with_tools",
            "stream_chat_with_tools",
        ]
        step_two = backend.conversations[1]
        assert step_two[-1] == {"role": "tool", "content": "10:30"}
        assert step_two[-2]["content"] == "Vou ver."
        assert step_two[-2]["tool_calls"][0]["function"]["name"] == "hora"

    async def test_a_tool_call_written_as_json_text_is_run_not_shown(
        self,
    ) -> None:
        """Text opening with ``{`` is held and parsed as a call."""
        backend = FakeToolStreamingBackend()
        backend.queue('{"name": "hora", "arguments": {}}')
        backend.queue("Agora: 10:30.")
        clock = ClockRecorder()
        pipeline = AIChatPipeline(backend, tools=[clock.tool()])

        reply = await reply_of(pipeline)

        assert reply == "Agora: 10:30."
        assert clock.calls == [{}]

    async def test_held_json_that_is_not_a_call_is_yielded(self) -> None:
        """A reply that merely starts with ``{`` still reaches the client."""
        backend = FakeToolStreamingBackend()
        backend.queue('{"chave": 1} é um objeto JSON.')
        pipeline = AIChatPipeline(backend, tools=[ClockRecorder().tool()])

        reply = await reply_of(pipeline)

        assert reply == '{"chave": 1} é um objeto JSON.'

    async def test_the_iteration_cap_ends_with_a_tool_less_answer(self) -> None:
        """After ``max_tool_iterations`` tool steps, ``stream_chat`` answers."""
        backend = FakeToolStreamingBackend()
        call = {"function": {"name": "hora", "arguments": {}}}
        backend.queue_tool_calls(call)
        backend.queue_tool_calls(call)
        backend.queue("Fim.")
        clock = ClockRecorder()
        pipeline = AIChatPipeline(backend, tools=[clock.tool()], max_tool_iterations=2)

        reply = await reply_of(pipeline)

        assert reply == "Fim."
        assert len(clock.calls) == 2
        assert backend.calls == [
            "stream_chat_with_tools",
            "stream_chat_with_tools",
            "stream_chat",
        ]

    async def test_invalid_arguments_become_an_error_result(self) -> None:
        """Malformed JSON arguments are reported to the model, not raised."""
        backend = FakeToolStreamingBackend()
        backend.queue_tool_calls({"function": {"name": "hora", "arguments": "{oops"}})
        backend.queue("Desculpe.")
        clock = ClockRecorder()
        pipeline = AIChatPipeline(backend, tools=[clock.tool()])

        reply = await reply_of(pipeline)

        assert reply == "Desculpe."
        assert clock.calls == []
        tool_turn = backend.conversations[1][-1]
        assert tool_turn["role"] == "tool"
        assert "invalid arguments" in tool_turn["content"]

    async def test_a_backend_without_tool_streaming_keeps_the_old_path(
        self,
    ) -> None:
        """``FakeTextBackend`` (no ``chat_with_tools``) streams once."""
        backend = FakeTextBackend()
        backend.queue("Olá.")
        pipeline = AIChatPipeline(backend, tools=[ClockRecorder().tool()])

        reply = await reply_of(pipeline)

        assert reply == "Olá."
        assert backend.calls == ["stream_chat"]
