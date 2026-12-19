"""What is loaded in memory right now, and what it is costing.

A self-hosted service can hold several models at once — a language model,
an embedder, a reranker, a diffusion pipeline — each holding gigabytes of
VRAM for as long as it stays loaded. Until this module, nothing could
answer the operational question: *what is resident right now?* The
registry knew how many entries it held, not which, and every loader kept
its idle clock to itself.

* :func:`describe_model` turns any SDK loader (or any object that walks
  like one) into a :class:`LoadedModel`, reading whatever it exposes and
  reporting ``None`` for the rest rather than guessing.
* :func:`runtime_report` puts those next to the host's memory picture in
  a :class:`ModelRuntimeReport` — the two halves of "is this box healthy"
  in one payload.

Both are pure Python: this module imports and tests with no extra
installed, and `describe_model` never triggers a load.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.inventory`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.inventory import (
    LoadedModel as LoadedModel,
)
from tempest_agents.genai.inventory import (
    ModelRuntimeReport as ModelRuntimeReport,
)
from tempest_agents.genai.inventory import (
    describe_model as describe_model,
)
from tempest_agents.genai.inventory import (
    runtime_report as runtime_report,
)

__all__: list[str] = [
    "LoadedModel",
    "ModelRuntimeReport",
    "describe_model",
    "runtime_report",
]
