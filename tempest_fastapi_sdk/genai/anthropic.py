"""Hosted text generation on the Anthropic Messages API.

:class:`AnthropicGenerator` is the Claude counterpart of
:class:`~tempest_fastapi_sdk.genai.OllamaGenerator`: it implements the same
protocols — :class:`~tempest_fastapi_sdk.genai.TextBackend` (``generate`` /
``chat`` / ``stream``),
:class:`~tempest_fastapi_sdk.genai.StructuredTextBackend`
(``chat_structured``) and the agent's
:class:`~tempest_fastapi_sdk.agents.ToolCallingBackend`
(``chat_with_tools``) — with the same message shapes, so a service swaps the
line that builds the backend and nothing else.

That sameness is the work this module does. The Messages API differs from
the OpenAI/Ollama chat shape the rest of the SDK speaks in four places, each
translated here on the way out and on the way back:

* ``system`` is a top-level field, not a turn
  (https://platform.claude.com/docs/en/api/messages);
* the reply is a list of content blocks, with tool calls as ``tool_use``
  blocks and tool results sent back as ``tool_result`` blocks in **one**
  ``user`` turn (https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview);
* the stream is server-sent events typed ``message_start`` /
  ``content_block_delta`` / ``message_delta`` / ``ping`` / ``error``, and an
  error can arrive after the ``200``
  (https://platform.claude.com/docs/en/build-with-claude/streaming);
* structured output is ``output_config.format`` with ``type: json_schema``
  and a schema whose objects close their properties
  (https://platform.claude.com/docs/en/build-with-claude/structured-outputs).

No vendor SDK is used: the request is one POST to ``/v1/messages`` with the
``x-api-key`` and ``anthropic-version`` headers
(https://platform.claude.com/docs/en/api/overview), through the SDK's own
:class:`~tempest_fastapi_sdk.utils.http_client.HTTPClient`.

Example:

    >>> gen = AnthropicGenerator(api_key="sk-ant-...")
    >>> await gen.generate("Explain PIX in one sentence.")

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.anthropic`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.anthropic import (
    ANTHROPIC_PROVIDER as ANTHROPIC_PROVIDER,
)
from tempest_agents.genai.anthropic import (
    ANTHROPIC_STOP_REASONS as ANTHROPIC_STOP_REASONS,
)
from tempest_agents.genai.anthropic import (
    ANTHROPIC_VERSION as ANTHROPIC_VERSION,
)
from tempest_agents.genai.anthropic import (
    DEFAULT_ANTHROPIC_MAX_TOKENS as DEFAULT_ANTHROPIC_MAX_TOKENS,
)
from tempest_agents.genai.anthropic import (
    DEFAULT_ANTHROPIC_MODEL as DEFAULT_ANTHROPIC_MODEL,
)
from tempest_agents.genai.anthropic import (
    DEFAULT_ANTHROPIC_URL as DEFAULT_ANTHROPIC_URL,
)
from tempest_agents.genai.anthropic import (
    AnthropicGenerator as AnthropicGenerator,
)
from tempest_agents.genai.anthropic import (
    anthropic_usage as anthropic_usage,
)
from tempest_agents.genai.anthropic import (
    to_anthropic_document as to_anthropic_document,
)
from tempest_agents.genai.anthropic import (
    to_anthropic_image as to_anthropic_image,
)
from tempest_agents.genai.anthropic import (
    to_anthropic_messages as to_anthropic_messages,
)
from tempest_agents.genai.anthropic import (
    to_anthropic_tools as to_anthropic_tools,
)

__all__: list[str] = [
    "ANTHROPIC_PROVIDER",
    "ANTHROPIC_STOP_REASONS",
    "ANTHROPIC_VERSION",
    "DEFAULT_ANTHROPIC_MAX_TOKENS",
    "DEFAULT_ANTHROPIC_MODEL",
    "DEFAULT_ANTHROPIC_URL",
    "AnthropicGenerator",
    "anthropic_usage",
    "to_anthropic_document",
    "to_anthropic_image",
    "to_anthropic_messages",
    "to_anthropic_tools",
]
