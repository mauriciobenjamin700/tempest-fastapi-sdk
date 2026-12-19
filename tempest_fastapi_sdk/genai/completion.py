"""A structured completion that reports what happened, not only what parsed.

:meth:`~tempest_fastapi_sdk.genai.AnthropicGenerator.chat_structured` and
its OpenAI-compatible twin answer one question — "give me the instance" —
and raise on anything else. A service that pays for every call needs three
more answers, and needs them even when there is no instance:

* **what the call cost**, because a refusal, a reply cut at ``max_tokens``
  or a reply that fails the schema was still billed;
* **why the model stopped**, normalized across providers, because a refusal
  is a signal about the input (block it) while a truncated reply is a signal
  about the budget (raise ``max_tokens``);
* **what it said**, for the log line that explains a failed validation.

:class:`StructuredCompletion` carries all of it, and ``complete_structured``
on both hosted generators returns one instead of raising for an outcome the
model produced. Only transport and HTTP errors still raise, as the typed
:class:`~tempest_fastapi_sdk.genai.HostedAPIError` family.

:func:`image_part` builds the image content part both generators accept, in
the OpenAI shape the SDK's message lists already use; the Anthropic
generator translates it to a Messages API ``image`` block on the way out.
:func:`document_part` does the same for a PDF: an OpenAI ``file`` part that
the Anthropic generator translates to a ``document`` block, and that the
OpenAI-compatible generator refuses before any HTTP call when its provider
documents no PDF input (see
:func:`~tempest_fastapi_sdk.genai.supports_documents`).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.completion`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.completion import (
    DEFAULT_DOCUMENT_FILENAME as DEFAULT_DOCUMENT_FILENAME,
)
from tempest_agents.genai.completion import (
    DOCUMENT_MEDIA_TYPES as DOCUMENT_MEDIA_TYPES,
)
from tempest_agents.genai.completion import (
    PDF_MEDIA_TYPE as PDF_MEDIA_TYPE,
)
from tempest_agents.genai.completion import (
    Effort as Effort,
)
from tempest_agents.genai.completion import (
    StopReason as StopReason,
)
from tempest_agents.genai.completion import (
    StructuredCompletion as StructuredCompletion,
)
from tempest_agents.genai.completion import (
    StructuredCompletionBackend as StructuredCompletionBackend,
)
from tempest_agents.genai.completion import (
    build_structured_completion as build_structured_completion,
)
from tempest_agents.genai.completion import (
    document_part as document_part,
)
from tempest_agents.genai.completion import (
    image_part as image_part,
)
from tempest_agents.genai.completion import (
    is_document_part as is_document_part,
)

__all__: list[str] = [
    "DEFAULT_DOCUMENT_FILENAME",
    "DOCUMENT_MEDIA_TYPES",
    "PDF_MEDIA_TYPE",
    "Effort",
    "StopReason",
    "StructuredCompletion",
    "StructuredCompletionBackend",
    "build_structured_completion",
    "document_part",
    "image_part",
    "is_document_part",
]
