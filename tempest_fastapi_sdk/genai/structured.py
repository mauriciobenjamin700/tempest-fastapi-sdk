"""Schema-constrained structured output for the genai backends.

Turns a free-text completion into a validated Pydantic instance. Three
layers:

* :func:`parse_structured` — extract a JSON **object** out of a model
  completion (tolerating Markdown fences and surrounding prose) and validate
  it against a Pydantic schema. Pure, no optional dependency.
  :func:`extract_json_object` is the same extraction without the schema and
  without raising, for a caller whose answer to bad output is another
  generation rather than a failed request.
* :func:`extract_json_list` / :func:`parse_structured_list` — the same for a
  JSON **array**, which is what a prompt asking for "a list of items"
  actually returns. ``extract_json_list`` answers "is there a list in here?"
  without raising, so a caller can retry the generation instead of failing.
* :func:`build_prefix_allowed_tokens_fn` — build a ``transformers``
  ``prefix_allowed_tokens_fn`` from a schema via ``lm-format-enforcer`` so the
  local :class:`~tempest_fastapi_sdk.genai.text.TextGenerator` can only emit
  tokens that keep the output schema-valid. Requires the ``[genai-structured]``
  extra.

The Ollama path needs neither helper's constraint machinery — the daemon
accepts a ``format`` JSON schema directly — but both paths finish with
:func:`parse_structured`.

Extraction scans for a **balanced** span rather than slicing to the last
closing bracket. A model that appends one stray ``}`` or ``]`` after an
otherwise perfect payload used to break the parse, and retrying reproduced
the same slice because the defect was in the cut, not in the model.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.structured`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.structured import (
    PrefixAllowedTokensFn as PrefixAllowedTokensFn,
)
from tempest_agents.genai.structured import (
    StructuredFormatError as StructuredFormatError,
)
from tempest_agents.genai.structured import (
    StructuredTokenizer as StructuredTokenizer,
)
from tempest_agents.genai.structured import (
    TokenIdSequence as TokenIdSequence,
)
from tempest_agents.genai.structured import (
    build_prefix_allowed_tokens_fn as build_prefix_allowed_tokens_fn,
)
from tempest_agents.genai.structured import (
    extract_json_list as extract_json_list,
)
from tempest_agents.genai.structured import (
    extract_json_object as extract_json_object,
)
from tempest_agents.genai.structured import (
    generate_structured_list as generate_structured_list,
)
from tempest_agents.genai.structured import (
    parse_structured as parse_structured,
)
from tempest_agents.genai.structured import (
    parse_structured_list as parse_structured_list,
)

__all__: list[str] = [
    "PrefixAllowedTokensFn",
    "StructuredFormatError",
    "StructuredTokenizer",
    "TokenIdSequence",
    "build_prefix_allowed_tokens_fn",
    "extract_json_list",
    "extract_json_object",
    "generate_structured_list",
    "parse_structured",
    "parse_structured_list",
]
