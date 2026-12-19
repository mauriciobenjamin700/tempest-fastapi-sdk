"""Prompt-to-completion caching for the text generators.

Deterministic generations (greedy, or ``temperature == 0``) always produce the
same text for the same prompt + parameters — so they are safe to cache and skip
the model entirely on a repeat. Non-deterministic (sampling) generations are
**never** cached: returning a stale sample would silently defeat the sampling
the caller asked for.

Mirrors the embedding-cache design: a sync :class:`GenerationCache` and an
async :class:`AsyncGenerationCache` protocol, an in-memory default, and a Redis
store for multi-worker reuse — the generator awaits whichever it is given at one
call site (:func:`cached_generate`).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.generation_cache`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.generation_cache import (
    AsyncGenerationCache as AsyncGenerationCache,
)
from tempest_agents.genai.generation_cache import (
    GenerationCache as GenerationCache,
)
from tempest_agents.genai.generation_cache import (
    InMemoryGenerationCache as InMemoryGenerationCache,
)
from tempest_agents.genai.generation_cache import (
    RedisGenerationCache as RedisGenerationCache,
)
from tempest_agents.genai.generation_cache import (
    cached_generate as cached_generate,
)
from tempest_agents.genai.generation_cache import (
    is_deterministic as is_deterministic,
)
from tempest_agents.genai.generation_cache import (
    make_generation_key as make_generation_key,
)

__all__: list[str] = [
    "AsyncGenerationCache",
    "GenerationCache",
    "InMemoryGenerationCache",
    "RedisGenerationCache",
    "cached_generate",
    "is_deterministic",
    "make_generation_key",
]
