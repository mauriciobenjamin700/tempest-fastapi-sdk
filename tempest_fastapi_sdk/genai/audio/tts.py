"""Text-to-speech on your own hardware, via Coqui TTS.

`TextToSpeech` generates audio from text with Coqui TTS. The model loads
once and is reused; each synthesis runs in a worker thread
(``asyncio.to_thread``) and concurrent calls are serialized through a
semaphore. Mirrors the leviathan TTS service.

``TTS`` / ``torch`` import lazily, so the module and its device helper
import without the ``[genai-tts-coqui]`` extra. Coqui lives in that extra and
not in ``[genai-audio]`` since v0.349.0 (#723): the ``torchaudio`` it needs
broke Bark on a GPU once installed next to speech-to-text.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.tts`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.tts import (
    CLONE_LATENT_CACHE_SIZE as CLONE_LATENT_CACHE_SIZE,
)
from tempest_agents.genai.audio.tts import (
    TTS_DTYPES as TTS_DTYPES,
)
from tempest_agents.genai.audio.tts import (
    XTTS_DEFAULT_CHAR_LIMIT as XTTS_DEFAULT_CHAR_LIMIT,
)
from tempest_agents.genai.audio.tts import (
    XTTS_STREAM_CHUNK_TOKENS as XTTS_STREAM_CHUNK_TOKENS,
)
from tempest_agents.genai.audio.tts import (
    TextToSpeech as TextToSpeech,
)
from tempest_agents.genai.audio.tts import (
    TTSDtype as TTSDtype,
)
from tempest_agents.genai.audio.tts import (
    half_xtts_transformer as half_xtts_transformer,
)
from tempest_agents.genai.audio.tts import (
    split_for_xtts as split_for_xtts,
)

__all__: list[str] = [
    "CLONE_LATENT_CACHE_SIZE",
    "TTS_DTYPES",
    "XTTS_DEFAULT_CHAR_LIMIT",
    "XTTS_STREAM_CHUNK_TOKENS",
    "TTSDtype",
    "TextToSpeech",
    "half_xtts_transformer",
    "split_for_xtts",
]
