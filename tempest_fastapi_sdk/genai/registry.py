"""Share loaded models across call sites, with LRU eviction.

Loading a model is expensive and its weights eat VRAM. `ModelRegistry`
keeps loaded models keyed by an id, so two call sites asking for the same
model reuse one instance instead of loading it twice. When more than
``max_models`` are live, the least-recently-used one is evicted and its
``unload()`` called to free memory.

An evicted SDK loader stays evicted even through a handle a caller kept:
its next call re-registers it here, evicting another model, instead of
loading behind the registry's back.

Dependency-free (pure Python) — imports and tests without ``[genai]``.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.registry`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.registry import (
    ModelRegistry as ModelRegistry,
)
from tempest_agents.genai.registry import (
    Unloadable as Unloadable,
)

__all__: list[str] = [
    "ModelRegistry",
    "Unloadable",
]
