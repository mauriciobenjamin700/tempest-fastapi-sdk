"""Text-to-speech on your own hardware, via Coqui TTS.

`TextToSpeech` generates audio from text with Coqui TTS. The model loads
once and is reused; each synthesis runs in a worker thread
(``asyncio.to_thread``) and concurrent calls are serialized through a
semaphore. Mirrors the leviathan TTS service.

``TTS`` / ``torch`` import lazily, so the module and its device helper
import without the ``[genai-tts-coqui]`` extra. Coqui lives in that extra and
not in ``[genai-audio]`` since v0.349.0 (#723): the ``torchaudio`` it needs
broke Bark on a GPU once installed next to speech-to-text.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

from tempest_fastapi_sdk.genai.audio.language import (
    LanguageEnum,
    preset_for,
    tts_language,
)
from tempest_fastapi_sdk.genai.audio.pcm import (
    PCM_SAMPLE_RATE,
    float_to_pcm16,
    pcm_to_wav,
    split_pcm,
    wav_to_pcm,
)
from tempest_fastapi_sdk.genai.audio.stt import resolve_audio_device
from tempest_fastapi_sdk.genai.audio.xtts_tuning import (
    XTTS_WHOLE_PAUSE_MS,
    XTTSSampling,
    drop_final_period,
    silence_pcm,
)
from tempest_fastapi_sdk.utils._lifecycle import ModelLifecycle

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from pathlib import Path

    import torch

TTSDtype = Literal["auto", "float32", "float16"]
"""Precision of a Coqui voice's weights; see :class:`TextToSpeech`."""

TTS_DTYPES: Final[tuple[str, ...]] = get_args(TTSDtype)
"""Every accepted ``dtype`` value."""

XTTS_STREAM_CHUNK_TOKENS: Final[int] = 20
"""GPT tokens per streamed XTTS piece (Coqui's ``stream_chunk_size`` default).

About 0.2 s of audio decoded per piece: smaller pieces start sooner and cost
more HiFi-GAN passes.
"""

XTTS_DEFAULT_CHAR_LIMIT: Final[int] = 250
"""Characters per XTTS piece when the model names no limit for the language.

Coqui's tokenizer keeps per-language limits (203 for ``pt``, 250 for
``en``); past them the audio may come out truncated.
"""

_SENTENCE_END: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?…;:])\s+")
_CLAUSE_END: Final[re.Pattern[str]] = re.compile(r"(?<=[,])\s+")

CLONE_LATENT_CACHE_SIZE: Final[int] = 8
"""Voice-cloning samples whose conditioning latents a voice keeps.

A chat clones from the same sample every reply; computing its latents costs
a pass over the clip, so the last few are kept, keyed by the clip's hash.
"""


def _require_tts() -> Any:
    """Import Coqui ``TTS``, keeping the reason the import failed.

    Returns:
        Any: The ``TTS.api.TTS`` class.

    Raises:
        ImportError: When Coqui TTS cannot be imported. The original
            message is quoted, because it is the one that names the fix.

    ``except ImportError`` catches far more than a missing extra: a missing
    torchaudio, a missing torchcodec and an incompatible transformers all
    arrive here carrying the sentence that says what to install. Replacing
    it with "install the extra" answered every one of them with the one
    instruction that cannot help — the extra is already installed. That cost
    a consumer a diagnosis, so the original message is quoted instead.
    """
    try:
        from TTS.api import TTS
    except ImportError as exc:
        raise ImportError(
            f"Text-to-speech could not import Coqui TTS: {exc}. "
            "The [genai-tts-coqui] extra installs coqui-tts together with "
            "torch, torchaudio, torchcodec and six; if any of those is "
            "missing or mismatched in this environment, reinstall the extra: "
            "pip install 'tempest-fastapi-sdk[genai-tts-coqui]'",
        ) from exc
    return TTS


class TextToSpeech:
    """A lazily-loaded Coqui TTS voice.

    Example:

        >>> tts = TextToSpeech("tts_models/multilingual/multi-dataset/xtts_v2")
        >>> wav = await tts.synthesize("Olá, mundo.", language="pt")
        >>> Path("hello.wav").write_bytes(wav)

    Attributes:
        model_name (str): The Coqui model id.
        device (str): Resolved device (``cuda`` / ``cpu``).

    On a server, set ``COQUI_TOS_AGREED=1`` before the first synthesis. The
    default model (XTTS v2) is licence-gated, and read in coqui-tts 0.27.5,
    ``ModelManager.tos_agreed`` accepts only a ``tos_agreed.txt`` beside the
    weights or that variable set to the **string** ``"1"``; otherwise
    ``ask_tos`` calls :func:`input`. Synthesis runs in
    ``asyncio.to_thread``, where there is no tty to answer it, so a fresh
    install has nothing to type into. ``COQUI_TOS_AGREED=true`` does not
    count — the comparison is against ``"1"``.

    ``dtype="float16"`` halves the XTTS autoregressive transformer — 1.45 GB
    of its 1.78 GB of weights — and keeps everything else in float32: the
    conditioning encoder, the perceiver and the HiFi-GAN decoder. Measured on
    an RTX 16 GB (coqui-tts 0.28, transformers 5.22): weights 1784 → 1034
    MiB, synthesis peak 1991 → 1234 MiB, same latency, and the same
    word-error rate on 12 pt-BR sentences with and without cloning (0.073
    against 0.103 for float32, every miss an XTTS habit both shared, such as
    reading the final period aloud). Halving the whole model, or wrapping it
    in ``torch.autocast``, fails: the conditioning path casts to float32 on
    its own, and autocast trips a device-side assert in the GPT. Models
    other than XTTS keep float32 whatever ``dtype`` says.

    With XTTS, :meth:`synthesize` and :meth:`synthesize_stream` share one
    path: the text is split by :func:`split_for_xtts`, each part loses its
    final period (``drop_final_period``) and is generated with the same
    ``sampling``. Coqui's ``tts_to_file`` used to split by sentence itself,
    ending every one with the period XTTS reads aloud as "ponto" (7 times
    in 9 three-paragraph renders, against none once the period went).
    """

    def __init__(
        self,
        model_name: str = "tts_models/multilingual/multi-dataset/xtts_v2",
        *,
        device: str = "auto",
        max_concurrent: int = 2,
        idle_unload_seconds: float | None = None,
        dtype: TTSDtype = "auto",
        sampling: XTTSSampling | None = None,
        drop_final_period: bool = True,
        pause_ms: int | None = None,
    ) -> None:
        """Configure the voice (does not load weights yet).

        Args:
            model_name (str): Coqui TTS model id.
            device (str): ``"auto"`` / ``"cuda"`` / ``"cpu"``.
            max_concurrent (int): Max simultaneous syntheses.
            idle_unload_seconds (float | None): When set,
                :meth:`unload_if_idle` frees the voice after this many idle
                seconds.
            dtype (TTSDtype): ``"auto"`` and ``"float32"`` keep the weights
                as Coqui loads them; ``"float16"`` halves the XTTS
                transformer (about 750 MiB less VRAM, see the class notes).
                CUDA only.
            sampling (XTTSSampling | None): GPT sampling settings for XTTS
                (temperature, ``top_p``, ``top_k``, penalties, speed); the
                fields left ``None`` keep Coqui's defaults. Ignored by
                other models.
            drop_final_period (bool): Remove the final period of each XTTS
                part before generating it (see :func:`drop_final_period`).
            pause_ms (int | None): Silence between the parts a long XTTS
                text is split into. ``None`` keeps each path's behaviour:
                :data:`XTTS_WHOLE_PAUSE_MS` in :meth:`synthesize`, none in
                :meth:`synthesize_stream`.

        Raises:
            ValueError: When ``max_concurrent`` is not positive, ``dtype`` is
                unknown, or ``dtype="float16"`` resolves to a CPU — PyTorch's
                CPU kernels mix badly with half precision and save nothing
                worth the risk there.
        """
        if max_concurrent <= 0:
            raise ValueError("max_concurrent must be positive")
        if pause_ms is not None and pause_ms < 0:
            raise ValueError("pause_ms must not be negative")
        if dtype not in TTS_DTYPES:
            raise ValueError(f"dtype must be one of {', '.join(TTS_DTYPES)}")
        self.model_name = model_name
        self.device = resolve_audio_device(device)
        if dtype == "float16" and self.device != "cuda":
            raise ValueError(
                "dtype='float16' needs a CUDA device; this voice resolved to "
                f"{self.device!r}. Use dtype='auto' on a CPU."
            )
        self.dtype: TTSDtype = dtype
        self.sampling: XTTSSampling = sampling or XTTSSampling()
        self.drop_final_period: bool = drop_final_period
        self.pause_ms: int | None = pause_ms
        self.idle_unload_seconds = idle_unload_seconds
        self._tts: Any = None
        self._clone_latents: OrderedDict[str, tuple[Any, Any]] = OrderedDict()
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._lifecycle = ModelLifecycle(
            build=self._build,
            release=self._release,
            is_loaded=lambda: self._tts is not None,
        )

    @classmethod
    def for_language(
        cls,
        language: LanguageEnum,
        *,
        device: str = "auto",
        max_concurrent: int = 2,
    ) -> TextToSpeech:
        """Build a voice with the default TTS model for ``language``.

        Picks a good Coqui model per language (see
        :func:`~tempest_fastapi_sdk.genai.audio.preset_for`) so you don't
        hand-pick a model id.

        Args:
            language (LanguageEnum): ``LanguageEnum.PT_BR`` or ``LanguageEnum.EN_US``.
            device (str): ``"auto"`` / ``"cuda"`` / ``"cpu"``.
            max_concurrent (int): Max simultaneous syntheses.

        Returns:
            TextToSpeech: A voice configured for the language.
        """
        return cls(
            preset_for(language).tts_model,
            device=device,
            max_concurrent=max_concurrent,
        )

    @property
    def is_loaded(self) -> bool:
        """Return ``True`` once the model is in memory."""
        return self._tts is not None

    @property
    def seconds_idle(self) -> float:
        """Return seconds since the voice was last in use.

        Reads ``0.0`` while a synthesis is in flight.

        Returns:
            float: Idle time in seconds.
        """
        return self._lifecycle.seconds_idle()

    def load(self) -> None:
        """Download (if needed) and load the TTS model. Idempotent.

        Safe to call from several threads at once: concurrent callers on a
        cold instance wait for one build instead of each constructing a
        voice.

        Raises:
            ImportError: When the ``[genai-tts-coqui]`` extra is missing.
        """
        self._lifecycle.load()

    def _build(self) -> None:
        """Construct the voice; called once, under the load lock.

        Raises:
            ImportError: When the ``[genai-tts-coqui]`` extra is missing.
        """
        tts_cls = _require_tts()
        self._tts = tts_cls(model_name=self.model_name).to(self.device)
        if self.dtype == "float16":
            half_xtts_transformer(self._tts)

    def unload(self) -> None:
        """Free the model. Safe when not loaded.

        While a synthesis is in flight the release waits for it: the last
        call to finish drops the voice.
        """
        self._lifecycle.unload()

    def _release(self) -> None:
        """Drop the voice and the cloning latents computed with it."""
        self._tts = None
        self._clone_latents.clear()

    def unload_if_idle(self) -> bool:
        """Free the voice when it has been idle past the threshold.

        Returns:
            bool: ``True`` when this call unloaded the voice, ``False``
            when it was already free, still in use, or no
            ``idle_unload_seconds`` was configured.
        """
        return self._lifecycle.unload_if_idle(self.idle_unload_seconds)

    async def synthesize(
        self,
        text: str,
        *,
        out_path: str | Path | None = None,
        speaker: str | None = None,
        language: LanguageEnum | str | None = None,
        speaker_wav: str | Path | None = None,
    ) -> bytes:
        """Generate speech audio (WAV) from ``text``.

        Runs the blocking model in a worker thread, capped by the
        concurrency semaphore.

        Args:
            text (str): The text to speak.
            out_path (str | Path | None): When given, also write the WAV
                there; the bytes are returned either way.
            speaker (str | None): Speaker name for multi-speaker models.
            language (LanguageEnum | str | None): LanguageEnum for multilingual
                models — a :class:`~tempest_fastapi_sdk.genai.audio.LanguageEnum`
                member, a raw code (``"pt"``), or ``None``.
            speaker_wav (str | Path | None): Reference clip for voice
                cloning (XTTS-style models).

        Returns:
            bytes: The synthesized WAV audio.
        """
        async with self._semaphore:
            return await asyncio.to_thread(
                self._synthesize_sync,
                text,
                out_path,
                speaker,
                tts_language(language),
                speaker_wav,
            )

    def _synthesize_sync(
        self,
        text: str,
        out_path: str | Path | None,
        speaker: str | None,
        language: str | None,
        speaker_wav: str | Path | None,
    ) -> bytes:
        """Blocking synthesis; returns the WAV bytes (writing them once).

        Without ``out_path`` the audio goes through a temporary file, which
        is removed in a ``finally`` — a synthesis that raises (bad speaker,
        unsupported language, out of memory) used to leave its ``.wav``
        behind in the temp directory, one per failed request.
        """
        import os
        import tempfile
        from pathlib import Path as _Path

        with self._lifecycle.use():
            model: Any = self._xtts_model()
            if model is not None:
                pause: int = (
                    XTTS_WHOLE_PAUSE_MS if self.pause_ms is None else self.pause_ms
                )
                pcm: bytes = b"".join(
                    self._xtts_pcm(
                        model,
                        text,
                        language,
                        speaker,
                        speaker_wav,
                        streaming=False,
                        pause_ms=pause,
                    )
                )
                wav: bytes = pcm_to_wav(pcm)
                if out_path is not None:
                    _Path(out_path).write_bytes(wav)
                return wav
            if out_path is not None:
                return self._render_to(
                    _Path(out_path),
                    text,
                    speaker,
                    language,
                    speaker_wav,
                )
            handle, name = tempfile.mkstemp(suffix=".wav")
            os.close(handle)
            target = _Path(name)
            try:
                return self._render_to(target, text, speaker, language, speaker_wav)
            finally:
                target.unlink(missing_ok=True)

    def _render_to(
        self,
        target: Path,
        text: str,
        speaker: str | None,
        language: str | None,
        speaker_wav: str | Path | None,
    ) -> bytes:
        """Synthesize into ``target`` and read the bytes back.

        Args:
            target (Path): Where Coqui writes the WAV.
            text (str): The text to speak.
            speaker (str | None): Speaker name for multi-speaker models.
            language (str | None): Language code for multilingual models.
            speaker_wav (str | Path | None): Reference clip for cloning.

        Returns:
            bytes: The WAV audio.
        """
        self._tts.tts_to_file(
            text=text,
            file_path=str(target),
            speaker=speaker,
            language=language,
            speaker_wav=str(speaker_wav) if speaker_wav is not None else None,
        )
        return target.read_bytes()

    async def synthesize_stream(
        self,
        text: str,
        /,
        *,
        language: LanguageEnum | str | None = None,
        speaker: str | None = None,
        speaker_wav: str | Path | bytes | None = None,
    ) -> AsyncIterator[bytes]:
        """Stream ``text`` as 24 kHz 16-bit mono PCM while it is synthesized.

        With XTTS v2 the pieces come from Coqui's ``inference_stream``: the
        first one is ready after about :data:`XTTS_STREAM_CHUNK_TOKENS` GPT
        tokens instead of after the whole sentence. Text longer than the
        model's per-language limit is split here, by :func:`split_for_xtts`,
        and each part streamed in turn: Coqui's own splitting
        (``enable_text_splitting``) needs spaCy and raises without it.
        Any other model is synthesized whole and its PCM handed out in
        quarter-second pieces, so the call works with every voice. The
        generation runs in a worker thread under the same concurrency
        semaphore as :meth:`synthesize`; closing the iterator early stops it
        at the next piece.

        Args:
            text (str): The text to speak.
            language (LanguageEnum | str | None): As in :meth:`synthesize`.
            speaker (str | None): A built-in speaker name, or ``None``.
            speaker_wav (str | Path | bytes | None): A clip to clone the voice
                from — bytes or a local path. Its conditioning latents are
                kept for the last :data:`CLONE_LATENT_CACHE_SIZE` clips.

        Yields:
            bytes: PCM pieces, in order, each holding whole samples.
        """
        language_code = tts_language(language)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()
        stop = threading.Event()

        def produce() -> None:
            """Run the generation, handing each piece to the event loop."""
            try:
                for piece in self._stream_sync(
                    text, language_code, speaker, speaker_wav, stop
                ):
                    if stop.is_set():
                        break
                    loop.call_soon_threadsafe(queue.put_nowait, piece)
            except BaseException as exc:
                loop.call_soon_threadsafe(queue.put_nowait, exc)
                return
            loop.call_soon_threadsafe(queue.put_nowait, None)

        async with self._semaphore:
            worker = asyncio.ensure_future(asyncio.to_thread(produce))
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    if isinstance(item, BaseException):
                        raise item
                    if item:
                        yield item
            finally:
                stop.set()
                await asyncio.shield(worker)

    def _stream_sync(
        self,
        text: str,
        language: str | None,
        speaker: str | None,
        speaker_wav: str | Path | bytes | None,
        stop: threading.Event,
    ) -> Iterator[bytes]:
        """Blocking generator of PCM pieces; runs in the worker thread.

        Args:
            text (str): The text to speak.
            language (str | None): Language code for multilingual models.
            speaker (str | None): Built-in speaker name.
            speaker_wav (str | Path | bytes | None): Clip to clone from.
            stop (threading.Event): Set when the consumer went away.

        Yields:
            bytes: PCM pieces at :data:`PCM_SAMPLE_RATE`.
        """
        with self._lifecycle.use():
            model: Any = self._xtts_model()
            if model is None:
                yield from self._whole_as_pcm(text, language, speaker, speaker_wav)
                return
            yield from self._xtts_pcm(
                model,
                text,
                language,
                speaker,
                speaker_wav,
                streaming=True,
                pause_ms=self.pause_ms or 0,
                stop=stop,
            )

    def _xtts_model(self) -> Any:
        """Return the loaded XTTS model, or ``None`` for any other voice.

        Returns:
            Any: Coqui's XTTS model when the voice streams, else ``None``.
        """
        model: Any = getattr(getattr(self._tts, "synthesizer", None), "tts_model", None)
        if model is None or not hasattr(model, "inference_stream"):
            return None
        return model

    def _xtts_pcm(
        self,
        model: Any,
        text: str,
        language: str | None,
        speaker: str | None,
        speaker_wav: str | Path | bytes | None,
        *,
        streaming: bool,
        pause_ms: int,
        stop: threading.Event | None = None,
    ) -> Iterator[bytes]:
        """Generate XTTS PCM part by part, for both synthesis paths.

        Args:
            model (Any): The loaded XTTS model.
            text (str): The text to speak.
            language (str | None): Language code; ``en`` when ``None``.
            speaker (str | None): Built-in speaker name.
            speaker_wav (str | Path | bytes | None): Clip to clone from.
            streaming (bool): Use ``inference_stream`` (pieces as the GPT
                produces them) instead of ``inference`` (one per part).
            pause_ms (int): Silence yielded between parts.
            stop (threading.Event | None): Set when the consumer went away.

        Yields:
            bytes: PCM at :data:`PCM_SAMPLE_RATE`.
        """
        gpt_latent, embedding = self._xtts_latents(model, speaker, speaker_wav)
        rate: int = int(
            getattr(getattr(model, "args", None), "output_sample_rate", 0)
            or PCM_SAMPLE_RATE
        )
        code: str = (language or "en").split("-")[0]
        limits: Any = getattr(getattr(model, "tokenizer", None), "char_limits", None)
        limit: int = (
            int(limits.get(code, XTTS_DEFAULT_CHAR_LIMIT))
            if isinstance(limits, dict)
            else XTTS_DEFAULT_CHAR_LIMIT
        )
        options: dict[str, float | int] = self.sampling.as_kwargs()
        parts: list[str] = split_for_xtts(text, limit)
        if self.drop_final_period:
            parts = [kept for kept in map(drop_final_period, parts) if kept]
        for index, part in enumerate(parts):
            if index and pause_ms:
                yield silence_pcm(pause_ms)
            if not streaming:
                output: Any = model.inference(
                    part,
                    language or "en",
                    gpt_latent,
                    embedding,
                    enable_text_splitting=False,
                    **options,
                )
                yield float_to_pcm16(output["wav"], rate)
                continue
            for wav in model.inference_stream(
                part,
                language or "en",
                gpt_latent,
                embedding,
                stream_chunk_size=XTTS_STREAM_CHUNK_TOKENS,
                enable_text_splitting=False,
                **options,
            ):
                if stop is not None and stop.is_set():
                    return
                yield float_to_pcm16(wav, rate)

    def _xtts_latents(
        self,
        model: Any,
        speaker: str | None,
        speaker_wav: str | Path | bytes | None,
    ) -> tuple[Any, Any]:
        """Return the XTTS conditioning for a built-in speaker or a clip.

        A cloning clip wins over ``speaker``, as in :meth:`synthesize`. In
        float16 the GPT latent is cast to half, the dtype the transformer
        reads; the speaker embedding stays float32 for HiFi-GAN.

        Args:
            model (Any): The loaded XTTS model.
            speaker (str | None): Built-in speaker name.
            speaker_wav (str | Path | bytes | None): Clip to clone from.

        Returns:
            tuple[Any, Any]: ``(gpt_cond_latent, speaker_embedding)``.

        Raises:
            ValueError: When neither a known speaker nor a clip is given.
        """
        if speaker_wav is not None:
            latents = self._clone_latents_for(model, speaker_wav)
        else:
            speakers: Any = getattr(
                getattr(model, "speaker_manager", None), "speakers", None
            )
            if not speakers or speaker not in speakers:
                raise ValueError(
                    "XTTS streaming needs a built-in speaker name or a "
                    "speaker_wav clip to clone from"
                )
            entry: dict[str, Any] = speakers[speaker]
            latents = (entry["gpt_cond_latent"], entry["speaker_embedding"])
        gpt_latent, embedding = latents
        if self.dtype == "float16":
            gpt_latent = gpt_latent.half()
        return gpt_latent, embedding

    def _clone_latents_for(
        self, model: Any, speaker_wav: str | Path | bytes
    ) -> tuple[Any, Any]:
        """Compute (or reuse) the conditioning latents of a cloning clip.

        Args:
            model (Any): The loaded XTTS model.
            speaker_wav (str | Path | bytes): The clip, bytes or a path.

        Returns:
            tuple[Any, Any]: ``(gpt_cond_latent, speaker_embedding)``.
        """
        import os
        import tempfile
        from pathlib import Path as _Path

        data: bytes = (
            speaker_wav
            if isinstance(speaker_wav, bytes)
            else _Path(speaker_wav).read_bytes()
        )
        key: str = hashlib.sha256(data).hexdigest()
        cached = self._clone_latents.get(key)
        if cached is not None:
            self._clone_latents.move_to_end(key)
            return cached
        if isinstance(speaker_wav, bytes):
            handle, name = tempfile.mkstemp(suffix=".wav")
            os.close(handle)
            clip = _Path(name)
            try:
                clip.write_bytes(data)
                latents = model.get_conditioning_latents(audio_path=[str(clip)])
            finally:
                clip.unlink(missing_ok=True)
        else:
            latents = model.get_conditioning_latents(audio_path=[str(speaker_wav)])
        result: tuple[Any, Any] = (latents[0], latents[1])
        self._clone_latents[key] = result
        while len(self._clone_latents) > CLONE_LATENT_CACHE_SIZE:
            self._clone_latents.popitem(last=False)
        return result

    def _whole_as_pcm(
        self,
        text: str,
        language: str | None,
        speaker: str | None,
        speaker_wav: str | Path | bytes | None,
    ) -> Iterator[bytes]:
        """Synthesize a non-streaming model whole and cut its PCM.

        Args:
            text (str): The text to speak.
            language (str | None): Language code for multilingual models.
            speaker (str | None): Speaker name.
            speaker_wav (str | Path | bytes | None): Clip to clone from.

        Yields:
            bytes: Quarter-second PCM pieces at :data:`PCM_SAMPLE_RATE`.
        """
        import os
        import tempfile
        from pathlib import Path as _Path

        clip: _Path | None = None
        reference: str | Path | None
        if isinstance(speaker_wav, bytes):
            handle, name = tempfile.mkstemp(suffix=".wav")
            os.close(handle)
            clip = _Path(name)
            clip.write_bytes(speaker_wav)
            reference = clip
        else:
            reference = speaker_wav
        handle, name = tempfile.mkstemp(suffix=".wav")
        os.close(handle)
        target = _Path(name)
        try:
            wav = self._render_to(target, text, speaker, language, reference)
        finally:
            target.unlink(missing_ok=True)
            if clip is not None:
                clip.unlink(missing_ok=True)
        pcm, rate = wav_to_pcm(wav)
        if rate != PCM_SAMPLE_RATE:
            import numpy as np

            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
            pcm = float_to_pcm16(samples, rate)
        yield from split_pcm(pcm)


def split_for_xtts(text: str, limit: int = XTTS_DEFAULT_CHAR_LIMIT) -> list[str]:
    """Split ``text`` into parts XTTS can speak without truncating.

    Sentences are kept whole when they fit, packed together up to ``limit``
    characters; a longer sentence is cut at commas, and a clause still too
    long at word boundaries. No part is empty, and only a single word longer
    than ``limit`` can exceed it. Coqui's own splitter does the same with
    spaCy, which is not a dependency.

    Args:
        text (str): The text to speak.
        limit (int): Maximum characters per part.

    Returns:
        list[str]: The parts, in order.
    """
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(text.strip()):
        if len(sentence) <= limit:
            pieces.append(sentence)
            continue
        for clause in _CLAUSE_END.split(sentence):
            if len(clause) <= limit:
                pieces.append(clause)
                continue
            words: list[str] = []
            for word in clause.split():
                if words and len(" ".join([*words, word])) > limit:
                    pieces.append(" ".join(words))
                    words = []
                words.append(word)
            if words:
                pieces.append(" ".join(words))
    parts: list[str] = []
    for piece in (p.strip() for p in pieces if p.strip()):
        if parts and len(parts[-1]) + 1 + len(piece) <= limit:
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return parts


def half_xtts_transformer(voice: object) -> bool:
    """Run an XTTS voice's autoregressive transformer in float16.

    Halves the GPT (and its embeddings and heads), then puts the
    conditioning encoder and perceiver back in float32: their
    ``GroupNorm32`` casts its input to float32 itself, so they cannot run in
    half. Two seams keep the dtypes apart:

    * Coqui replaces GPT-2's position embedding with a function returning
      float32 zeros, which would promote every hidden state back to float32
      (``expected scalar type Float but found Half`` in the first
      ``LayerNorm``); it is replaced by zeros in the transformer's dtype.
    * The float32 conditioning latents are cast to float16 on the way into
      the GPT (forward and ``generate``) and its float16 output back to
      float32 on the way out, so the HiFi-GAN decoder keeps float32.

    Args:
        voice (object): A loaded ``TTS.api.TTS`` instance.

    Returns:
        bool: ``True`` when the voice is XTTS and was converted, ``False``
        when it is another model, left as loaded.
    """
    import torch as _torch

    model: Any = getattr(getattr(voice, "synthesizer", None), "tts_model", None)
    gpt: Any = getattr(model, "gpt", None)
    if gpt is None or not hasattr(gpt, "conditioning_encoder"):
        return False
    gpt.half()
    gpt.conditioning_encoder.float()
    if getattr(gpt, "conditioning_perceiver", None) is not None:
        gpt.conditioning_perceiver.float()
    width: int = gpt.gpt.embed_dim

    def zero_positions(ids: torch.Tensor) -> torch.Tensor:
        """Return GPT-2's null position embedding in float16.

        Args:
            ids (torch.Tensor): The position ids.

        Returns:
            torch.Tensor: Zeros shaped ``(batch, length, width)``.
        """
        return _torch.zeros(
            (ids.shape[0], ids.shape[1], width),
            device=ids.device,
            dtype=_torch.float16,
        )

    def to_half(value: object) -> object:
        """Cast a float32 tensor to float16, leaving anything else alone.

        Args:
            value (object): A forward argument.

        Returns:
            object: The value, in float16 when it was a float32 tensor.
        """
        if isinstance(value, _torch.Tensor) and value.dtype == _torch.float32:
            return value.half()
        return value

    def cast_inputs(
        module: object, args: tuple[object, ...], kwargs: dict[str, object]
    ) -> tuple[tuple[object, ...], dict[str, object]]:
        """Cast the GPT's float32 inputs to float16 (forward pre-hook).

        Args:
            module (object): The GPT.
            args (tuple[object, ...]): Positional arguments.
            kwargs (dict[str, object]): Keyword arguments.

        Returns:
            tuple[tuple[object, ...], dict[str, object]]: The cast arguments.
        """
        return (
            tuple(to_half(arg) for arg in args),
            {key: to_half(value) for key, value in kwargs.items()},
        )

    def cast_output(
        module: object,
        args: tuple[object, ...],
        kwargs: dict[str, object],
        output: object,
    ) -> object:
        """Hand the GPT's float16 latents back as float32 (forward hook).

        Args:
            module (object): The GPT.
            args (tuple[object, ...]): Positional arguments.
            kwargs (dict[str, object]): Keyword arguments.
            output (object): The GPT's output.

        Returns:
            object: The output, in float32 when it was a float16 tensor.
        """
        if isinstance(output, _torch.Tensor) and output.dtype == _torch.float16:
            return output.float()
        return output

    generate: Any = gpt.generate

    def generate_half(*args: object, **kwargs: object) -> object:
        """Call the GPT's ``generate`` with float16 conditioning.

        Args:
            *args (object): Passed through.
            **kwargs (object): Passed through, float32 tensors cast to float16.

        Returns:
            object: The generated codes.
        """
        result: object = generate(
            *args, **{key: to_half(v) for key, v in kwargs.items()}
        )
        return result

    def to_float(value: object) -> object:
        """Cast a float16 tensor to float32, leaving anything else alone.

        Args:
            value (object): A decoder argument.

        Returns:
            object: The value, in float32 when it was a float16 tensor.
        """
        if isinstance(value, _torch.Tensor) and value.dtype == _torch.float16:
            return value.float()
        return value

    def decode_float(
        module: object, args: tuple[object, ...], kwargs: dict[str, object]
    ) -> tuple[tuple[object, ...], dict[str, object]]:
        """Hand HiFi-GAN float32 latents (forward pre-hook).

        ``inference_stream`` feeds the decoder the GPT's hidden states
        directly, without the GPT's forward, so the float16 latents would
        reach a float32 decoder.

        Args:
            module (object): The HiFi-GAN decoder.
            args (tuple[object, ...]): Positional arguments.
            kwargs (dict[str, object]): Keyword arguments.

        Returns:
            tuple[tuple[object, ...], dict[str, object]]: The cast arguments.
        """
        return (
            tuple(to_float(arg) for arg in args),
            {key: to_float(value) for key, value in kwargs.items()},
        )

    gpt.gpt.wpe = zero_positions
    gpt.register_forward_pre_hook(cast_inputs, with_kwargs=True)
    gpt.register_forward_hook(cast_output, with_kwargs=True)
    gpt.generate = generate_half
    decoder: Any = getattr(model, "hifigan_decoder", None)
    if decoder is not None and hasattr(decoder, "register_forward_pre_hook"):
        decoder.register_forward_pre_hook(decode_float, with_kwargs=True)
    return True


__all__: list[str] = [
    "CLONE_LATENT_CACHE_SIZE",
    "TTS_DTYPES",
    "XTTS_DEFAULT_CHAR_LIMIT",
    "XTTS_STREAM_CHUNK_TOKENS",
    "TTSDtype",
    "TextToSpeech",
    "half_xtts_transformer",
    "split_for_xtts",
]
