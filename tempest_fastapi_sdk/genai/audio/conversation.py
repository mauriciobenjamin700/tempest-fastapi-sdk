"""Transcribe a conversation and attribute each line to a speaker.

Joins the two halves the SDK already has — diarization (*who spoke
when*) and speech-to-text (*what was said*) — by overlapping their
timelines.

**The recording is transcribed once, not once per turn.** Feeding
Whisper isolated two-second clips throws away the context it uses to
decide wording and punctuation, and costs one model invocation per turn.
Transcribing whole and then attributing is both cheaper and better, and
it is what the established tools do.

The cost of that choice is the alignment itself: a Whisper segment can
straddle a speaker change, and the whole segment then lands on whichever
speaker holds more of it. :func:`align_turns` reports the overlap it
used, so a caller can see when attribution was close.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.conversation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.conversation import (
    ConversationTranscriber as ConversationTranscriber,
)
from tempest_agents.genai.audio.conversation import (
    IdentifiedVoice as IdentifiedVoice,
)
from tempest_agents.genai.audio.conversation import (
    VoiceIdentifier as VoiceIdentifier,
)
from tempest_agents.genai.audio.conversation import (
    align_turns as align_turns,
)

__all__: list[str] = [
    "ConversationTranscriber",
    "IdentifiedVoice",
    "VoiceIdentifier",
    "align_turns",
]
