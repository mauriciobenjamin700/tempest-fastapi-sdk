"""What the hosted text backends share: typed errors and the wire helpers.

:class:`~tempest_fastapi_sdk.genai.AnthropicGenerator` and
:class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator` speak two different
wire formats, but fail the same three ways, and a caller wants to react to
those three differently:

* the key is wrong (``401``/``403``) — repeating the call will not help;
* the account is throttled (``429``) — wait ``retry-after`` and repeat;
* the provider is down or overloaded (``5xx``, Anthropic's ``529``) — repeat
  later, or fail over to another backend.

Each error class below is still an :class:`httpx.HTTPStatusError`, which is
what :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator` raised before
these existed, so an ``except httpx.HTTPStatusError`` written against it keeps
catching everything.

The status codes and error-body shapes come from each provider's
documentation, read when this module was written:

* Anthropic: https://platform.claude.com/docs/en/api/errors — error body
  ``{"type": "error", "error": {"type", "message"}, "request_id"}``, a
  ``request-id`` header on every response, ``529`` ``overloaded_error``, and
  errors that can arrive **inside** a ``200`` stream as ``event: error``
  (https://platform.claude.com/docs/en/build-with-claude/streaming).
* OpenAI: the ``ErrorResponse`` schema of the official OpenAPI document
  (https://github.com/openai/openai-openapi, ``openapi.yaml``) —
  ``{"error": {"message", "type", "param", "code"}}``.
* DeepSeek: https://api-docs.deepseek.com/quick_start/error_codes — ``401``
  authentication, ``402`` balance, ``429`` rate limit, ``500``/``503``
  server.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.hosted`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.hosted import (
    ANTHROPIC_STREAM_ERROR_STATUS as ANTHROPIC_STREAM_ERROR_STATUS,
)
from tempest_agents.genai.hosted import (
    HostedAPIError as HostedAPIError,
)
from tempest_agents.genai.hosted import (
    HostedAuthenticationError as HostedAuthenticationError,
)
from tempest_agents.genai.hosted import (
    HostedRateLimitError as HostedRateLimitError,
)
from tempest_agents.genai.hosted import (
    HostedServerError as HostedServerError,
)
from tempest_agents.genai.hosted import (
    hosted_error as hosted_error,
)
from tempest_agents.genai.hosted import (
    raise_for_hosted_status as raise_for_hosted_status,
)
from tempest_agents.genai.hosted import (
    sse_data as sse_data,
)
from tempest_agents.genai.hosted import (
    stream_error as stream_error,
)
from tempest_agents.genai.hosted import (
    strict_json_schema as strict_json_schema,
)

__all__: list[str] = [
    "ANTHROPIC_STREAM_ERROR_STATUS",
    "HostedAPIError",
    "HostedAuthenticationError",
    "HostedRateLimitError",
    "HostedServerError",
    "hosted_error",
    "raise_for_hosted_status",
    "sse_data",
    "stream_error",
    "strict_json_schema",
]
