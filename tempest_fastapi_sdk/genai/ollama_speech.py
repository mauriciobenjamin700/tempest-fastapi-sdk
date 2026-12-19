"""Speech synthesis and transcription through an Ollama daemon.

Since v0.40.11 Ollama serves text-to-speech on the OpenAI-compatible
``POST /v1/audio/speech`` endpoint (``phonon``; ``lfm3-audio`` arrived in
v0.40.12), and models with the ``audio`` capability (``lfm3-audio``)
transcribe on
``POST /v1/audio/transcriptions``. :class:`OllamaSpeech` wraps both, plus the
voice list that ``/api/show`` exposes, with the same HTTP client, retry and
error handling as :class:`~tempest_fastapi_sdk.genai.OllamaGenerator`. The
only dependency is ``httpx`` (the ``[genai-ollama]`` extra); no ``torch``, no
weights in this process.

Behaviour measured against Ollama 0.40.13 (2026-10-31) that shapes this
module:

* ``/v1/audio/speech`` streams a WAV whose RIFF and ``data`` sizes are
  ``0xFFFFFFFF``, because the length is unknown when the header is written.
  Python's :mod:`wave` then reports ``2147483647`` frames. Since
  :meth:`OllamaSpeech.synthesize` buffers the whole body, it rewrites both
  sizes to the real ones.
* The transcription endpoint accepts ``language`` but only echoes it back as
  a label: English audio sent with ``language=pt`` came back as English
  text tagged ``"portuguese"``. ``prompt`` had no visible effect. Neither is
  exposed here, so the returned ``language`` is always empty rather than a
  label the daemon did not derive from the audio.
* The OpenAI-compatible endpoints ignore ``keep_alive``: the model stayed
  resident after a request that sent ``keep_alive: 0``. The constructor
  therefore does not take it.

Example:

    >>> speech = OllamaSpeech("lfm3-audio")
    >>> wav = await speech.synthesize("Olá!", voice="female-portuguese")
    >>> result = await speech.transcribe(wav)
    >>> result.text

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama_speech`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama_speech import (
    PCM_MEDIA_TYPE as PCM_MEDIA_TYPE,
)
from tempest_agents.genai.ollama_speech import (
    STREAMED_WAV_SIZE as STREAMED_WAV_SIZE,
)
from tempest_agents.genai.ollama_speech import (
    OllamaSpeech as OllamaSpeech,
)
from tempest_agents.genai.ollama_speech import (
    PrimedSpeechStream as PrimedSpeechStream,
)
from tempest_agents.genai.ollama_speech import (
    SpeechFormat as SpeechFormat,
)
from tempest_agents.genai.ollama_speech import (
    fix_streamed_wav_sizes as fix_streamed_wav_sizes,
)

__all__: list[str] = [
    "PCM_MEDIA_TYPE",
    "STREAMED_WAV_SIZE",
    "OllamaSpeech",
    "PrimedSpeechStream",
    "SpeechFormat",
    "fix_streamed_wav_sizes",
]
