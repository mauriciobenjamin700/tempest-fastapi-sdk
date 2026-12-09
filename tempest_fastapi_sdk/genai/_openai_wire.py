"""OpenAI wire-format helpers shared by the chat generator and the embedder.

Split out of :mod:`tempest_fastapi_sdk.genai.openai_compat`, which re-exports
every name here; import them from there. Pure functions over the wire
payloads, plus the default API root both classes point at.
"""

from __future__ import annotations

import json
from typing import Any

from tempest_fastapi_sdk.genai.completion import is_document_part
from tempest_fastapi_sdk.genai.hosted import sse_data

DEFAULT_OPENAI_URL: str = "https://api.openai.com/v1"
"""Where the wire format originates; override for any other provider.

The ``servers`` entry of the official OpenAPI document
(https://github.com/openai/openai-openapi).
"""


def _merge_tool_call_fragment(
    calls: dict[int, dict[str, Any]], fragment: dict[str, Any]
) -> None:
    """Fold one streamed ``delta.tool_calls`` fragment into the calls so far.

    The OpenAI spec streams a call in pieces keyed by ``index``: the first
    piece carries ``id``, ``type`` and ``function.name``, and
    ``function.arguments`` arrives as string fragments to concatenate.

    Args:
        calls (dict[int, dict[str, Any]]): Calls by ``index``, mutated.
        fragment (dict[str, Any]): One element of ``delta.tool_calls``.
    """
    index = int(fragment.get("index") or 0)
    call = calls.setdefault(
        index, {"type": "function", "function": {"name": "", "arguments": ""}}
    )
    if fragment.get("id"):
        call["id"] = fragment["id"]
    if fragment.get("type"):
        call["type"] = fragment["type"]
    function: dict[str, Any] = fragment.get("function") or {}
    if function.get("name"):
        call["function"]["name"] += str(function["name"])
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        call["function"]["arguments"] += arguments
    elif isinstance(arguments, dict):
        call["function"]["arguments"] = json.dumps(arguments)


def _sse_delta(line: str) -> str:
    """Extract the content delta from one server-sent-event line.

    The stream is ``data: {json}`` lines with a ``data: [DONE]`` sentinel and
    blank lines between events. Anything that is not a decodable data line
    yields nothing rather than raising: a keep-alive comment must not abort a
    generation.

    Args:
        line (str): One raw line from the response body.

    Returns:
        str: The delta content, or ``""`` when this line carries none.
    """
    decoded = sse_data(line)
    if decoded is None:
        return ""
    choices = decoded.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    return str(delta.get("content") or "")


def _carries_document(messages: list[dict[str, Any]]) -> bool:
    """Tell whether any turn's list ``content`` holds a ``file`` part.

    Args:
        messages (list[dict[str, Any]]): The conversation.

    Returns:
        bool: ``True`` when some turn carries a document part.
    """
    for message in messages:
        content = message.get("content")
        if isinstance(content, list) and any(map(is_document_part, content)):
            return True
    return False


def _wire_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bring tool-call history into the shape the OpenAI wire format requires.

    The spec types a tool call's ``arguments`` as a JSON **string** and
    requires ``type: "function"``; a conversation started on another backend
    (Ollama, ``AnthropicGenerator``) carries ``arguments`` as a dict and may
    omit ``type``. Turns without ``tool_calls`` are passed through as the
    same objects.

    Args:
        messages (list[dict[str, Any]]): The conversation.

    Returns:
        list[dict[str, Any]]: The conversation, with tool calls normalized.
    """
    out: list[dict[str, Any]] = []
    for message in messages:
        calls = message.get("tool_calls")
        if not calls:
            out.append(message)
            continue
        normalized: list[dict[str, Any]] = []
        for call in calls:
            function = dict(call.get("function") or {})
            arguments = function.get("arguments")
            if not isinstance(arguments, str):
                function["arguments"] = json.dumps(arguments or {})
            entry = dict(call)
            entry["type"] = entry.get("type") or "function"
            entry["function"] = function
            normalized.append(entry)
        out.append({**message, "tool_calls": normalized})
    return out
