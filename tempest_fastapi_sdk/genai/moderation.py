"""Content moderation for genai input/output.

A pluggable moderation layer to screen user prompts and model completions.
Two backends:

* :class:`RuleModerator` — a dependency-free block-list matcher; predictable
  and the sensible default.
* :class:`ClassifierModerator` — a local text-classification model (e.g. a
  toxicity classifier) over ``transformers`` (the ``[genai]`` extra), lazy
  loaded and run in a worker thread.

Both satisfy the :class:`ModerationBackend` protocol and return a
:class:`ModerationResult`, so a caller (or an ``AIChatPipeline``) can check
input before generating and output after, then block or annotate per policy.
Self-hosted quality for non-English (PT-BR) toxicity models varies — treat the
classifier as best-effort and keep the rule backend as the deterministic floor.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.moderation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.moderation import (
    ClassifierModerator as ClassifierModerator,
)
from tempest_agents.genai.moderation import (
    ModerationBackend as ModerationBackend,
)
from tempest_agents.genai.moderation import (
    ModerationResult as ModerationResult,
)
from tempest_agents.genai.moderation import (
    RuleModerator as RuleModerator,
)

__all__: list[str] = [
    "ClassifierModerator",
    "ModerationBackend",
    "ModerationResult",
    "RuleModerator",
]
