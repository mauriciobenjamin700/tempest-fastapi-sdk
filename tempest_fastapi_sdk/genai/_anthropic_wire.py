"""Wire translation for the Anthropic Messages API: messages, tools, usage.

Split out of :mod:`tempest_fastapi_sdk.genai.anthropic`, which re-exports
every name here; import them from there. Pure functions over dicts, with no
network and no client state.
"""

from __future__ import annotations

import json
from typing import Any

from tempest_fastapi_sdk.genai.completion import is_document_part
from tempest_fastapi_sdk.genai.tokens import TokenUsage

_DATA_URL_PREFIX: str = "data:"
"""Prefix of an inline image URL, ``data:<media_type>;base64,<data>``."""


def _arguments(raw: Any) -> dict[str, Any]:
    """Decode tool-call arguments into the dict ``tool_use.input`` takes.

    Args:
        raw (Any): A dict, or the JSON string the OpenAI wire format uses.

    Returns:
        dict[str, Any]: The arguments; ``{}`` when they do not decode to an
        object.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
        except ValueError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _content_text(content: Any) -> str:
    """Flatten a turn's ``content`` to text.

    Args:
        content (Any): A string, ``None``, or a list of OpenAI-style parts.

    Returns:
        str: The text it carries.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return str(content)


def to_anthropic_image(part: dict[str, Any]) -> dict[str, Any]:
    """Translate an OpenAI ``image_url`` content part into a Messages API block.

    A ``data:<media_type>;base64,<data>`` URL becomes a ``base64`` image
    source and any other URL a ``url`` source — the two source types of the
    vision guide (https://platform.claude.com/docs/en/build-with-claude/vision).

    Args:
        part (dict[str, Any]): ``{"type": "image_url", "image_url": {"url":
            ...}}``, or with ``image_url`` as the bare URL string.

    Returns:
        dict[str, Any]: ``{"type": "image", "source": {...}}``.

    Raises:
        ValueError: When the URL is empty, or a ``data:`` URL is not
            base64-encoded.
    """
    raw = part.get("image_url")
    url = str((raw.get("url") if isinstance(raw, dict) else raw) or "")
    if not url:
        raise ValueError("image_url part without a url")
    if not url.startswith(_DATA_URL_PREFIX):
        return {"type": "image", "source": {"type": "url", "url": url}}
    header, _, data = url[len(_DATA_URL_PREFIX) :].partition(",")
    media_type, _, encoding = header.partition(";")
    if encoding != "base64" or not data:
        raise ValueError("image data URL must be base64-encoded")
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": data},
    }


def to_anthropic_document(part: dict[str, Any]) -> dict[str, Any]:
    """Translate an OpenAI ``file`` content part into a Messages API block.

    The part's ``file_data`` (a ``data:<media_type>;base64,<data>`` URL, as
    :func:`~tempest_fastapi_sdk.genai.document_part` builds it) becomes the
    ``base64`` source of a ``document`` block, the shape of the PDF guide
    (https://platform.claude.com/docs/en/build-with-claude/pdf-support), and
    its ``filename`` becomes the block's optional ``title``, which the
    citations guide
    (https://platform.claude.com/docs/en/build-with-claude/citations) says is
    passed to the model.

    Args:
        part (dict[str, Any]): ``{"type": "file", "file": {"file_data":
            ..., "filename": ...}}``.

    Returns:
        dict[str, Any]: ``{"type": "document", "source": {"type": "base64",
        "media_type": ..., "data": ...}}``, plus ``title`` when the part
        names a file.

    Raises:
        ValueError: When the part carries no ``file_data`` (an OpenAI
            ``file_id`` names a file in OpenAI's storage, which Anthropic
            cannot read), or ``file_data`` is not a base64 ``data:`` URL.
    """
    raw = part.get("file")
    file = raw if isinstance(raw, dict) else {}
    url = str(file.get("file_data") or "")
    if not url:
        raise ValueError(
            "file part without file_data; Anthropic cannot read an OpenAI "
            "file_id. Build the part with document_part(bytes).",
        )
    if not url.startswith(_DATA_URL_PREFIX):
        raise ValueError("file_data must be a data:<media_type>;base64 URL")
    header, _, data = url[len(_DATA_URL_PREFIX) :].partition(",")
    media_type, _, encoding = header.partition(";")
    if encoding != "base64" or not data:
        raise ValueError("file_data URL must be base64-encoded")
    block: dict[str, Any] = {
        "type": "document",
        "source": {"type": "base64", "media_type": media_type, "data": data},
    }
    filename = file.get("filename")
    if filename:
        block["title"] = str(filename)
    return block


def _translate_parts(content: list[Any]) -> list[dict[str, Any]]:
    """Translate the parts of a list ``content`` into Messages API blocks.

    ``image_url`` parts become ``image`` blocks and ``file`` parts become
    ``document`` blocks; bare strings become ``text`` blocks; every other
    part (``text``, or a native Messages API block) is passed through
    untouched.

    Args:
        content (list[Any]): The turn's content parts.

    Returns:
        list[dict[str, Any]]: The blocks.
    """
    blocks: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            blocks.append({"type": "text", "text": part})
        elif isinstance(part, dict) and part.get("type") == "image_url":
            blocks.append(to_anthropic_image(part))
        elif is_document_part(part):
            blocks.append(to_anthropic_document(part))
        elif isinstance(part, dict):
            blocks.append(part)
    return blocks


def to_anthropic_messages(
    messages: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    """Translate an OpenAI/Ollama-shaped conversation to the Messages API.

    * ``system`` turns are lifted out and joined into the top-level
      ``system`` field, which is where the Messages API reads it.
    * An assistant turn with ``tool_calls`` becomes ``text`` + ``tool_use``
      blocks; each call keeps its ``id``, and a call without one (history
      written by a backend that does not assign ids) gets ``call_<n>``.
    * ``role: tool`` results become ``tool_result`` blocks, and consecutive
      results are merged into **one** ``user`` turn — the tool-use guide asks
      for all results of a turn in a single message. A result without a
      ``tool_call_id`` answers the oldest unanswered call, in order.
    * A turn whose ``content`` is a list keeps it as blocks: OpenAI
      ``image_url`` parts (as :func:`~tempest_fastapi_sdk.genai.image_part`
      builds them) become ``image`` blocks through
      :func:`to_anthropic_image`, OpenAI ``file`` parts (as
      :func:`~tempest_fastapi_sdk.genai.document_part` builds them) become
      ``document`` blocks through :func:`to_anthropic_document`, and native
      Messages API blocks are passed through untouched.

    Args:
        messages (list[dict[str, Any]]): The conversation, oldest first.

    Returns:
        tuple[str | None, list[dict[str, Any]]]: The ``system`` text (or
        ``None``) and the translated messages.
    """
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []
    pending: list[str] = []
    counter = 0
    for message in messages:
        role = str(message.get("role") or "user")
        content = message.get("content")
        if role == "system":
            text = _content_text(content)
            if text:
                system_parts.append(text)
            continue
        if role == "tool":
            call_id = message.get("tool_call_id")
            if call_id:
                tool_use_id = str(call_id)
                if tool_use_id in pending:
                    pending.remove(tool_use_id)
            elif pending:
                tool_use_id = pending.pop(0)
            else:
                counter += 1
                tool_use_id = f"call_{counter}"
            block = {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": _content_text(content),
            }
            last = out[-1] if out else None
            if (
                last is not None
                and last["role"] == "user"
                and isinstance(last["content"], list)
                and last["content"]
                and all(item.get("type") == "tool_result" for item in last["content"])
            ):
                last["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
            continue
        calls = message.get("tool_calls") or []
        if role == "assistant" and calls:
            blocks: list[dict[str, Any]] = []
            text = _content_text(content)
            if text:
                blocks.append({"type": "text", "text": text})
            for call in calls:
                function = call.get("function") or {}
                call_id = call.get("id")
                if not call_id:
                    counter += 1
                    call_id = f"call_{counter}"
                pending.append(str(call_id))
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(call_id),
                        "name": str(function.get("name") or ""),
                        "input": _arguments(function.get("arguments")),
                    },
                )
            out.append({"role": "assistant", "content": blocks})
            continue
        if isinstance(content, list) and any(
            isinstance(item, dict) and item.get("type") in ("image_url", "file")
            for item in content
        ):
            out.append({"role": role, "content": _translate_parts(content)})
        elif isinstance(content, list) and all(
            isinstance(item, dict) and "type" in item for item in content
        ):
            out.append({"role": role, "content": content})
        else:
            out.append({"role": role, "content": _content_text(content)})
    system = "\n\n".join(system_parts) if system_parts else None
    return system, out


def to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate OpenAI/Ollama function specs into Messages API tools.

    ``{"type": "function", "function": {name, description, parameters}}``
    becomes ``{name, description, input_schema}``. A spec that already has
    ``input_schema`` is passed through, so Anthropic-only tools still work.

    Args:
        tools (list[dict[str, Any]]): The specs, as
            :meth:`~tempest_fastapi_sdk.agents.AgentTool.to_spec` builds them.

    Returns:
        list[dict[str, Any]]: The ``tools`` field of the request.
    """
    translated: list[dict[str, Any]] = []
    for spec in tools:
        if "input_schema" in spec:
            translated.append(spec)
            continue
        function = spec.get("function") or spec
        tool: dict[str, Any] = {
            "name": str(function.get("name") or ""),
            "input_schema": function.get("parameters")
            or {"type": "object", "properties": {}},
        }
        description = function.get("description")
        if description:
            tool["description"] = str(description)
        translated.append(tool)
    return translated


def anthropic_usage(payload: object) -> TokenUsage | None:
    """Read a Messages API ``usage`` object into a :class:`TokenUsage`.

    ``input_tokens`` there is only the **uncached** remainder; the prompt
    also includes ``cache_creation_input_tokens`` and
    ``cache_read_input_tokens``
    (https://platform.claude.com/docs/en/build-with-claude/prompt-caching).
    So :attr:`TokenUsage.input_tokens` is the sum of the three,
    :attr:`TokenUsage.cache_hit_tokens` is the cache read — the same meaning
    those fields have for the OpenAI-compatible providers — and
    :attr:`TokenUsage.cache_write_tokens` is the cache write, which the
    Messages API bills above the base input rate.

    Args:
        payload (object): The ``usage`` object, or ``None``.

    Returns:
        TokenUsage | None: The usage, or ``None`` when ``payload`` is not a
        mapping.
    """
    if not isinstance(payload, dict):
        return None
    uncached = int(payload.get("input_tokens", 0) or 0)
    written = int(payload.get("cache_creation_input_tokens", 0) or 0)
    read = int(payload.get("cache_read_input_tokens", 0) or 0)
    output_tokens = int(payload.get("output_tokens", 0) or 0)
    input_tokens = uncached + written + read
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        cache_hit_tokens=read,
        cache_write_tokens=written,
    )
