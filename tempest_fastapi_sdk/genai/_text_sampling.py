"""Sampling controls for :class:`TextGenerator`: seed, warpers, stop strings.

Split out of :mod:`tempest_fastapi_sdk.genai.text`, which re-exports every
name here. ``torch`` and ``transformers`` are never imported here; the
modules arrive as arguments from the caller that already loaded them.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._text_sampling`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._text_sampling import (
    _apply_seed as _apply_seed,
)
from tempest_agents.genai._text_sampling import (
    _apply_stop_strings as _apply_stop_strings,
)
from tempest_agents.genai._text_sampling import (
    _resolve_control as _resolve_control,
)
from tempest_agents.genai._text_sampling import (
    _sampling_warpers as _sampling_warpers,
)
from tempest_agents.genai._text_sampling import (
    _SeededSampler as _SeededSampler,
)
