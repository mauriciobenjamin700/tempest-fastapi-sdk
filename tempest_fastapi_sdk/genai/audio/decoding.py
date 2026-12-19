"""Bounded audio decoding shared by every audio engine.

Speech-to-text, diarization and voice enrolment all start from the same
step: turn an upload into mono float32 samples at 16 kHz. Doing that once,
here, is what lets the work a request causes be bounded in **decoded**
terms. A byte cap on the upload is not enough on its own: a container
declares its own sample rate and a codec can pack a long stretch of audio
into very few bytes, so a few kilobytes can ask for hours of samples once
they are decoded and resampled.

Two checks keep the output proportional to what was uploaded:

- the declared source rate must fall inside
  ``[MIN_SOURCE_RATE, MAX_SOURCE_RATE]``, checked from the header (WAV) or
  on every decoded frame (PyAV) **before** anything is resampled;
- the decoded duration must stay within ``max_seconds``. A WAV is read
  for at most one frame past the bound (the header's frame count is not
  trusted), and PyAV output is checked against a running sample count, so
  decoding stops as soon as the limit is passed instead of after the whole
  stream sits in memory.

Both refusals raise
:class:`~tempest_fastapi_sdk.exceptions.ValidationException`, which the
SDK's exception handlers answer with ``422``.

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.decoding`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.decoding import (
    DEFAULT_MAX_AUDIO_SECONDS as DEFAULT_MAX_AUDIO_SECONDS,
)
from tempest_agents.genai.audio.decoding import (
    MAX_CHANNELS as MAX_CHANNELS,
)
from tempest_agents.genai.audio.decoding import (
    MAX_SOURCE_RATE as MAX_SOURCE_RATE,
)
from tempest_agents.genai.audio.decoding import (
    MIN_SOURCE_RATE as MIN_SOURCE_RATE,
)
from tempest_agents.genai.audio.decoding import (
    _pyav_open_kwargs as _pyav_open_kwargs,
)
from tempest_agents.genai.audio.decoding import (
    load_audio as load_audio,
)

__all__: list[str] = [
    "DEFAULT_MAX_AUDIO_SECONDS",
    "MAX_CHANNELS",
    "MAX_SOURCE_RATE",
    "MIN_SOURCE_RATE",
    "load_audio",
]
