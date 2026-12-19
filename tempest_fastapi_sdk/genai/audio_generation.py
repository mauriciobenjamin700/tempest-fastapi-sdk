"""Local sound effects and music over HuggingFace diffusers.

:class:`AudioGenerator` loads a text-to-audio diffusion pipeline once and
renders on your own hardware, with the same conventions as
:class:`~tempest_fastapi_sdk.genai.ImageGenerator`: device and precision
resolution, lazy load on a worker thread, idle unload, Hub pinning keywords,
one render at a time, and a seed returned with every clip.

The pipeline is loaded with ``diffusers.DiffusionPipeline``, not
``AutoPipelineForText2Audio``: measured on diffusers 0.39.0, the auto class
refuses both ``cvssp/audioldm-s-full-v2`` and ``ucsd-reach/musicldm``
("can't find a pipeline linked to AudioLDMPipeline").

Supported: pipelines whose call takes ``audio_length_in_s`` -- the AudioLDM
family. Measured on an RTX 4070 Ti SUPER (bf16 through this class, and fp16
through the raw pipeline; 50 steps, 2026-10-31):
``cvssp/audioldm-s-full-v2`` (sound effects) and ``ucsd-reach/musicldm``
(music) both rendered 10 s at 16 kHz in about 1.1 s with under 1.1 GiB of
peak VRAM, and the same seed reproduced the same waveform. diffusers keeps
both classes under ``pipelines/deprecated`` ("will not receive bug fixes or
feature updates after Diffusers version 0.33.1"), so they are frozen code.
Three exclusions, each refused by :meth:`AudioGenerator.load` instead of
failing mid-call:

* ``AudioLDM2Pipeline`` whose language model is a bare ``GPT2Model`` (as
  ``cvssp/audioldm2`` ships it) loads but fails on the first call with
  ``'GPT2Model' object has no attribute '_update_model_kwargs_for_generation'``
  under transformers 4.57.6; ``GPT2Model`` lacks the method on 5.22.1 too.
  The upstream fix (huggingface/diffusers#13111) was closed unmerged.
* ``MusicLDMPipeline`` under transformers 5.22.1 (with diffusers 0.42.1):
  ``ClapModel.get_text_features`` returns a ``BaseModelOutputWithPooling``
  where the pipeline expects a tensor, and the call fails with
  ``'BaseModelOutputWithPooling' object has no attribute 'to'``. It works on
  transformers 4.57.6; no SDK extra holds ``transformers`` below 5, so
  using it means pinning ``transformers<5`` in the service. The load
  probes the text encoder once to tell the two apart.
* ``StableAudioPipeline`` takes ``audio_end_in_s`` instead.

Every model above publishes non-commercial weights (``cc-by-nc-sa-4.0``);
check the model card before shipping.

``diffusers``, ``torch`` and ``numpy`` are imported inside the methods that
need them, so this module imports without the ``[genai-sound]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio_generation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio_generation import (
    AUDIO_LENGTH_KEYWORD as AUDIO_LENGTH_KEYWORD,
)
from tempest_agents.genai.audio_generation import (
    AudioDiffusionPipeline as AudioDiffusionPipeline,
)
from tempest_agents.genai.audio_generation import (
    AudioGenerator as AudioGenerator,
)
from tempest_agents.genai.audio_generation import (
    AudioPipelineOutput as AudioPipelineOutput,
)
from tempest_agents.genai.audio_generation import (
    SupportsAudioGeneration as SupportsAudioGeneration,
)
from tempest_agents.genai.audio_generation import (
    TorchProbeModule as TorchProbeModule,
)
from tempest_agents.genai.audio_generation import (
    _require_diffusers as _require_diffusers,
)
from tempest_agents.genai.audio_generation import (
    check_audio_pipeline as check_audio_pipeline,
)
from tempest_agents.genai.audio_generation import (
    encode_wav as encode_wav,
)
from tempest_agents.genai.audio_generation import (
    pipeline_sample_rate as pipeline_sample_rate,
)
from tempest_agents.genai.audio_generation import (
    text_features_problem as text_features_problem,
)

__all__: list[str] = [
    "AUDIO_LENGTH_KEYWORD",
    "AudioDiffusionPipeline",
    "AudioGenerator",
    "AudioPipelineOutput",
    "SupportsAudioGeneration",
    "TorchProbeModule",
    "check_audio_pipeline",
    "encode_wav",
    "pipeline_sample_rate",
    "text_features_problem",
]
