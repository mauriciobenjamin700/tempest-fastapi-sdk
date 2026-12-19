"""OpenTelemetry spans for genai inference calls.

Ambient tracing that reuses the global ``TracerProvider`` configured by
:func:`tempest_fastapi_sdk.api.tracing.setup_tracing`. Wrap a genai call in
:class:`genai_span` and, when an OTel provider is set, it emits a span
following the OpenTelemetry **GenAI semantic conventions**
(``gen_ai.system`` / ``gen_ai.operation.name`` / ``gen_ai.request.model`` /
``gen_ai.usage.input_tokens`` / ``gen_ai.usage.output_tokens``); the span name
is ``"{operation} {model}"`` per the same convention.

Zero-config and zero-cost by default. If the ``[otel]`` extra is not installed
the context manager is a no-op; if it is installed but no provider was
configured, the global no-op tracer produces non-recording spans. Nothing has
to be injected into the generators — call ``setup_tracing`` once at app startup
and genai spans start flowing next to the FastAPI / SQLAlchemy / httpx spans.

The generators already wrap ``generate`` / ``chat`` / ``embed`` and the RAG
``Retriever`` in :class:`genai_span`, so instrumentation is automatic; set
:attr:`genai_span.tokens_in` / :attr:`genai_span.tokens_out` inside the block
to attach token usage (the Ollama path does this from its response counters).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.tracing`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.tracing import (
    genai_span as genai_span,
)

__all__: list[str] = [
    "genai_span",
]
