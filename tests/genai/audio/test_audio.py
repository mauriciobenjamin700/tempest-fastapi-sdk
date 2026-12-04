"""Tests for self-hosted audio (STT/TTS) — logic + state (no engines in CI)."""

from __future__ import annotations

import builtins
import importlib.util
import inspect
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tempest_fastapi_sdk.genai.audio import (
    SpeechToText,
    TextToSpeech,
    resolve_audio_device,
)
from tempest_fastapi_sdk.genai.audio.stt import resolve_compute_type


class TestResolvers:
    def test_fixed_device(self) -> None:
        assert resolve_audio_device("cpu") == "cpu"

    def test_auto_without_torch_is_cpu(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """No torch means no way to see a GPU, so ``auto`` lands on cpu.

        The import is blocked rather than left to the host: asserting the bare
        outcome would pass only on a CPU-only machine and fail on every
        developer box with a working CUDA install.
        """
        real_import = builtins.__import__

        def no_torch(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "torch" or name.startswith("torch."):
                raise ImportError("no module named torch")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_torch)
        assert resolve_audio_device("auto") == "cpu"

    def test_auto_without_torch_says_so(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A missing torch and a missing GPU are not the same answer.

        Folding them together transcribed on the CPU of a GPU machine with no
        sign at all, and the slowdown read as faster-whisper being slow
        (issue #191).
        """
        real_import = builtins.__import__

        def no_torch(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "torch" or name.startswith("torch."):
                raise ImportError("no module named torch")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_torch)
        with caplog.at_level("WARNING"):
            assert resolve_audio_device("auto") == "cpu"

        assert "torch is not installed" in caplog.text

    def test_auto_with_a_cuda_gpu_is_cuda(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A visible CUDA device wins ``auto``."""
        torch = pytest.importorskip("torch")
        monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
        assert resolve_audio_device("auto") == "cuda"

    def test_auto_with_torch_but_no_gpu_is_cpu(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Torch installed but no device visible still resolves to cpu."""
        torch = pytest.importorskip("torch")
        monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
        assert resolve_audio_device("auto") == "cpu"

    def test_compute_type_auto(self) -> None:
        assert resolve_compute_type("auto", "cuda") == "float16"
        assert resolve_compute_type("auto", "cpu") == "int8"

    def test_compute_type_explicit(self) -> None:
        assert resolve_compute_type("int8_float16", "cuda") == "int8_float16"


class _FakeWord:
    def __init__(self, word: str, start: float, end: float, probability: float) -> None:
        self.word = word
        self.start = start
        self.end = end
        self.probability = probability


class _FakeSegment:
    def __init__(
        self,
        start: float,
        end: float,
        text: str,
        words: list[_FakeWord] | None = None,
    ) -> None:
        self.start = start
        self.end = end
        self.text = text
        self.words = words


class _FakeInfo:
    language = "pt"
    language_probability = 0.97
    duration = 3.5


class _FakeWhisperModel:
    """Records transcribe kwargs and returns canned segments + info."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def transcribe(self, source: object, **kwargs: object) -> tuple[object, object]:
        self.calls.append(kwargs)
        words = (
            [_FakeWord(" olá", 0.0, 0.6, 0.97), _FakeWord(" de", 0.6, 1.0, 0.42)]
            if kwargs.get("word_timestamps")
            else None
        )
        return iter([_FakeSegment(0.0, 1.0, "olá ", words)]), _FakeInfo()


@pytest.fixture
def clip_wav(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Write a short 16 kHz WAV as ``clip.wav`` in a fresh working directory.

    ``SpeechToText`` decodes the audio itself before the model sees it, so
    the path the tests pass has to be a real recording.
    """
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "clip.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(b"\x00\x00" * 1_600)
    return path


@pytest.mark.usefixtures("clip_wav")
class TestSpeechToText:
    def test_init_resolves(self) -> None:
        stt = SpeechToText("base", device="cpu")
        assert stt.device == "cpu"
        assert stt.compute_type == "int8"
        assert stt.is_loaded is False

    def test_init_stores_beam_and_vad(self) -> None:
        stt = SpeechToText(device="cpu", beam_size=8, vad_filter=False)
        assert stt.beam_size == 8
        assert stt.vad_filter is False

    async def test_transcribe_forwards_knobs_and_language_probability(self) -> None:
        stt = SpeechToText(device="cpu", beam_size=8, vad_filter=False)
        stt._model = _FakeWhisperModel()  # pre-loaded -> load() short-circuits
        result = await stt.transcribe("clip.wav", language="pt")
        assert stt._model.calls[0] == {
            "language": "pt",
            "beam_size": 8,
            "vad_filter": False,
            "condition_on_previous_text": True,
        }
        assert result.text == "olá"
        assert result.language == "pt"
        assert result.language_probability == 0.97
        assert result.duration == 3.5
        assert len(result.segments) == 1

    async def test_transcribe_per_call_overrides_win(self) -> None:
        stt = SpeechToText(device="cpu", beam_size=5, vad_filter=True)
        stt._model = _FakeWhisperModel()
        await stt.transcribe("clip.wav", beam_size=1, vad_filter=False)
        assert stt._model.calls[0]["beam_size"] == 1
        assert stt._model.calls[0]["vad_filter"] is False

    async def test_prompt_temperature_and_hotwords_reach_faster_whisper(self) -> None:
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        await stt.transcribe(
            "clip.wav",
            prompt="Picos, Teresina",
            temperature=0.0,
            hotwords="Parnaíba",
        )
        call = stt._model.calls[0]
        assert call["initial_prompt"] == "Picos, Teresina"
        assert call["temperature"] == 0.0
        assert call["hotwords"] == "Parnaíba"

    async def test_unset_hints_keep_faster_whisper_defaults(self) -> None:
        """Unset hints are not sent, so the temperature ladder stays."""
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        await stt.transcribe("clip.wav")
        call = stt._model.calls[0]
        assert "initial_prompt" not in call
        assert "temperature" not in call
        assert "hotwords" not in call

    async def test_with_words_asks_for_word_timestamps_and_strips(self) -> None:
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        result = await stt.transcribe("clip.wav", with_words=True)
        assert stt._model.calls[0]["word_timestamps"] is True
        assert [(w.word, w.start, w.end, w.probability) for w in result.words] == [
            ("olá", 0.0, 0.6, 0.97),
            ("de", 0.6, 1.0, 0.42),
        ]

    async def test_without_words_word_timestamps_is_not_sent(self) -> None:
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        result = await stt.transcribe("clip.wav")
        assert "word_timestamps" not in stt._model.calls[0]
        assert result.words == []

    async def test_with_words_reaches_the_batched_pipeline(self) -> None:
        stt = SpeechToText(device="cpu", batch_size=4)
        pipeline = _FakeWhisperModel()
        stt._model = _FakeWhisperModel()
        stt._pipeline = pipeline
        result = await stt.transcribe("clip.wav", with_words=True)
        assert pipeline.calls[0]["word_timestamps"] is True
        assert len(result.words) == 2

    async def test_prompt_reaches_the_batched_pipeline(self) -> None:
        stt = SpeechToText(device="cpu", batch_size=4)
        pipeline = _FakeWhisperModel()
        stt._model = _FakeWhisperModel()
        stt._pipeline = pipeline
        await stt.transcribe("clip.wav", prompt="Picos")
        assert pipeline.calls[0]["initial_prompt"] == "Picos"

    def test_hint_names_exist_on_the_installed_faster_whisper(self) -> None:
        """The keywords are real parameters of both faster-whisper engines."""
        faster_whisper = pytest.importorskip("faster_whisper")
        for engine in (
            faster_whisper.WhisperModel,
            faster_whisper.BatchedInferencePipeline,
        ):
            parameters = inspect.signature(engine.transcribe).parameters
            for name in (
                "initial_prompt",
                "temperature",
                "hotwords",
                "word_timestamps",
            ):
                assert name in parameters

    async def test_condition_on_previous_text_is_forwarded_when_off(self) -> None:
        """Turning it off reaches faster-whisper, it is not just stored."""
        stt = SpeechToText(device="cpu", condition_on_previous_text=False)
        stt._model = _FakeWhisperModel()
        await stt.transcribe("clip.wav")
        assert stt._model.calls[0]["condition_on_previous_text"] is False

    async def test_batch_size_reaches_the_batched_pipeline(self) -> None:
        """With ``batch_size`` set, the pipeline decodes — not the model.

        The batched path is a different object with a different call
        signature; asserting on the model would pass while the batch size
        went nowhere.
        """
        stt = SpeechToText(device="cpu", batch_size=4)
        pipeline = _FakeWhisperModel()
        stt._model = _FakeWhisperModel()
        stt._pipeline = pipeline

        await stt.transcribe("clip.wav")

        assert pipeline.calls[0]["batch_size"] == 4
        assert stt._model.calls == []

    def test_batch_size_without_vad_is_refused(self) -> None:
        """Batching consumes VAD spans, so the pair is checked up front.

        Raising at construction rather than on the first transcription is
        the point: the second failure arrives inside a worker, minutes
        later, with the audio already uploaded.
        """
        with pytest.raises(ValueError, match="vad_filter"):
            SpeechToText(device="cpu", batch_size=8, vad_filter=False)

    def test_batch_size_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="batch_size"):
            SpeechToText(device="cpu", batch_size=0)

    async def test_on_progress_is_called_per_segment(self) -> None:
        """The callback sees each segment end against the total duration."""
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        seen: list[tuple[float, float]] = []

        await stt.transcribe("clip.wav", on_progress=lambda a, b: seen.append((a, b)))

        assert seen == [(1.0, 3.5)]

    async def test_transcribe_without_on_progress_still_works(self) -> None:
        """The callback is optional; omitting it changes nothing."""
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        result = await stt.transcribe("clip.wav")
        assert result.text == "olá"

    @pytest.mark.parametrize(
        "source",
        [
            "http://127.0.0.1:9/internal/admin-only.wav",
            "concat:/etc/hosts|/etc/hosts",
            "subfile,,start,0,end,0,,:/etc/hosts",
            "/nonexistent/clip.wav",
        ],
    )
    async def test_non_file_string_never_reaches_the_decoder(self, source: str) -> None:
        """A URL or FFmpeg protocol string is refused before the engine runs.

        faster-whisper hands a string straight to ``av.open``, which resolves
        FFmpeg protocols, so only a file object may reach it.
        """
        stt = SpeechToText(device="cpu")
        stt._model = _FakeWhisperModel()
        with pytest.raises(FileNotFoundError):
            await stt.transcribe(source)
        assert stt._model.calls == []

    async def test_local_file_reaches_the_engine_as_decoded_samples(
        self, clip_wav: Path
    ) -> None:
        """A real path is opened by the SDK; the engine gets samples, not a path."""
        import numpy as np

        seen: list[object] = []

        class _Recording(_FakeWhisperModel):
            def transcribe(
                self, source: object, **kwargs: object
            ) -> tuple[object, object]:
                seen.append(source)
                return super().transcribe(source, **kwargs)

        stt = SpeechToText(device="cpu")
        stt._model = _Recording()
        result = await stt.transcribe(str(clip_wav))
        assert result.text == "olá"
        assert isinstance(seen[0], np.ndarray)

    def test_pyav_only_ever_receives_a_file_object(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The shared decoder opens the path itself before calling ``av.open``.

        FFmpeg resolves protocol prefixes in a string, so a string reaching
        ``av.open`` is the defect this pins, whichever engine decodes.
        """
        from tempest_fastapi_sdk.genai.audio import decoding

        clip = tmp_path / "clip.mp3"
        clip.write_bytes(b"not-a-wav")
        opened: list[object] = []

        class _StopError(Exception):
            pass

        def _open(source: object, **_: object) -> object:
            opened.append(source)
            raise _StopError

        fake_av = SimpleNamespace(
            __version__="19.0.2",
            error=SimpleNamespace(FFmpegError=_StopError, InvalidDataError=_StopError),
            audio=SimpleNamespace(
                resampler=SimpleNamespace(AudioResampler=lambda **_: object()),
            ),
            open=_open,
        )
        monkeypatch.setattr(decoding, "_pyav", lambda: fake_av)
        with pytest.raises((_StopError, ValueError)):
            decoding.load_audio(str(clip), target_rate=16_000)
        assert opened
        assert not isinstance(opened[0], str)
        assert getattr(opened[0], "read", None) is not None

    def test_bad_concurrency(self) -> None:
        with pytest.raises(ValueError):
            SpeechToText(max_concurrent=0)

    def test_unload_noop(self) -> None:
        stt = SpeechToText(device="cpu")
        stt.unload()
        assert stt.is_loaded is False

    @pytest.mark.skipif(
        importlib.util.find_spec("faster_whisper") is not None,
        reason="faster-whisper installed; the missing-extra path can't be exercised",
    )
    async def test_transcribe_without_extra_raises(self) -> None:
        stt = SpeechToText(device="cpu")
        with pytest.raises(ImportError, match=r"\[genai-audio\]"):
            await stt.transcribe("clip.wav")


class TestTextToSpeech:
    def test_init(self) -> None:
        tts = TextToSpeech(device="cpu")
        assert tts.device == "cpu"
        assert tts.is_loaded is False

    def test_bad_concurrency(self) -> None:
        with pytest.raises(ValueError):
            TextToSpeech(max_concurrent=0)

    @pytest.mark.skipif(
        importlib.util.find_spec("TTS") is not None,
        reason="coqui-tts installed; the missing-extra path can't be exercised",
    )
    async def test_synthesize_without_extra_raises(self) -> None:
        tts = TextToSpeech(device="cpu")
        with pytest.raises(ImportError, match=r"\[genai-audio\]"):
            await tts.synthesize("olá")
