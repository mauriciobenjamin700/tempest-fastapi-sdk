"""Task-prefix presets for asymmetric embedding models.

Some embedding models were trained with a role marker on each side of the
search: one string in front of the question, another in front of the
corpus passage. Without them the vectors still come out, but retrieval is
measurably worse. Both :class:`~tempest_fastapi_sdk.genai.Embedder` and
:class:`~tempest_fastapi_sdk.genai.OllamaEmbedder` take the two strings as
``query_prefix`` / ``passage_prefix``; the presets here splat straight into
either constructor.

The preset is chosen by the caller, never inferred from the model name at
runtime: the same weights ship under many tags (``nomic-embed-text``,
``nomic-embed-text:v1.5``, a local fine-tune), and a wrong guess would
silently change every stored vector.

Example:

    >>> emb = OllamaEmbedder("nomic-embed-text", **NOMIC_EMBED_TEXT_PREFIXES)

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.embedding_prefixes`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.embedding_prefixes import (
    MULTILINGUAL_E5_PREFIXES as MULTILINGUAL_E5_PREFIXES,
)
from tempest_agents.genai.embedding_prefixes import (
    NOMIC_EMBED_TEXT_PREFIXES as NOMIC_EMBED_TEXT_PREFIXES,
)
from tempest_agents.genai.embedding_prefixes import (
    EmbeddingPrefixes as EmbeddingPrefixes,
)

__all__: list[str] = [
    "MULTILINGUAL_E5_PREFIXES",
    "NOMIC_EMBED_TEXT_PREFIXES",
    "EmbeddingPrefixes",
]
