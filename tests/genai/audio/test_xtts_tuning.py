"""XTTS sampling settings, the final period and the joins between parts.

XTTS reads a final period aloud ("ponto") about one sentence in five, so
both synthesis paths drop it; both take the same :class:`XTTSSampling`, and
the whole-text path joins its parts with :data:`XTTS_WHOLE_PAUSE_MS` of
silence the way Coqui's ``tts_to_file`` did. These tests pin that without
Coqui weights, on a stand-in model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

np = pytest.importorskip("numpy")

from tempest_fastapi_sdk.genai.audio import (  # noqa: E402
    PCM_SAMPLE_RATE,
    XTTS_WHOLE_PAUSE_MS,
    TextToSpeech,
    XTTSSampling,
    drop_final_period,
    silence_pcm,
    wav_to_pcm,
)

SPEAKER: str = "Ana Florence"
PART_SAMPLES: int = 2400


class FakeXtts:
    """XTTS stand-in recording the text and options of every call.

    Attributes:
        calls (list[tuple[str, str, dict[str, Any]]]): ``(method, text,
            options)`` per call, ``method`` being ``inference`` or
            ``inference_stream``.
    """

    def __init__(self) -> None:
        """Build the speaker table and the language limit."""
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.args: Any = type("Args", (), {"output_sample_rate": 24000})()
        self.tokenizer: Any = type("Tok", (), {"char_limits": {"pt": 40}})()
        self.speaker_manager: Any = type(
            "Speakers",
            (),
            {
                "speakers": {
                    SPEAKER: {
                        "gpt_cond_latent": np.zeros(2, dtype=np.float32),
                        "speaker_embedding": np.zeros(2, dtype=np.float32),
                    }
                }
            },
        )()

    def inference(
        self,
        text: str,
        language: str,
        gpt_cond_latent: Any,
        speaker_embedding: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Return one part's waveform, as Coqui's ``inference`` does.

        Args:
            text (str): The part.
            language (str): The language code.
            gpt_cond_latent (Any): The GPT conditioning.
            speaker_embedding (Any): The speaker embedding.
            **kwargs (Any): Sampling options.

        Returns:
            dict[str, Any]: ``{"wav": samples}``, 0.1 s at 0.5.
        """
        self.calls.append(("inference", text, kwargs))
        return {"wav": np.full(PART_SAMPLES, 0.5, dtype=np.float32)}

    def inference_stream(
        self,
        text: str,
        language: str,
        gpt_cond_latent: Any,
        speaker_embedding: Any,
        **kwargs: Any,
    ) -> Any:
        """Yield one piece per part.

        Args:
            text (str): The part.
            language (str): The language code.
            gpt_cond_latent (Any): The GPT conditioning.
            speaker_embedding (Any): The speaker embedding.
            **kwargs (Any): Streaming and sampling options.

        Yields:
            Any: 0.1 s of samples at 0.5.
        """
        self.calls.append(("inference_stream", text, kwargs))
        yield np.full(PART_SAMPLES, 0.5, dtype=np.float32)


class FakeVoice:
    """``TTS.api.TTS`` stand-in exposing ``synthesizer.tts_model``."""

    def __init__(self, model: FakeXtts) -> None:
        """Hold the model.

        Args:
            model (FakeXtts): The underlying model.
        """
        self.synthesizer: Any = type("Synth", (), {"tts_model": model})()

    def tts_to_file(self, **kwargs: Any) -> None:
        """Fail: an XTTS voice must not go through Coqui's splitter.

        Args:
            **kwargs (Any): Ignored.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("XTTS synthesis reached tts_to_file")


def voice_with(model: FakeXtts, **options: Any) -> TextToSpeech:
    """Build a CPU voice already holding ``model``.

    Args:
        model (FakeXtts): The stand-in model.
        **options (Any): ``TextToSpeech`` keyword arguments.

    Returns:
        TextToSpeech: The voice under test.
    """
    voice = TextToSpeech(device="cpu", **options)
    voice._tts = FakeVoice(model)
    return voice


TWO_PARTS: str = "Primeira frase curta. Segunda frase também curta."


def test_sampling_keeps_only_the_given_settings() -> None:
    """Fields left ``None`` are not sent, so Coqui's defaults apply."""
    assert XTTSSampling().as_kwargs() == {}
    assert XTTSSampling(temperature=0.6, top_k=30, speed=1.1).as_kwargs() == {
        "temperature": 0.6,
        "top_k": 30,
        "speed": 1.1,
    }


@pytest.mark.parametrize(
    "options",
    [
        {"temperature": 0.0},
        {"repetition_penalty": -1.0},
        {"speed": 0.0},
        {"top_p": 0.0},
        {"top_p": 1.5},
        {"top_k": 0},
    ],
)
def test_sampling_refuses_values_the_gpt_cannot_use(options: dict[str, Any]) -> None:
    """A temperature of zero or a ``top_p`` past one fails at construction."""
    with pytest.raises(ValueError):
        XTTSSampling(**options)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tudo certo.", "Tudo certo"),
        ("Tudo certo.  ", "Tudo certo"),
        ("Tudo certo?", "Tudo certo?"),
        ("Tudo certo!", "Tudo certo!"),
        ("E então...", "E então..."),
        ("E então…", "E então…"),
        ("Sem ponto", "Sem ponto"),
        ("Um. Dois.", "Um. Dois"),
    ],
)
def test_only_the_final_period_goes(text: str, expected: str) -> None:
    """The last period is dropped; ellipses, ``?`` and ``!`` stay."""
    assert drop_final_period(text) == expected


def test_silence_has_the_requested_length() -> None:
    """250 ms at 24 kHz is 6000 zero samples; a negative length is empty."""
    assert silence_pcm(250) == bytes(6000 * 2)
    assert silence_pcm(-5) == b""


def test_negative_pause_is_refused() -> None:
    """``pause_ms`` below zero fails at construction."""
    with pytest.raises(ValueError, match="pause_ms"):
        TextToSpeech(device="cpu", pause_ms=-1)


async def test_stream_drops_the_period_and_sends_the_sampling() -> None:
    """Each streamed part loses its final period and carries the settings."""
    model = FakeXtts()
    voice = voice_with(model, sampling=XTTSSampling(temperature=0.65, top_p=0.9))

    pieces = [
        piece
        async for piece in voice.synthesize_stream(
            TWO_PARTS, language="pt", speaker=SPEAKER
        )
    ]

    assert [text for _, text, _ in model.calls] == [
        "Primeira frase curta",
        "Segunda frase também curta",
    ]
    assert all(options["temperature"] == 0.65 for _, _, options in model.calls)
    assert all(options["top_p"] == 0.9 for _, _, options in model.calls)
    assert len(b"".join(pieces)) == 2 * PART_SAMPLES * 2


async def test_stream_keeps_the_period_when_asked() -> None:
    """``drop_final_period=False`` sends the text as written."""
    model = FakeXtts()
    voice = voice_with(model, drop_final_period=False)

    async for _ in voice.synthesize_stream("Uma frase.", speaker=SPEAKER):
        pass

    assert model.calls[0][1] == "Uma frase."


async def test_stream_pauses_between_parts_when_configured() -> None:
    """``pause_ms`` puts silence between parts, never before the first."""
    model = FakeXtts()
    voice = voice_with(model, pause_ms=100)

    pieces = [
        piece
        async for piece in voice.synthesize_stream(
            TWO_PARTS, language="pt", speaker=SPEAKER
        )
    ]

    assert pieces[1] == silence_pcm(100)
    assert pieces[0] != silence_pcm(100)
    assert len(pieces) == 3


async def test_whole_synthesis_shares_the_xtts_path(tmp_path: Path) -> None:
    """``synthesize`` splits, drops periods, samples and pauses like Coqui did."""
    model = FakeXtts()
    voice = voice_with(model, sampling=XTTSSampling(repetition_penalty=5.0))
    target = tmp_path / "out.wav"

    wav = await voice.synthesize(
        TWO_PARTS, language="pt", speaker=SPEAKER, out_path=target
    )

    pcm, rate = wav_to_pcm(wav)
    pause_samples = XTTS_WHOLE_PAUSE_MS * PCM_SAMPLE_RATE // 1000
    assert rate == PCM_SAMPLE_RATE
    assert len(pcm) // 2 == 2 * PART_SAMPLES + pause_samples
    assert target.read_bytes() == wav
    assert [(method, text) for method, text, _ in model.calls] == [
        ("inference", "Primeira frase curta"),
        ("inference", "Segunda frase também curta"),
    ]
    assert all(
        options["repetition_penalty"] == 5.0
        and options["enable_text_splitting"] is False
        for _, _, options in model.calls
    )


async def test_whole_synthesis_without_pause() -> None:
    """``pause_ms=0`` joins the parts back to back."""
    model = FakeXtts()
    voice = voice_with(model, pause_ms=0)

    wav = await voice.synthesize(TWO_PARTS, language="pt", speaker=SPEAKER)

    pcm, _ = wav_to_pcm(wav)
    assert len(pcm) // 2 == 2 * PART_SAMPLES
