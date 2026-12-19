"""Self-hosted audio — speech-to-text and text-to-speech on your hardware.

`SpeechToText` (faster-whisper) interprets audio into text; `TextToSpeech`
(Coqui TTS) generates audio from text. Both load lazily and run inference
in worker threads. The engines live behind the ``[genai-audio]`` extra and
import lazily, so this package imports without it.

Names load on first access (PEP 562) through :func:`__getattr__`, so
importing this package does not import every submodule it re-exports:
the router and the SQLAlchemy voice-profile table load only when one of
their names is used. Type checkers read the names from the
``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai.audio.backends import (
        SpeechSynthesizer as SpeechSynthesizer,
    )
    from tempest_fastapi_sdk.genai.audio.backends import (
        SpeechTranscriber as SpeechTranscriber,
    )
    from tempest_fastapi_sdk.genai.audio.backends import (
        StreamingSpeechSynthesizer as StreamingSpeechSynthesizer,
    )
    from tempest_fastapi_sdk.genai.audio.bark import (
        DEFAULT_BARK_MODEL as DEFAULT_BARK_MODEL,
    )
    from tempest_fastapi_sdk.genai.audio.bark import BarkSpeech as BarkSpeech
    from tempest_fastapi_sdk.genai.audio.bark import split_for_bark as split_for_bark
    from tempest_fastapi_sdk.genai.audio.conversation import (
        ConversationTranscriber as ConversationTranscriber,
    )
    from tempest_fastapi_sdk.genai.audio.conversation import align_turns as align_turns
    from tempest_fastapi_sdk.genai.audio.decoding import (
        DEFAULT_MAX_AUDIO_SECONDS as DEFAULT_MAX_AUDIO_SECONDS,
    )
    from tempest_fastapi_sdk.genai.audio.decoding import MAX_CHANNELS as MAX_CHANNELS
    from tempest_fastapi_sdk.genai.audio.decoding import (
        MAX_SOURCE_RATE as MAX_SOURCE_RATE,
    )
    from tempest_fastapi_sdk.genai.audio.decoding import (
        MIN_SOURCE_RATE as MIN_SOURCE_RATE,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        DEFAULT_CLUSTERING_THRESHOLD as DEFAULT_CLUSTERING_THRESHOLD,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        DIARIZATION_SAMPLE_RATE as DIARIZATION_SAMPLE_RATE,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        EMBEDDING_MODEL as EMBEDDING_MODEL,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        SEGMENTATION_MODEL as SEGMENTATION_MODEL,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        DiarizationModel as DiarizationModel,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        SpeakerDiarizer as SpeakerDiarizer,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        default_cache_dir as default_cache_dir,
    )
    from tempest_fastapi_sdk.genai.audio.diarization import (
        ensure_models as ensure_models,
    )
    from tempest_fastapi_sdk.genai.audio.language import LanguageEnum as LanguageEnum
    from tempest_fastapi_sdk.genai.audio.language import (
        LanguagePreset as LanguagePreset,
    )
    from tempest_fastapi_sdk.genai.audio.language import preset_for as preset_for
    from tempest_fastapi_sdk.genai.audio.pcm import PCM_CHANNELS as PCM_CHANNELS
    from tempest_fastapi_sdk.genai.audio.pcm import PCM_CHUNK_BYTES as PCM_CHUNK_BYTES
    from tempest_fastapi_sdk.genai.audio.pcm import PCM_SAMPLE_RATE as PCM_SAMPLE_RATE
    from tempest_fastapi_sdk.genai.audio.pcm import (
        PCM_SAMPLE_WIDTH as PCM_SAMPLE_WIDTH,
    )
    from tempest_fastapi_sdk.genai.audio.pcm import PCMAligner as PCMAligner
    from tempest_fastapi_sdk.genai.audio.pcm import float_to_pcm16 as float_to_pcm16
    from tempest_fastapi_sdk.genai.audio.pcm import pcm_to_wav as pcm_to_wav
    from tempest_fastapi_sdk.genai.audio.pcm import split_pcm as split_pcm
    from tempest_fastapi_sdk.genai.audio.pcm import wav_to_pcm as wav_to_pcm
    from tempest_fastapi_sdk.genai.audio.profiles import (
        DEFAULT_MODEL_NAME as DEFAULT_MODEL_NAME,
    )
    from tempest_fastapi_sdk.genai.audio.profiles import (
        ConsentRequired as ConsentRequired,
    )
    from tempest_fastapi_sdk.genai.audio.profiles import VoiceMatch as VoiceMatch
    from tempest_fastapi_sdk.genai.audio.profiles import (
        VoiceProfileService as VoiceProfileService,
    )
    from tempest_fastapi_sdk.genai.audio.profiles import (
        pack_embedding as pack_embedding,
    )
    from tempest_fastapi_sdk.genai.audio.profiles import (
        unpack_embedding as unpack_embedding,
    )
    from tempest_fastapi_sdk.genai.audio.router import (
        DEFAULT_MAX_UPLOAD_BYTES as DEFAULT_MAX_UPLOAD_BYTES,
    )
    from tempest_fastapi_sdk.genai.audio.router import (
        EnrollmentResponseSchema as EnrollmentResponseSchema,
    )
    from tempest_fastapi_sdk.genai.audio.router import (
        ErasureResponseSchema as ErasureResponseSchema,
    )
    from tempest_fastapi_sdk.genai.audio.router import (
        VoiceProfileSchema as VoiceProfileSchema,
    )
    from tempest_fastapi_sdk.genai.audio.router import (
        make_voice_router as make_voice_router,
    )
    from tempest_fastapi_sdk.genai.audio.schemas import (
        DiarizedTranscription as DiarizedTranscription,
    )
    from tempest_fastapi_sdk.genai.audio.schemas import (
        SpeakerTurn as SpeakerTurn,
    )
    from tempest_fastapi_sdk.genai.audio.schemas import (
        Transcription as Transcription,
    )
    from tempest_fastapi_sdk.genai.audio.schemas import (
        TranscriptionSegment as TranscriptionSegment,
    )
    from tempest_fastapi_sdk.genai.audio.schemas import (
        TranscriptionWord as TranscriptionWord,
    )
    from tempest_fastapi_sdk.genai.audio.speaker_count import (
        DEFAULT_AFFINITY_PERCENTILE as DEFAULT_AFFINITY_PERCENTILE,
    )
    from tempest_fastapi_sdk.genai.audio.speaker_count import (
        DEFAULT_MAX_SPEAKERS as DEFAULT_MAX_SPEAKERS,
    )
    from tempest_fastapi_sdk.genai.audio.speaker_count import (
        affinity_report as affinity_report,
    )
    from tempest_fastapi_sdk.genai.audio.speaker_count import (
        estimate_speaker_count as estimate_speaker_count,
    )
    from tempest_fastapi_sdk.genai.audio.stt import SpeechToText as SpeechToText
    from tempest_fastapi_sdk.genai.audio.stt import (
        resolve_audio_device as resolve_audio_device,
    )
    from tempest_fastapi_sdk.genai.audio.tts import TTS_DTYPES as TTS_DTYPES
    from tempest_fastapi_sdk.genai.audio.tts import TextToSpeech as TextToSpeech
    from tempest_fastapi_sdk.genai.audio.tts import TTSDtype as TTSDtype
    from tempest_fastapi_sdk.genai.audio.tts import (
        half_xtts_transformer as half_xtts_transformer,
    )
    from tempest_fastapi_sdk.genai.audio.tts import split_for_xtts as split_for_xtts
    from tempest_fastapi_sdk.genai.audio.voiceprint import (
        DEFAULT_MATCH_THRESHOLD as DEFAULT_MATCH_THRESHOLD,
    )
    from tempest_fastapi_sdk.genai.audio.voiceprint import (
        EMBEDDING_DIMENSIONS as EMBEDDING_DIMENSIONS,
    )
    from tempest_fastapi_sdk.genai.audio.voiceprint import (
        MIN_ENROLLMENT_SECONDS as MIN_ENROLLMENT_SECONDS,
    )
    from tempest_fastapi_sdk.genai.audio.voiceprint import (
        VoiceEmbedder as VoiceEmbedder,
    )
    from tempest_fastapi_sdk.genai.audio.voiceprint import (
        cosine_similarity as cosine_similarity,
    )
    from tempest_fastapi_sdk.genai.audio.xtts_tuning import (
        XTTS_WHOLE_PAUSE_MS as XTTS_WHOLE_PAUSE_MS,
    )
    from tempest_fastapi_sdk.genai.audio.xtts_tuning import XTTSSampling as XTTSSampling
    from tempest_fastapi_sdk.genai.audio.xtts_tuning import (
        drop_final_period as drop_final_period,
    )
    from tempest_fastapi_sdk.genai.audio.xtts_tuning import silence_pcm as silence_pcm

_LAZY_ATTRIBUTES: dict[str, str] = {
    "affinity_report": "tempest_fastapi_sdk.genai.audio.speaker_count",
    "align_turns": "tempest_fastapi_sdk.genai.audio.conversation",
    "BarkSpeech": "tempest_fastapi_sdk.genai.audio.bark",
    "ConsentRequired": "tempest_fastapi_sdk.genai.audio.profiles",
    "ConversationTranscriber": "tempest_fastapi_sdk.genai.audio.conversation",
    "cosine_similarity": "tempest_fastapi_sdk.genai.audio.voiceprint",
    "DEFAULT_AFFINITY_PERCENTILE": "tempest_fastapi_sdk.genai.audio.speaker_count",
    "DEFAULT_BARK_MODEL": "tempest_fastapi_sdk.genai.audio.bark",
    "default_cache_dir": "tempest_fastapi_sdk.genai.audio.diarization",
    "DEFAULT_CLUSTERING_THRESHOLD": "tempest_fastapi_sdk.genai.audio.diarization",
    "DEFAULT_MATCH_THRESHOLD": "tempest_fastapi_sdk.genai.audio.voiceprint",
    "DEFAULT_MAX_AUDIO_SECONDS": "tempest_fastapi_sdk.genai.audio.decoding",
    "DEFAULT_MAX_SPEAKERS": "tempest_fastapi_sdk.genai.audio.speaker_count",
    "DEFAULT_MAX_UPLOAD_BYTES": "tempest_fastapi_sdk.genai.audio.router",
    "DEFAULT_MODEL_NAME": "tempest_fastapi_sdk.genai.audio.profiles",
    "DIARIZATION_SAMPLE_RATE": "tempest_fastapi_sdk.genai.audio.diarization",
    "DiarizationModel": "tempest_fastapi_sdk.genai.audio.diarization",
    "DiarizedTranscription": "tempest_fastapi_sdk.genai.audio.schemas",
    "drop_final_period": "tempest_fastapi_sdk.genai.audio.xtts_tuning",
    "EMBEDDING_DIMENSIONS": "tempest_fastapi_sdk.genai.audio.voiceprint",
    "EMBEDDING_MODEL": "tempest_fastapi_sdk.genai.audio.diarization",
    "EnrollmentResponseSchema": "tempest_fastapi_sdk.genai.audio.router",
    "ensure_models": "tempest_fastapi_sdk.genai.audio.diarization",
    "ErasureResponseSchema": "tempest_fastapi_sdk.genai.audio.router",
    "estimate_speaker_count": "tempest_fastapi_sdk.genai.audio.speaker_count",
    "float_to_pcm16": "tempest_fastapi_sdk.genai.audio.pcm",
    "half_xtts_transformer": "tempest_fastapi_sdk.genai.audio.tts",
    "LanguageEnum": "tempest_fastapi_sdk.genai.audio.language",
    "LanguagePreset": "tempest_fastapi_sdk.genai.audio.language",
    "make_voice_router": "tempest_fastapi_sdk.genai.audio.router",
    "MAX_CHANNELS": "tempest_fastapi_sdk.genai.audio.decoding",
    "MAX_SOURCE_RATE": "tempest_fastapi_sdk.genai.audio.decoding",
    "MIN_ENROLLMENT_SECONDS": "tempest_fastapi_sdk.genai.audio.voiceprint",
    "MIN_SOURCE_RATE": "tempest_fastapi_sdk.genai.audio.decoding",
    "pack_embedding": "tempest_fastapi_sdk.genai.audio.profiles",
    "PCM_CHANNELS": "tempest_fastapi_sdk.genai.audio.pcm",
    "PCM_CHUNK_BYTES": "tempest_fastapi_sdk.genai.audio.pcm",
    "PCM_SAMPLE_RATE": "tempest_fastapi_sdk.genai.audio.pcm",
    "PCM_SAMPLE_WIDTH": "tempest_fastapi_sdk.genai.audio.pcm",
    "pcm_to_wav": "tempest_fastapi_sdk.genai.audio.pcm",
    "PCMAligner": "tempest_fastapi_sdk.genai.audio.pcm",
    "preset_for": "tempest_fastapi_sdk.genai.audio.language",
    "resolve_audio_device": "tempest_fastapi_sdk.genai.audio.stt",
    "SEGMENTATION_MODEL": "tempest_fastapi_sdk.genai.audio.diarization",
    "silence_pcm": "tempest_fastapi_sdk.genai.audio.xtts_tuning",
    "SpeakerDiarizer": "tempest_fastapi_sdk.genai.audio.diarization",
    "SpeakerTurn": "tempest_fastapi_sdk.genai.audio.schemas",
    "SpeechSynthesizer": "tempest_fastapi_sdk.genai.audio.backends",
    "SpeechToText": "tempest_fastapi_sdk.genai.audio.stt",
    "SpeechTranscriber": "tempest_fastapi_sdk.genai.audio.backends",
    "split_for_bark": "tempest_fastapi_sdk.genai.audio.bark",
    "split_for_xtts": "tempest_fastapi_sdk.genai.audio.tts",
    "split_pcm": "tempest_fastapi_sdk.genai.audio.pcm",
    "StreamingSpeechSynthesizer": "tempest_fastapi_sdk.genai.audio.backends",
    "TextToSpeech": "tempest_fastapi_sdk.genai.audio.tts",
    "Transcription": "tempest_fastapi_sdk.genai.audio.schemas",
    "TranscriptionSegment": "tempest_fastapi_sdk.genai.audio.schemas",
    "TranscriptionWord": "tempest_fastapi_sdk.genai.audio.schemas",
    "TTS_DTYPES": "tempest_fastapi_sdk.genai.audio.tts",
    "TTSDtype": "tempest_fastapi_sdk.genai.audio.tts",
    "unpack_embedding": "tempest_fastapi_sdk.genai.audio.profiles",
    "VoiceEmbedder": "tempest_fastapi_sdk.genai.audio.voiceprint",
    "VoiceMatch": "tempest_fastapi_sdk.genai.audio.profiles",
    "VoiceProfileSchema": "tempest_fastapi_sdk.genai.audio.router",
    "VoiceProfileService": "tempest_fastapi_sdk.genai.audio.profiles",
    "wav_to_pcm": "tempest_fastapi_sdk.genai.audio.pcm",
    "XTTS_WHOLE_PAUSE_MS": "tempest_fastapi_sdk.genai.audio.xtts_tuning",
    "XTTSSampling": "tempest_fastapi_sdk.genai.audio.xtts_tuning",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled name would stop being an error in the consumer's code.
        Checkers read the names from the ``TYPE_CHECKING`` block instead.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "DEFAULT_AFFINITY_PERCENTILE",
    "DEFAULT_BARK_MODEL",
    "DEFAULT_CLUSTERING_THRESHOLD",
    "DEFAULT_MATCH_THRESHOLD",
    "DEFAULT_MAX_AUDIO_SECONDS",
    "DEFAULT_MAX_SPEAKERS",
    "DEFAULT_MAX_UPLOAD_BYTES",
    "DEFAULT_MODEL_NAME",
    "DIARIZATION_SAMPLE_RATE",
    "EMBEDDING_DIMENSIONS",
    "EMBEDDING_MODEL",
    "MAX_CHANNELS",
    "MAX_SOURCE_RATE",
    "MIN_ENROLLMENT_SECONDS",
    "MIN_SOURCE_RATE",
    "PCM_CHANNELS",
    "PCM_CHUNK_BYTES",
    "PCM_SAMPLE_RATE",
    "PCM_SAMPLE_WIDTH",
    "SEGMENTATION_MODEL",
    "TTS_DTYPES",
    "XTTS_WHOLE_PAUSE_MS",
    "BarkSpeech",
    "ConsentRequired",
    "ConversationTranscriber",
    "DiarizationModel",
    "DiarizedTranscription",
    "EnrollmentResponseSchema",
    "ErasureResponseSchema",
    "LanguageEnum",
    "LanguagePreset",
    "PCMAligner",
    "SpeakerDiarizer",
    "SpeakerTurn",
    "SpeechSynthesizer",
    "SpeechToText",
    "SpeechTranscriber",
    "StreamingSpeechSynthesizer",
    "TTSDtype",
    "TextToSpeech",
    "Transcription",
    "TranscriptionSegment",
    "TranscriptionWord",
    "VoiceEmbedder",
    "VoiceMatch",
    "VoiceProfileSchema",
    "VoiceProfileService",
    "XTTSSampling",
    "affinity_report",
    "align_turns",
    "cosine_similarity",
    "default_cache_dir",
    "drop_final_period",
    "ensure_models",
    "estimate_speaker_count",
    "float_to_pcm16",
    "half_xtts_transformer",
    "make_voice_router",
    "pack_embedding",
    "pcm_to_wav",
    "preset_for",
    "resolve_audio_device",
    "silence_pcm",
    "split_for_bark",
    "split_for_xtts",
    "split_pcm",
    "unpack_embedding",
    "wav_to_pcm",
]
