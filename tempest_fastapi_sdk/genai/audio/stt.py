"""Speech-to-text on your own hardware, via faster-whisper.

`SpeechToText` interprets audio into text with faster-whisper (a
CTranslate2 reimplementation of OpenAI Whisper — fast on CPU and GPU).
The model loads once and is reused; each transcription runs in a worker
thread (``asyncio.to_thread``) and concurrent calls are serialized through
a semaphore to bound memory. Mirrors the leviathan STT service.

Loading is guarded by a thread lock, not an ``asyncio`` one:
:meth:`SpeechToText.load` runs **inside** the worker thread, so the
primitive that has to exclude a second caller is a thread primitive. The
semaphore does not cover this — it admits ``max_concurrent`` callers, and
two of them arriving on a cold instance both read ``is_loaded`` as False
and both build a model, doubling peak memory for the lifetime of the
process. The lock and the in-flight count live in the lifecycle helper the
other loaders share, so an idle unload also never frees the model under a
transcription that is still decoding.

``faster_whisper`` / ``torch`` import lazily, so the module and its device
helpers import without the ``[genai-audio]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.stt`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.stt import (
    SpeechToText as SpeechToText,
)
from tempest_agents.genai.audio.stt import (
    resolve_audio_device as resolve_audio_device,
)
from tempest_agents.genai.audio.stt import (
    resolve_compute_type as resolve_compute_type,
)

__all__: list[str] = [
    "SpeechToText",
    "resolve_audio_device",
    "resolve_compute_type",
]
