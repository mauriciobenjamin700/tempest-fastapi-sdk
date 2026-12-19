"""``document_part`` goes out in each provider's own shape, or not at all.

Every test drives an ``httpx.MockTransport``. What is pinned is the request
body each generator builds from a :func:`document_part` — the Anthropic
``document`` block of
https://platform.claude.com/docs/en/build-with-claude/pdf-support and the
OpenAI Chat Completions ``file`` part of
https://developers.openai.com/api/docs/guides/pdf-files — and that the
providers without documented PDF input refuse it before any request. No live
provider is called: whether a provider answers the request well is not
measured here.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.genai import (
    OpenAICompatGenerator,
    document_part,
)
from tempest_fastapi_sdk.settings import HostedGenAISettings
from tempest_fastapi_sdk.utils.http_client import RetryPolicy

NO_RETRY: RetryPolicy = RetryPolicy(max_attempts=1)

PDF: bytes = b"%PDF-1.7\n%fake agenda\n%%EOF"


CHAT_REPLY: dict[str, Any] = {
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": "ok"},
        },
    ],
    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
}


class Recorder:
    """Records each request and answers with one scripted JSON body.

    Attributes:
        requests (list[httpx.Request]): Every request, in order.
    """

    def __init__(self, payload: dict[str, Any]) -> None:
        """Build the recorder.

        Args:
            payload (dict[str, Any]): The JSON body of every response.
        """
        self.requests: list[httpx.Request] = []
        self.payload: dict[str, Any] = payload

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Record the request and answer it.

        Args:
            request (httpx.Request): The outgoing request.

        Returns:
            httpx.Response: The scripted response.
        """
        self.requests.append(request)
        return httpx.Response(200, json=self.payload)

    def body(self) -> dict[str, Any]:
        """Decode the last request body.

        Returns:
            dict[str, Any]: The JSON body.
        """
        decoded: dict[str, Any] = json.loads(self.requests[-1].content)
        return decoded


def pdf_messages(filename: str | None = "agenda.pdf") -> list[dict[str, Any]]:
    """Build one user turn carrying the PDF and a question.

    Args:
        filename (str | None): The filename passed to ``document_part``.

    Returns:
        list[dict[str, Any]]: The conversation.
    """
    return [
        {
            "role": "user",
            "content": [
                document_part(PDF, filename=filename),
                {"type": "text", "text": "List the events."},
            ],
        },
    ]


class TestProvidersWithoutDocuments:
    @pytest.mark.parametrize("provider", ["google", "deepseek"])
    async def test_settings_kwargs_refuse_too(self, provider: str) -> None:
        settings = HostedGenAISettings(
            GOOGLE_API_KEY="AIza",
            GOOGLE_MODEL="gemini-test",
            DEEPSEEK_API_KEY="sk-test",
        )
        kwargs = (
            settings.gemini_kwargs()
            if provider == "google"
            else settings.deepseek_kwargs()
        )
        assert kwargs["accepts_documents"] is False
        rec = Recorder(CHAT_REPLY)
        gen = OpenAICompatGenerator(
            **kwargs,
            transport=httpx.MockTransport(rec),
            retry_policy=NO_RETRY,
        )
        with pytest.raises(ValueError, match="no PDF input"):
            await gen.chat(pdf_messages())
        assert rec.requests == []
