"""ONNX text embeddings — vectors without torch.

`OnnxEmbedder` runs a sentence-embedding model exported to ONNX through ONNX
Runtime, so a service can embed text on CPU with a light dependency set
(`onnxruntime` + `tokenizers`) instead of pulling the full `torch` /
`transformers` stack. It satisfies the same
:class:`~tempest_fastapi_sdk.genai.rag.SupportsEmbed` protocol as
:class:`~tempest_fastapi_sdk.genai.Embedder`, so it drops into a ``Retriever``
or ``make_genai_router`` unchanged.

Pooling is a property of the model, not a preference: a sentence-transformers
model trained with mean pooling wants the **attention-mask-weighted mean** of
the token embeddings (not a naive average over padding), while BGE-style
models are trained on the ``[CLS]`` token. ``pooling=`` picks between them; a
graph exported with its pooling head baked in (a 2-D ``sentence_embedding``
output) is used as is. ``normalize=True`` L2-normalizes so cosine similarity
is a dot product. Needs the ``[genai-onnx]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.onnx_embed`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.onnx_embed import (
    OnnxEmbedder as OnnxEmbedder,
)

__all__: list[str] = [
    "OnnxEmbedder",
]
