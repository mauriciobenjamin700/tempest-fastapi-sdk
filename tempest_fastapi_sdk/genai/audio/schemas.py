"""Schemas for self-hosted audio (speech-to-text).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.schemas`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.schemas import (
    DiarizedTranscription as DiarizedTranscription,
)
from tempest_agents.genai.audio.schemas import (
    SpeakerTurn as SpeakerTurn,
)
from tempest_agents.genai.audio.schemas import (
    Transcription as Transcription,
)
from tempest_agents.genai.audio.schemas import (
    TranscriptionSegment as TranscriptionSegment,
)
from tempest_agents.genai.audio.schemas import (
    TranscriptionWord as TranscriptionWord,
)

__all__: list[str] = [
    "DiarizedTranscription",
    "SpeakerTurn",
    "Transcription",
    "TranscriptionSegment",
    "TranscriptionWord",
]
