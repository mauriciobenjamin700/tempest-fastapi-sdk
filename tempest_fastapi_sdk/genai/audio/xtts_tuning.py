"""How an XTTS v2 voice samples and how its parts are joined.

XTTS reads a sentence's final period aloud — "ponto" in Portuguese — in
about one sentence in five, and Coqui's whole-text synthesis ends every
sentence it splits with one. :func:`drop_final_period` removes it before the
model sees the text; :class:`XTTSSampling` carries the GPT's sampling
settings, which ``inference_stream`` and the whole-text path used to take
from two different places (``repetition_penalty`` 10.0 when streaming, the
model config's 5.0 otherwise).

Nothing here imports ``numpy`` or Coqui, so the module loads without an
audio extra.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Final

from tempest_fastapi_sdk.genai.audio.pcm import PCM_SAMPLE_RATE, PCM_SAMPLE_WIDTH

XTTS_WHOLE_PAUSE_MS: Final[int] = 400
"""Silence between the parts of a whole-text XTTS synthesis, in ms.

Coqui's ``tts_to_file`` appended 10 000 zero samples (417 ms at 24 kHz)
after every sentence; the whole-text path keeps about that gap between
parts. Streaming adds none by default, so the first sentence is not delayed.
"""


@dataclass(frozen=True, slots=True)
class XTTSSampling:
    """Sampling settings for the XTTS GPT; ``None`` keeps the model's own.

    Example:

        >>> XTTSSampling(temperature=0.7, top_p=0.9).as_kwargs()
        {'temperature': 0.7, 'top_p': 0.9}

    Attributes:
        temperature (float | None): Softmax temperature; lower is steadier
            and flatter, higher more varied. Coqui's default is 0.75.
        top_p (float | None): Nucleus sampling mass, in ``(0, 1]``
            (default 0.85).
        top_k (int | None): Candidates kept per step (default 50).
        repetition_penalty (float | None): Penalty on repeated audio tokens
            (10.0 in ``inference_stream``, 5.0 in the model config).
        length_penalty (float | None): Length penalty of the GPT's search
            (default 1.0).
        speed (float | None): Speaking-rate factor applied by the model
            (default 1.0).

    Measured with UTMOS on ten pt-BR sentences, two seeds each, on the
    built-in "Ana Florence": temperature 0.65, ``repetition_penalty`` 5.0,
    temperature 0.85 with ``top_p`` 0.9, ``speed`` 1.05 and a 40-token
    stream chunk all landed within the seed-to-seed spread (about ±0.15 MOS
    around 3.6), so the defaults stay Coqui's. These are knobs for a voice
    or language where they do matter, not a fix.
    """

    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    repetition_penalty: float | None = None
    length_penalty: float | None = None
    speed: float | None = None

    def __post_init__(self) -> None:
        """Refuse values the GPT cannot sample with.

        Raises:
            ValueError: When ``temperature``, ``repetition_penalty`` or
                ``speed`` is not positive, ``top_p`` is outside ``(0, 1]``
                or ``top_k`` is below one.
        """
        for name in ("temperature", "repetition_penalty", "speed"):
            value: float | None = getattr(self, name)
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.top_p is not None and not 0 < self.top_p <= 1:
            raise ValueError("top_p must be in (0, 1]")
        if self.top_k is not None and self.top_k < 1:
            raise ValueError("top_k must be at least 1")

    def as_kwargs(self) -> dict[str, float | int]:
        """Return the settings that were given, as XTTS keyword arguments.

        Returns:
            dict[str, float | int]: Only the fields that are not ``None``,
            ready for ``inference`` / ``inference_stream``.
        """
        given: dict[str, float | int] = {}
        for field in fields(self):
            value: float | int | None = getattr(self, field.name)
            if value is not None:
                given[field.name] = value
        return given


def drop_final_period(text: str) -> str:
    """Remove a single trailing period, which XTTS may read aloud.

    An ellipsis (``...`` or ``…``), a question mark and an exclamation mark
    are kept: they change the intonation and are never spoken as words.

    Args:
        text (str): One part of the text, as sent to the model.

    Returns:
        str: The text without its final period, right-stripped.

    Measured on the built-in "Ana Florence" through tempest-ai and Whisper
    large-v3-turbo: six pt-BR sentences, four syntheses each, ended with a
    period came back with an extra "ponto" 5 times in 24; without it, 0 in
    24, at the same UTMOS (3.85 against 3.83).
    """
    stripped: str = text.rstrip()
    if stripped.endswith(".") and not stripped.endswith(".."):
        return stripped[:-1].rstrip()
    return stripped


def silence_pcm(milliseconds: int, sample_rate: int = PCM_SAMPLE_RATE) -> bytes:
    """Return ``milliseconds`` of 16-bit mono silence.

    Args:
        milliseconds (int): Length of the silence; zero or less is empty.
        sample_rate (int): Rate of the PCM it is joined to.

    Returns:
        bytes: Zero samples, little-endian 16-bit.
    """
    samples: int = max(milliseconds, 0) * sample_rate // 1000
    return bytes(samples * PCM_SAMPLE_WIDTH)


__all__: list[str] = [
    "XTTS_WHOLE_PAUSE_MS",
    "XTTSSampling",
    "drop_final_period",
    "silence_pcm",
]
