"""Local vision-language generation over HuggingFace transformers.

`VisionTextGenerator` is the multimodal sibling of
:class:`~tempest_fastapi_sdk.genai.text.TextGenerator`: it loads an
``AutoModelForImageTextToText`` (or the older ``AutoModelForVision2Seq``) +
``AutoProcessor`` and generates text conditioned
on one or more images, on your own hardware. It mirrors the ``TextBackend``
surface (``generate`` / ``chat`` are image-optional) so text-only calls keep
working, giving the transformers path the same multimodal reach the
:class:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator` already has via its
``images`` argument.

Images are accepted as a path, raw ``bytes``, a ``PIL.Image``, or a NumPy
``ndarray`` (same leniency as ``ort-vision-sdk``), normalized to ``PIL.Image``
by :func:`_load_image`. Pillow ships in the ``[genai-vlm]`` extra; ``torch`` /
``transformers`` are the ``[genai]`` extra, imported lazily on
:meth:`VisionTextGenerator.load`.

Processor conventions vary across model families — this class targets the
common ``processor(text=..., images=...)`` interface used by LLaVA and
Qwen2-VL; other families may need a thin adapter.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.vision_text`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.vision_text import (
    VisionTextGenerator as VisionTextGenerator,
)
from tempest_agents.genai.vision_text import (
    _load_image as _load_image,
)

__all__: list[str] = [
    "VisionTextGenerator",
]
