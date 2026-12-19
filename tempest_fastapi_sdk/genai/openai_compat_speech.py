"""Speech over the OpenAI ``/audio/transcriptions`` and ``/audio/speech`` wire.

:class:`OpenAICompatSpeech` sends audio to a remote server that speaks the
OpenAI transcription endpoint, and text to its speech endpoint, so a service
transcribes and synthesizes without running Whisper or a TTS model in its own
process. It satisfies
:class:`~tempest_fastapi_sdk.genai.audio.SpeechTranscriber` and
:class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer`, and takes the
same ``language`` / ``with_segments`` / ``with_words`` / ``prompt`` /
``temperature`` keywords as the local
:class:`~tempest_fastapi_sdk.genai.audio.SpeechToText`, so swapping one for
the other changes the line that builds the backend and nothing else.

It mirrors :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator`:
``base_url`` is the API root **including** the version segment
(``https://api.openai.com/v1``, ``https://ai.buscar.app.br/api/openai/v1``)
and ``/audio/transcriptions`` is appended; the key goes out as
``Authorization: Bearer``; the HTTP client is created lazily, owned, and
closed by :meth:`OpenAICompatSpeech.aclose`.

The request is the multipart form of the ``CreateTranscriptionRequest``
schema of the official OpenAPI document
(https://github.com/openai/openai-openapi): ``file``, ``model``, the optional
``language`` (ISO-639-1), ``prompt`` and ``temperature`` (each sent only
when given), ``response_format=verbose_json``, the format
that carries ``duration`` and ``segments``, and — only with
``with_words=True`` — the repeated ``timestamp_granularities[]`` field that
adds ``words``. The tests drive an
``httpx.MockTransport``, so what they pin is the request built here and the
response read here, not any live server.

Synthesis is the JSON body of the ``CreateSpeechRequest`` schema (``model``,
``input``, ``voice``, ``response_format``) plus two fields the OpenAI wire
does not define: ``language`` (for a multilingual model such as XTTS v2) and
``reference_audio`` (base64 of a clip to clone the voice from). A server that
does not know them may ignore or refuse them; ``tempest-ai`` reads both. The
speech model id is the ``speech_model`` constructor argument, separate from
the transcription ``model``.

Example:

    >>> speech = OpenAICompatSpeech(
    ...     "base",
    ...     api_key="tk-...",
    ...     base_url="https://ai.buscar.app.br/api/openai/v1",
    ... )
    >>> result = await speech.transcribe(audio_bytes, language="pt")

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.openai_compat_speech`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.openai_compat_speech import (
    DEFAULT_SPEECH_MODEL as DEFAULT_SPEECH_MODEL,
)
from tempest_agents.genai.openai_compat_speech import (
    SPEECH_RESPONSE_FORMAT as SPEECH_RESPONSE_FORMAT,
)
from tempest_agents.genai.openai_compat_speech import (
    STREAM_FORMAT as STREAM_FORMAT,
)
from tempest_agents.genai.openai_compat_speech import (
    STREAM_RESPONSE_FORMAT as STREAM_RESPONSE_FORMAT,
)
from tempest_agents.genai.openai_compat_speech import (
    TRANSCRIPTION_RESPONSE_FORMAT as TRANSCRIPTION_RESPONSE_FORMAT,
)
from tempest_agents.genai.openai_compat_speech import (
    OpenAICompatSpeech as OpenAICompatSpeech,
)

__all__: list[str] = [
    "DEFAULT_SPEECH_MODEL",
    "SPEECH_RESPONSE_FORMAT",
    "STREAM_FORMAT",
    "STREAM_RESPONSE_FORMAT",
    "TRANSCRIPTION_RESPONSE_FORMAT",
    "OpenAICompatSpeech",
]
