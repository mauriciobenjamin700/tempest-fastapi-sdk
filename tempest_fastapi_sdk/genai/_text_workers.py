"""Blocking workers behind :class:`TextGenerator`: load, decode, stream.

Split out of :mod:`tempest_fastapi_sdk.genai.text`. :class:`_TextWorkers`
holds the synchronous halves of the generator's public coroutines, the ones
that run on its decoding pool, plus the weight loading; ``torch`` and
``transformers`` are imported inside :func:`_require_transformers` only, on
first use, never at module import.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._text_workers`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._text_workers import (
    _require_transformers as _require_transformers,
)
from tempest_agents.genai._text_workers import (
    _TextWorkers as _TextWorkers,
)
