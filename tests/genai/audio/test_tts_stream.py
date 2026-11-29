"""``TextToSpeech.synthesize_stream`` and the PCM helpers it hands out.

Streamed speech is 24 kHz 16-bit mono PCM, piece by piece, so a player
starts on the first one. These tests pin, without Coqui weights: XTTS
pieces come from ``inference_stream`` with the right conditioning (built-in
speaker or a cloned clip, whose latents are cached by content), floats
become clipped little-endian int16, a model without streaming is
synthesized whole and cut, other rates are resampled to 24 kHz, and closing
the iterator stops the generation.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

np = pytest.importorskip("numpy")

from tempest_fastapi_sdk.genai.audio import (  # noqa: E402
    PCM_SAMPLE_RATE,
    PCMAligner,
    StreamingSpeechSynthesizer,
    TextToSpeech,
    drop_final_period,
    float_to_pcm16,
    pcm_to_wav,
    split_for_xtts,
    split_pcm,
    wav_to_pcm,
)

SPEAKER: str = "Ana Florence"


class FakeXtts:
    """XTTS model stand-in: speakers, cloning latents and a streaming loop.

    Attributes:
        pieces (int): How many pieces ``inference_stream`` yields; ``0``
            means forever (to test cancellation).
        produced (int): Pieces actually produced.
        calls (list[tuple[Any, ...]]): ``inference_stream`` arguments seen.
        clone_calls (int): How many times latents were computed from a clip.
    """

    def __init__(self, pieces: int = 3) -> None:
        """Build the speaker table and counters.

        Args:
            pieces (int): Pieces per synthesis (``0`` = endless).
        """
        self.pieces: int = pieces
        self.produced: int = 0
        self.calls: list[tuple[Any, ...]] = []
        self.clone_calls: int = 0
        self.args: Any = type("Args", (), {"output_sample_rate": 24000})()
        self.tokenizer: Any = type("Tok", (), {"char_limits": {"pt": 40}})()
        self.speaker_manager: Any = type(
            "Speakers",
            (),
            {
                "speakers": {
                    SPEAKER: {
                        "gpt_cond_latent": np.full(2, 0.5, dtype=np.float32),
                        "speaker_embedding": np.ones(2, dtype=np.float32),
                    }
                }
            },
        )()

    def get_conditioning_latents(self, audio_path: list[str]) -> tuple[Any, Any]:
        """Return latents for a clip, reading it to prove it exists.

        Args:
            audio_path (list[str]): The clip paths.

        Returns:
            tuple[Any, Any]: Stand-in latents.
        """
        self.clone_calls += 1
        assert Path(audio_path[0]).read_bytes()
        return np.zeros(2, dtype=np.float32), np.zeros(2, dtype=np.float32)

    def inference_stream(
        self,
        text: str,
        language: str,
        gpt_cond_latent: Any,
        speaker_embedding: Any,
        **kwargs: Any,
    ) -> Any:
        """Yield float waveforms, one per piece.

        Args:
            text (str): The text.
            language (str): The language code.
            gpt_cond_latent (Any): The GPT conditioning.
            speaker_embedding (Any): The speaker embedding.
            **kwargs (Any): Streaming options.

        Yields:
            Any: 0.1 s of float samples per piece.
        """
        self.calls.append((text, language, gpt_cond_latent, kwargs))
        while self.pieces == 0 or self.produced < self.pieces:
            self.produced += 1
            yield np.full(2400, 0.25, dtype=np.float32)


class FakeVoice:
    """``TTS.api.TTS`` stand-in exposing ``synthesizer.tts_model``."""

    def __init__(self, model: Any) -> None:
        """Hold the model.

        Args:
            model (Any): The underlying model.
        """
        self.synthesizer: Any = type("Synth", (), {"tts_model": model})()


class FakePlainVoice:
    """A non-streaming Coqui voice that writes a 22.05 kHz WAV."""

    def __init__(self) -> None:
        """Expose a model without ``inference_stream``."""
        self.synthesizer: Any = type("Synth", (), {"tts_model": object()})()

    def tts_to_file(self, *, text: str, file_path: str, **kwargs: Any) -> None:
        """Write one second of silence at 22050 Hz.

        Args:
            text (str): Ignored.
            file_path (str): Where to write.
            **kwargs (Any): Ignored.
        """
        Path(file_path).write_bytes(pcm_to_wav(b"\x00\x00" * 22050, 22050))


def _voice(fake: Any) -> TextToSpeech:
    """Build a CPU voice that already holds ``fake``.

    Args:
        fake (Any): The loaded voice stand-in.

    Returns:
        TextToSpeech: The voice under test.
    """
    tts = TextToSpeech(device="cpu")
    tts._tts = fake
    return tts


async def _collect(stream: Any) -> list[bytes]:
    """Drain an async iterator.

    Args:
        stream (Any): The iterator.

    Returns:
        list[bytes]: Every piece.
    """
    return [piece async for piece in stream]


def test_voice_satisfies_the_streaming_protocol() -> None:
    """``TextToSpeech`` is a ``StreamingSpeechSynthesizer``."""
    assert isinstance(TextToSpeech(device="cpu"), StreamingSpeechSynthesizer)


async def test_xtts_streams_one_pcm_piece_per_generated_chunk() -> None:
    """Built-in speaker: three float pieces become three int16 pieces."""
    model = FakeXtts(pieces=3)
    pieces = await _collect(
        _voice(FakeVoice(model)).synthesize_stream(
            "olá", language="pt", speaker=SPEAKER
        )
    )

    assert len(pieces) == 3
    assert all(len(piece) == 2400 * 2 for piece in pieces)
    samples = np.frombuffer(pieces[0], dtype="<i2")
    assert samples[0] == round(0.25 * 32767)
    text, language, latent, kwargs = model.calls[0]
    assert (text, language) == ("olá", "pt")
    assert latent[0] == pytest.approx(0.5)
    assert kwargs["enable_text_splitting"] is False


async def test_cloning_latents_are_computed_once_per_clip() -> None:
    """The same clip twice computes its latents once (cached by content)."""
    model = FakeXtts(pieces=1)
    voice = _voice(FakeVoice(model))
    clip = b"RIFF" + b"\x01" * 64

    await _collect(voice.synthesize_stream("a", language="pt", speaker_wav=clip))
    await _collect(voice.synthesize_stream("b", language="pt", speaker_wav=clip))

    assert model.clone_calls == 1


async def test_unknown_speaker_without_clip_is_refused() -> None:
    """XTTS streaming needs a speaker or a clip to condition on."""
    voice = _voice(FakeVoice(FakeXtts()))

    with pytest.raises(ValueError, match="speaker"):
        await _collect(voice.synthesize_stream("a", speaker="nobody"))


async def test_non_streaming_model_is_cut_and_resampled() -> None:
    """A 22.05 kHz voice is synthesized whole and handed out at 24 kHz."""
    pieces = await _collect(_voice(FakePlainVoice()).synthesize_stream("olá"))

    pcm = b"".join(pieces)
    assert all(len(piece) % 2 == 0 for piece in pieces)
    assert len(pcm) // 2 == PCM_SAMPLE_RATE
    assert len(pieces) == 4


async def test_closing_the_stream_stops_the_generation() -> None:
    """An endless synthesis stops soon after the consumer goes away."""
    model = FakeXtts(pieces=0)
    stream = _voice(FakeVoice(model)).synthesize_stream("a", speaker=SPEAKER)

    first = await stream.__anext__()
    await stream.aclose()
    produced = model.produced
    await asyncio.sleep(0.05)

    assert first
    assert model.produced == produced


def test_float_to_pcm16_clips_and_resamples() -> None:
    """Out-of-range floats clip; 12 kHz doubles in length at 24 kHz."""
    pcm = float_to_pcm16(np.array([2.0, -2.0, 0.0], dtype=np.float32), 24000)
    assert list(np.frombuffer(pcm, dtype="<i2")) == [32767, -32767, 0]

    doubled = float_to_pcm16(np.zeros(100, dtype=np.float32), 12000)
    assert len(doubled) // 2 == 200


def test_pcm_wav_round_trip_and_split() -> None:
    """``pcm_to_wav`` and ``wav_to_pcm`` invert; ``split_pcm`` keeps samples."""
    pcm = b"\x01\x00" * 1000
    back, rate = wav_to_pcm(pcm_to_wav(pcm))

    assert (back, rate) == (pcm, PCM_SAMPLE_RATE)
    assert [len(p) for p in split_pcm(pcm, chunk_bytes=301)] == [300] * 6 + [200]
    with pytest.raises(ValueError, match="even"):
        pcm_to_wav(b"\x01")


def test_aligner_holds_the_odd_byte() -> None:
    """A sample split across two reads is joined, never cut."""
    aligner = PCMAligner()

    assert aligner.feed(b"\x01\x02\x03") == b"\x01\x02"
    assert aligner.pending == b"\x03"
    assert aligner.feed(b"\x04\x05") == b"\x03\x04"
    assert aligner.pending == b"\x05"


async def test_long_text_is_split_without_spacy() -> None:
    """Text past the language limit streams part by part, never via spaCy."""
    model = FakeXtts(pieces=1)
    text = (
        "Primeira frase curta. "
        "Uma segunda frase bem mais longa, com uma vírgula no meio dela. Fim."
    )

    await _collect(
        _voice(FakeVoice(model)).synthesize_stream(
            text, language="pt-BR", speaker=SPEAKER
        )
    )

    texts = [call[0] for call in model.calls]
    assert len(texts) > 1
    assert all(len(part) <= 40 for part in texts)
    assert texts == [drop_final_period(part) for part in split_for_xtts(text, 40)]
    assert " ".join(texts).replace(".", "").split() == text.replace(".", "").split()
    assert all(call[3]["enable_text_splitting"] is False for call in model.calls)


def test_split_for_xtts_packs_sentences_and_cuts_long_ones() -> None:
    """Short sentences are packed; long ones cut at commas, then words."""
    assert split_for_xtts("Um. Dois. Três.", 250) == ["Um. Dois. Três."]
    parts = split_for_xtts("Frase curta. " + "palavra " * 30 + "fim.", 50)
    assert all(len(part) <= 50 for part in parts)
    assert parts[0] == "Frase curta."
    assert split_for_xtts("   ", 50) == []
