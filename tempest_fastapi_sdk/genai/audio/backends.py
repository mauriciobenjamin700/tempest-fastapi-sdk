"""Protocols for the speech backends ``make_genai_router`` accepts.

The ``/transcribe`` and ``/tts`` endpoints call one method each, with the
same keywords whatever runs underneath. These protocols name that shape, so
the local engines (:class:`~tempest_fastapi_sdk.genai.audio.SpeechToText`,
:class:`~tempest_fastapi_sdk.genai.audio.TextToSpeech`) and the daemon-backed
:class:`~tempest_fastapi_sdk.genai.OllamaSpeech` plug into the same router.
The required argument is positional-only so an implementation may name it
freely; the keywords are what the router passes. ``prompt`` and
``temperature`` are part of the transcription shape so code typed against
the protocol can hand a vocabulary hint to whichever backend it holds; the
router itself forwards ``prompt`` only when the request carries one, so a
backend written before those keywords existed still serves requests that do
not use them.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.backends`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.backends import (
    SpeechSynthesizer as SpeechSynthesizer,
)
from tempest_agents.genai.audio.backends import (
    SpeechTranscriber as SpeechTranscriber,
)
from tempest_agents.genai.audio.backends import (
    StreamingSpeechSynthesizer as StreamingSpeechSynthesizer,
)

__all__: list[str] = [
    "SpeechSynthesizer",
    "SpeechTranscriber",
    "StreamingSpeechSynthesizer",
]
