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
from typing import TYPE_CHECKING, Any, Final, Literal, get_args

from tempest_fastapi_sdk.genai.audio.language import (
    LanguageEnum,
    preset_for,
    tts_language,
)
from tempest_fastapi_sdk.genai.audio.stt import resolve_audio_device
from tempest_fastapi_sdk.utils._lifecycle import ModelLifecycle

if TYPE_CHECKING:
    from pathlib import Path

    import torch

TTSDtype = Literal["auto", "float32", "float16"]
"""Precision of a Coqui voice's weights; see :class:`TextToSpeech`."""

TTS_DTYPES: Final[tuple[str, ...]] = get_args(TTSDtype)
"""Every accepted ``dtype`` value."""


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
    """

    def __init__(
        self,
        model_name: str = "tts_models/multilingual/multi-dataset/xtts_v2",
        *,
        device: str = "auto",
        max_concurrent: int = 2,
        idle_unload_seconds: float | None = None,
        dtype: TTSDtype = "auto",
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

        Raises:
            ValueError: When ``max_concurrent`` is not positive, ``dtype`` is
                unknown, or ``dtype="float16"`` resolves to a CPU — PyTorch's
                CPU kernels mix badly with half precision and save nothing
                worth the risk there.
        """
        if max_concurrent <= 0:
            raise ValueError("max_concurrent must be positive")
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
        self.idle_unload_seconds = idle_unload_seconds
        self._tts: Any = None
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
        """Drop the voice."""
        self._tts = None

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

    gpt.gpt.wpe = zero_positions
    gpt.register_forward_pre_hook(cast_inputs, with_kwargs=True)
    gpt.register_forward_hook(cast_output, with_kwargs=True)
    gpt.generate = generate_half
    return True


__all__: list[str] = [
    "TTS_DTYPES",
    "TTSDtype",
    "TextToSpeech",
    "half_xtts_transformer",
]
