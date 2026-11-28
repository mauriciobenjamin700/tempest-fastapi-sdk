"""``TextToSpeech(dtype="float16")`` halves only XTTS's transformer.

The conversion is measured against real XTTS weights in the docs; these
tests pin its contract without them, on a small stand-in with XTTS's
layout: which parts end up in float16, which stay in float32, that the
GPT-2 null position embedding follows the transformer's dtype, that the
float32 conditioning crosses into the GPT as float16 and comes out as
float32, and that the option is refused where it cannot help.
"""

from __future__ import annotations

from typing import Any

import pytest

torch = pytest.importorskip("torch")

from tempest_fastapi_sdk.genai.audio import (  # noqa: E402
    TTS_DTYPES,
    TextToSpeech,
    half_xtts_transformer,
)
from tempest_fastapi_sdk.genai.audio import tts as tts_module  # noqa: E402

WIDTH: int = 8


class FakeTransformer(torch.nn.Module):
    """GPT-2 body stand-in: a ``LayerNorm`` and a float32 ``wpe``."""

    def __init__(self) -> None:
        """Build the norm and the float32 null position embedding."""
        super().__init__()
        self.embed_dim: int = WIDTH
        self.ln = torch.nn.LayerNorm(WIDTH)
        self.wpe: Any = lambda ids: torch.zeros(
            (ids.shape[0], ids.shape[1], WIDTH), device=ids.device
        )

    def forward(self, embeds: Any) -> Any:
        """Add the position embedding and normalize.

        Args:
            embeds (Any): ``(batch, length, width)`` embeddings.

        Returns:
            Any: The normalized hidden states.
        """
        ids = torch.zeros(embeds.shape[:2], dtype=torch.long)
        return self.ln(embeds + self.wpe(ids))


class FakeGPT(torch.nn.Module):
    """XTTS ``gpt`` stand-in: conditioning parts, transformer, ``generate``."""

    def __init__(self) -> None:
        """Build the conditioning encoder, perceiver and transformer."""
        super().__init__()
        self.conditioning_encoder = torch.nn.Linear(WIDTH, WIDTH)
        self.conditioning_perceiver = torch.nn.Linear(WIDTH, WIDTH)
        self.gpt = FakeTransformer()
        self.seen: list[Any] = []

    def forward(self, cond_latents: Any) -> Any:
        """Run the transformer over the conditioning latents.

        Args:
            cond_latents (Any): Float32 conditioning, as XTTS passes it.

        Returns:
            Any: The latents the decoder consumes.
        """
        return self.gpt(cond_latents)

    def generate(self, cond_latents: Any = None, **kwargs: Any) -> Any:
        """Record the dtype ``generate`` received and run the transformer.

        Args:
            cond_latents (Any): The conditioning.
            **kwargs (Any): Ignored.

        Returns:
            Any: The transformer output.
        """
        self.seen.append(cond_latents.dtype)
        return self.gpt(cond_latents)


class FakeVoice:
    """``TTS.api.TTS`` stand-in exposing ``synthesizer.tts_model.gpt``."""

    def __init__(self, gpt: Any) -> None:
        """Nest ``gpt`` where Coqui keeps it.

        Args:
            gpt (Any): The model's GPT, or ``None`` for a non-XTTS model.
        """
        model = type("Model", (), {"gpt": gpt})()
        self.synthesizer = type("Synth", (), {"tts_model": model})()

    def to(self, device: str) -> FakeVoice:
        """Return itself.

        Args:
            device (str): Ignored.

        Returns:
            FakeVoice: This voice.
        """
        return self


def test_only_the_transformer_is_halved() -> None:
    """
    Cenário: an XTTS-shaped voice is converted.
    Esperado: the transformer is float16; the conditioning encoder and
    perceiver stay float32.
    """
    gpt = FakeGPT()

    assert half_xtts_transformer(FakeVoice(gpt)) is True

    assert gpt.gpt.ln.weight.dtype == torch.float16
    assert gpt.conditioning_encoder.weight.dtype == torch.float32
    assert gpt.conditioning_perceiver.weight.dtype == torch.float32


def test_float32_conditioning_crosses_as_half_and_returns_float32() -> None:
    """
    Cenário: float32 conditioning goes through the converted GPT, by forward
    and by ``generate``.
    Esperado: the transformer runs in float16 (the null position embedding
    no longer promotes it), ``generate`` receives float16, and the forward
    output reaches the decoder as float32.
    """
    gpt = FakeGPT()
    half_xtts_transformer(FakeVoice(gpt))
    cond = torch.randn(1, 3, WIDTH)

    out = gpt(cond)
    gpt.generate(cond_latents=cond)

    assert out.dtype == torch.float32
    assert gpt.seen == [torch.float16]
    assert gpt.gpt.wpe(torch.zeros(1, 2, dtype=torch.long)).dtype == torch.float16


def test_unconverted_gpt_reproduces_the_failure() -> None:
    """
    Cenário: the transformer halved by hand, without the conversion.
    Esperado: the float32 null position embedding promotes the hidden state
    and the norm refuses it — the error the conversion exists to avoid.
    """
    gpt = FakeGPT()
    gpt.gpt.half()

    with pytest.raises(RuntimeError):
        gpt.gpt(torch.randn(1, 3, WIDTH, dtype=torch.float16))


def test_a_non_xtts_voice_is_left_alone() -> None:
    """
    Cenário: a Coqui model without XTTS's GPT.
    Esperado: nothing is converted and the call says so.
    """
    assert half_xtts_transformer(FakeVoice(None)) is False


def test_float16_is_refused_on_cpu() -> None:
    """
    Cenário: ``dtype="float16"`` on a CPU voice.
    Esperado: ``ValueError`` naming the fix, before anything loads.
    """
    with pytest.raises(ValueError, match="CUDA"):
        TextToSpeech(device="cpu", dtype="float16")


def test_unknown_dtype_is_refused() -> None:
    """
    Cenário: a ``dtype`` outside the accepted values.
    Esperado: ``ValueError`` listing them.
    """
    with pytest.raises(ValueError, match="float16"):
        TextToSpeech(device="cpu", dtype="bfloat16")  # type: ignore[arg-type]

    assert TTS_DTYPES == ("auto", "float32", "float16")


def test_build_converts_only_with_float16(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Cenário: the voice is built with the default dtype and with float16.
    Esperado: the default leaves the weights as loaded; float16 converts.
    """
    calls: list[Any] = []
    monkeypatch.setattr(
        tts_module, "_require_tts", lambda: lambda model_name: FakeVoice(FakeGPT())
    )
    monkeypatch.setattr(tts_module, "half_xtts_transformer", calls.append)
    monkeypatch.setattr(tts_module, "resolve_audio_device", lambda device: "cuda")

    TextToSpeech(device="cuda").load()
    assert calls == []

    TextToSpeech(device="cuda", dtype="float16").load()
    assert len(calls) == 1
