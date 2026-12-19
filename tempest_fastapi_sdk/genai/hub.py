"""Weight lifecycle for the HuggingFace models a service self-hosts.

Loading a model by id is the easy half. The other half is everything the
first ``from_pretrained`` call hides: which commit you actually got, how
many gigabytes it wrote to which directory, whether the disk had room,
and how to make the next boot reproduce the same weights without a
network.

This module owns that half.

* :class:`ModelRef` — the identity of a set of weights (id + revision +
  cache + token + offline/remote-code flags). Every loader in
  :mod:`tempest_fastapi_sdk.genai` builds one and forwards it, so
  pinning a revision is the same keyword everywhere.
* :func:`resolve_revision` — turn a moving branch (``"main"``) into the
  immutable commit sha to pin in configuration.
* :func:`model_disk_bytes` — how much the repo weighs, read from the Hub
  metadata, without downloading it.
* :func:`download_model` — fetch the weights **ahead of** the first
  request (image build, deploy step, warm-up task), refusing to start
  when the disk cannot hold them.
* :func:`list_cached_models` / :func:`cache_size_bytes` /
  :func:`remove_cached_model` — see and reclaim what the cache holds.

``huggingface_hub`` is imported inside the functions that need it, so
this module imports with no extra installed and the schemas stay usable
(and testable) on a host that will never download anything.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.hub`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.hub import (
    _HUB_EXTRA_HINT as _HUB_EXTRA_HINT,
)
from tempest_agents.genai.hub import (
    CachedModel as CachedModel,
)
from tempest_agents.genai.hub import (
    CachedRevision as CachedRevision,
)
from tempest_agents.genai.hub import (
    ModelRef as ModelRef,
)
from tempest_agents.genai.hub import (
    ModelSnapshot as ModelSnapshot,
)
from tempest_agents.genai.hub import (
    _cache_root as _cache_root,
)
from tempest_agents.genai.hub import (
    _missing_bytes as _missing_bytes,
)
from tempest_agents.genai.hub import (
    _require_hub as _require_hub,
)
from tempest_agents.genai.hub import (
    _sized_files as _sized_files,
)
from tempest_agents.genai.hub import (
    cache_size_bytes as cache_size_bytes,
)
from tempest_agents.genai.hub import (
    download_model as download_model,
)
from tempest_agents.genai.hub import (
    list_cached_models as list_cached_models,
)
from tempest_agents.genai.hub import (
    model_disk_bytes as model_disk_bytes,
)
from tempest_agents.genai.hub import (
    remove_cached_model as remove_cached_model,
)
from tempest_agents.genai.hub import (
    resolve_revision as resolve_revision,
)
