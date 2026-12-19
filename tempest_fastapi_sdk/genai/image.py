"""Local image generation over HuggingFace diffusers.

`ImageGenerator` loads a diffusion pipeline once and renders on your own
hardware. It mirrors :class:`~tempest_fastapi_sdk.genai.TextGenerator` —
same device/precision resolution, same lazy load, same idle unload, same
Hub pinning keywords — so a service that already self-hosts a language
model gains images without learning a second set of conventions.

Two operations, one loaded pipeline: :meth:`ImageGenerator.generate`
(text to image) and :meth:`ImageGenerator.edit` (image to image). The
second is built with ``AutoPipelineForImage2Image.from_pipe``, which
**reuses the already-loaded components** instead of allocating a second
copy of the weights — an SDXL pipeline is ~7 GB, and loading it twice on
one card is how a service OOMs at the first edit request.

``diffusers`` and ``torch`` are imported inside :meth:`ImageGenerator.load`,
so this module imports without the ``[genai-image]`` extra.

Concurrency defaults to **one** render at a time. Unlike a language model,
a diffusion pipeline saturates the GPU on a single call; running two
concurrently makes both slower and doubles peak VRAM.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.image`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.image import (
    ImageDiffusionPipeline as ImageDiffusionPipeline,
)
from tempest_agents.genai.image import (
    ImageGenerator as ImageGenerator,
)
from tempest_agents.genai.image import (
    ImagePipelineOutput as ImagePipelineOutput,
)
from tempest_agents.genai.image import (
    ImageSource as ImageSource,
)
from tempest_agents.genai.image import (
    _load_image as _load_image,
)
from tempest_agents.genai.image import (
    _require_diffusers as _require_diffusers,
)

__all__: list[str] = [
    "ImageDiffusionPipeline",
    "ImageGenerator",
    "ImagePipelineOutput",
    "ImageSource",
]
