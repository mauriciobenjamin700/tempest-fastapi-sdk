"""Pick the hosted backend from the model id.

A service that should run on Claude today and on Gemini tomorrow wants to
change one environment variable, not the line that builds the backend.
:func:`hosted_generator` makes that true: it reads the provider off the
model id (:func:`resolve_provider`) and builds the generator with the wire
settings that provider documents — the endpoint, the field the output budget
goes to, the JSON mode, and the effort values it accepts. Every generator it
returns implements
:class:`~tempest_fastapi_sdk.genai.StructuredCompletionBackend`, so the call
site does not change either.

The per-provider values are named constants below, each citing where it
was read; the tests pin them, so a change upstream shows up as a failing
test rather than as a silent divergence. The tests drive an
``httpx.MockTransport``: they pin the request this module builds, not the
behavior of a live provider.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.providers`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.providers import (
    DEFAULT_GOOGLE_OPENAI_URL as DEFAULT_GOOGLE_OPENAI_URL,
)
from tempest_agents.genai.providers import (
    DOCUMENT_PROVIDERS as DOCUMENT_PROVIDERS,
)
from tempest_agents.genai.providers import (
    GOOGLE_EFFORT_VALUES as GOOGLE_EFFORT_VALUES,
)
from tempest_agents.genai.providers import (
    HOSTED_PROVIDERS as HOSTED_PROVIDERS,
)
from tempest_agents.genai.providers import (
    MODEL_PREFIXES as MODEL_PREFIXES,
)
from tempest_agents.genai.providers import (
    OPENAI_MAX_TOKENS_FIELD as OPENAI_MAX_TOKENS_FIELD,
)
from tempest_agents.genai.providers import (
    HostedProvider as HostedProvider,
)
from tempest_agents.genai.providers import (
    hosted_generator as hosted_generator,
)
from tempest_agents.genai.providers import (
    resolve_provider as resolve_provider,
)
from tempest_agents.genai.providers import (
    supports_documents as supports_documents,
)

__all__: list[str] = [
    "DEFAULT_GOOGLE_OPENAI_URL",
    "DOCUMENT_PROVIDERS",
    "GOOGLE_EFFORT_VALUES",
    "HOSTED_PROVIDERS",
    "MODEL_PREFIXES",
    "OPENAI_MAX_TOKENS_FIELD",
    "HostedProvider",
    "hosted_generator",
    "resolve_provider",
    "supports_documents",
]
