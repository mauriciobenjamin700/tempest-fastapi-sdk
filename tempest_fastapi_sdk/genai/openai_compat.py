"""Hosted text generation over the OpenAI ``/chat/completions`` wire format.

The wire format is the common denominator: DeepSeek, Groq, Together,
OpenRouter, Mistral, vLLM's server, TGI's OpenAI route and Azure all
document an OpenAI-compatible ``/chat/completions``, so one client reaches
them by changing ``base_url`` and ``model``.

That list is what those providers advertise, not a matrix this repo runs —
the tests drive an ``httpx.MockTransport``, so what they pin is the request
this class builds and the response it reads, not any live provider. A
provider that deviates from the format deviates from these tests too.

:class:`OpenAICompatGenerator` satisfies the same protocols as the
``OllamaGenerator`` —
:class:`~tempest_fastapi_sdk.genai.text.TextBackend`,
:class:`~tempest_fastapi_sdk.genai.text.StructuredTextBackend`
(``chat_structured``) and the agent's
:class:`~tempest_fastapi_sdk.agents.ToolCallingBackend`
(``chat_with_tools``) — so it drops into
:func:`~tempest_fastapi_sdk.genai.make_genai_router`,
:class:`~tempest_fastapi_sdk.genai.AIChatPipeline` and
:class:`~tempest_fastapi_sdk.agents.Agent` beside the local backends.
:class:`OpenAICompatEmbedder` does the same for
:class:`~tempest_fastapi_sdk.genai.rag.SupportsEmbed`. Errors are raised as
the typed :class:`~tempest_fastapi_sdk.genai.HostedAPIError` family.

Two things it does that the local backends cannot:

* **Reports what the call cost.** ``generate_with_usage`` returns the
  provider's own :class:`~tempest_fastapi_sdk.genai.TokenUsage` alongside
  the text. ``generate`` still returns a bare ``str``, because that is what
  the protocol declares — exposing usage is an addition, not a change.
* **Carries provider-specific fields** through ``extra_body``, without this
  module growing a branch per vendor. The case that motivated it, reported
  by a downstream service against DeepSeek and not reproduced here: a hybrid
  reasoning model with thinking **on** by default spends ``max_tokens`` on
  hidden reasoning before the real content, so a budget sized for the answer
  is exhausted there and the completion comes back empty.
  ``extra_body={"thinking": {"type": "disabled"}}`` turns it off.

No vendor SDK is used. This is one POST with a bearer token; a dependency
that wrapped it would bring its own bounds and buy nothing.

Example:

    >>> gen = OpenAICompatGenerator(
    ...     "deepseek-flash",
    ...     api_key="sk-...",
    ...     base_url="https://api.deepseek.com",
    ... )
    >>> text, usage = await gen.generate_with_usage("Explain PIX briefly.")

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.openai_compat`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.openai_compat import (
    DEFAULT_DEEPSEEK_MODEL as DEFAULT_DEEPSEEK_MODEL,
)
from tempest_agents.genai.openai_compat import (
    DEFAULT_DEEPSEEK_URL as DEFAULT_DEEPSEEK_URL,
)
from tempest_agents.genai.openai_compat import (
    DEFAULT_OPENAI_URL as DEFAULT_OPENAI_URL,
)
from tempest_agents.genai.openai_compat import (
    OPENAI_FINISH_REASONS as OPENAI_FINISH_REASONS,
)
from tempest_agents.genai.openai_compat import (
    OpenAICompatEmbedder as OpenAICompatEmbedder,
)
from tempest_agents.genai.openai_compat import (
    OpenAICompatGenerator as OpenAICompatGenerator,
)
from tempest_agents.genai.openai_compat import (
    StructuredOutputMode as StructuredOutputMode,
)

__all__: list[str] = [
    "DEFAULT_DEEPSEEK_MODEL",
    "DEFAULT_DEEPSEEK_URL",
    "DEFAULT_OPENAI_URL",
    "OPENAI_FINISH_REASONS",
    "OpenAICompatEmbedder",
    "OpenAICompatGenerator",
    "StructuredOutputMode",
]
