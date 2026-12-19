"""Language presets for audio — pick ``pt-BR`` / ``en-US``, not model codes.

STT and TTS want different identifiers per language (Whisper wants ``"pt"``,
Coqui wants a model id). A :class:`LanguageEnum` member hides that: choose
``LanguageEnum.PT_BR`` and the SDK resolves the Whisper code and a sensible
default TTS model for you. Dependency-free — imports without the
``[genai-audio]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.language`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.language import (
    LanguageEnum as LanguageEnum,
)
from tempest_agents.genai.audio.language import (
    LanguagePreset as LanguagePreset,
)
from tempest_agents.genai.audio.language import (
    preset_for as preset_for,
)
from tempest_agents.genai.audio.language import (
    tts_language as tts_language,
)
from tempest_agents.genai.audio.language import (
    whisper_language as whisper_language,
)

__all__: list[str] = [
    "LanguageEnum",
    "LanguagePreset",
    "preset_for",
    "tts_language",
    "whisper_language",
]
