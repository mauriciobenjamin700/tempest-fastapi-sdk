"""Raw PCM: the format speech is streamed in, and its WAV wrapping.

Streamed speech travels as **PCM linear 16-bit little-endian, mono, 24 kHz**
-- the ``response_format: "pcm"`` of the OpenAI speech API and the native
output of XTTS v2 and Bark. A WAV file is the same samples behind a
44-byte header, so a player can start on the first chunk and the consumer
can still store one ``.wav`` at the end with :func:`pcm_to_wav`.

``numpy`` is imported inside the functions that need it, so the module (and
the constants) import without an audio extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.pcm`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.pcm import (
    PCM_CHANNELS as PCM_CHANNELS,
)
from tempest_agents.genai.audio.pcm import (
    PCM_CHUNK_BYTES as PCM_CHUNK_BYTES,
)
from tempest_agents.genai.audio.pcm import (
    PCM_SAMPLE_RATE as PCM_SAMPLE_RATE,
)
from tempest_agents.genai.audio.pcm import (
    PCM_SAMPLE_WIDTH as PCM_SAMPLE_WIDTH,
)
from tempest_agents.genai.audio.pcm import (
    PCMAligner as PCMAligner,
)
from tempest_agents.genai.audio.pcm import (
    float_to_pcm16 as float_to_pcm16,
)
from tempest_agents.genai.audio.pcm import (
    pcm_to_wav as pcm_to_wav,
)
from tempest_agents.genai.audio.pcm import (
    split_pcm as split_pcm,
)
from tempest_agents.genai.audio.pcm import (
    wav_to_pcm as wav_to_pcm,
)

__all__: list[str] = [
    "PCM_CHANNELS",
    "PCM_CHUNK_BYTES",
    "PCM_SAMPLE_RATE",
    "PCM_SAMPLE_WIDTH",
    "PCMAligner",
    "float_to_pcm16",
    "pcm_to_wav",
    "split_pcm",
    "wav_to_pcm",
]
