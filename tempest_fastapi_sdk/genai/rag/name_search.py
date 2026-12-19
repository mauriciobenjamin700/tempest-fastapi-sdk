"""Search a known list of names by meaning, and by meaning plus spelling.

:class:`~tempest_fastapi_sdk.text.FuzzyIndex` answers "which name is spelled
like this?" — a typo costs one edit, and it needs no model. It cannot answer
"which name means this?": ``"tênis de corrida"`` shares no letters with
``"calçado esportivo"``, and ``"cidade maravilhosa"`` none with ``"Rio de
Janeiro"``. That is what an embedding model is for.

* :class:`SemanticNameIndex` embeds every name once (in batches, through
  ``embed_passages`` when the embedder tells queries from passages apart)
  and ranks names by cosine similarity to the embedded query.
* :class:`HybridNameIndex` runs both — a word-level lexical index for
  spelling, the semantic one for meaning — and fuses the two rankings with
  :func:`~tempest_fastapi_sdk.genai.rag.reciprocal_rank_fusion`, so neither
  score has to be on the other's scale. Each match keeps both scores, so a
  caller can see why it came back.

Any embedder with ``embed`` works (:class:`~tempest_fastapi_sdk.genai.Embedder`,
``OllamaEmbedder``, ``OpenAICompatEmbedder``, ``OnnxEmbedder``). With NumPy
installed the similarity is one matrix product; without it, a plain loop.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.name_search`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.name_search import (
    MIN_LEXICAL_WORD_LENGTH as MIN_LEXICAL_WORD_LENGTH,
)
from tempest_agents.genai.rag.name_search import (
    HybridNameIndex as HybridNameIndex,
)
from tempest_agents.genai.rag.name_search import (
    NameMatch as NameMatch,
)
from tempest_agents.genai.rag.name_search import (
    SemanticNameIndex as SemanticNameIndex,
)

__all__: list[str] = [
    "MIN_LEXICAL_WORD_LENGTH",
    "HybridNameIndex",
    "NameMatch",
    "SemanticNameIndex",
]
