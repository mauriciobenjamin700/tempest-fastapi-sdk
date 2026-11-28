"""Raw PCM: the format speech is streamed in, and its WAV wrapping.

Streamed speech travels as **PCM linear 16-bit little-endian, mono, 24 kHz**
-- the ``response_format: "pcm"`` of the OpenAI speech API and the native
output of XTTS v2 and Bark. A WAV file is the same samples behind a
44-byte header, so a player can start on the first chunk and the consumer
can still store one ``.wav`` at the end with :func:`pcm_to_wav`.

``numpy`` is imported inside the functions that need it, so the module (and
the constants) import without an audio extra.
"""

from __future__ import annotations

import io
import wave
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator

PCM_SAMPLE_RATE: Final[int] = 24000
"""Sample rate of streamed speech, in Hz (XTTS v2 and Bark output)."""

PCM_SAMPLE_WIDTH: Final[int] = 2
"""Bytes per sample: 16-bit signed integers."""

PCM_CHANNELS: Final[int] = 1
"""Streamed speech is mono."""

PCM_CHUNK_BYTES: Final[int] = PCM_SAMPLE_RATE * PCM_SAMPLE_WIDTH // 4
"""Size of the pieces a finished clip is cut into: a quarter of a second."""


def pcm_to_wav(pcm: bytes, sample_rate: int = PCM_SAMPLE_RATE) -> bytes:
    """Wrap raw 16-bit mono PCM in a WAV header.

    Args:
        pcm (bytes): The samples, 16-bit little-endian mono.
        sample_rate (int): Their rate in Hz.

    Returns:
        bytes: A complete WAV file.

    Raises:
        ValueError: When ``pcm`` has an odd number of bytes (a sample cut in
            half) or ``sample_rate`` is not positive.
    """
    if len(pcm) % PCM_SAMPLE_WIDTH:
        raise ValueError("pcm must hold whole 16-bit samples (an even length)")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(PCM_CHANNELS)
        out.setsampwidth(PCM_SAMPLE_WIDTH)
        out.setframerate(sample_rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def wav_to_pcm(wav: bytes) -> tuple[bytes, int]:
    """Read a 16-bit mono WAV back into raw PCM and its rate.

    Args:
        wav (bytes): A WAV file, 16-bit, mono.

    Returns:
        tuple[bytes, int]: The samples and their rate in Hz.

    Raises:
        ValueError: When the file is not 16-bit mono.
    """
    with wave.open(io.BytesIO(wav), "rb") as clip:
        if clip.getsampwidth() != PCM_SAMPLE_WIDTH or clip.getnchannels() != 1:
            raise ValueError("only 16-bit mono WAV can be streamed as PCM")
        return clip.readframes(clip.getnframes()), clip.getframerate()


def float_to_pcm16(
    samples: object, sample_rate: int, target_rate: int = PCM_SAMPLE_RATE
) -> bytes:
    """Convert float samples in ``[-1, 1]`` to 16-bit PCM at ``target_rate``.

    Accepts a NumPy array, a PyTorch tensor (moved to the CPU) or a list.
    Values outside the range are clipped, not wrapped, and rounded to the
    nearest step instead of truncated. A rate other than
    ``target_rate`` is resampled by linear interpolation, which is enough
    for speech going to a speaker.

    Args:
        samples (object): The waveform.
        sample_rate (int): Its rate in Hz.
        target_rate (int): The rate to emit.

    Returns:
        bytes: 16-bit little-endian mono PCM.
    """
    import numpy as np

    detach = getattr(samples, "detach", None)
    if detach is not None:
        samples = detach().float().cpu().numpy()
    wave_f = np.asarray(samples, dtype=np.float32).reshape(-1)
    if sample_rate != target_rate and wave_f.size:
        length = round(wave_f.size * target_rate / sample_rate)
        positions = np.linspace(0.0, wave_f.size - 1, num=max(length, 1))
        wave_f = np.interp(positions, np.arange(wave_f.size), wave_f).astype(np.float32)
    clipped = np.clip(wave_f, -1.0, 1.0)
    pcm: bytes = np.round(clipped * 32767.0).astype("<i2").tobytes()
    return pcm


def split_pcm(pcm: bytes, chunk_bytes: int = PCM_CHUNK_BYTES) -> Iterator[bytes]:
    """Cut PCM into pieces of whole samples, in order.

    Args:
        pcm (bytes): The samples.
        chunk_bytes (int): Target piece size; rounded down to an even number.

    Yields:
        bytes: The pieces, each holding whole samples.
    """
    size = max(chunk_bytes - chunk_bytes % PCM_SAMPLE_WIDTH, PCM_SAMPLE_WIDTH)
    for start in range(0, len(pcm), size):
        yield pcm[start : start + size]


class PCMAligner:
    """Re-cut a byte stream so every piece holds whole 16-bit samples.

    A network stream may split a sample between two reads; the odd byte is
    held back and prepended to the next piece.

    Example:

        >>> aligner = PCMAligner()
        >>> aligner.feed(b"\\x01\\x02\\x03")
        b'\\x01\\x02'
        >>> aligner.feed(b"\\x04")
        b'\\x03\\x04'
    """

    def __init__(self) -> None:
        """Start with nothing held back."""
        self._pending: bytes = b""

    def feed(self, chunk: bytes) -> bytes:
        """Return the whole samples available after ``chunk``.

        Args:
            chunk (bytes): The next bytes read.

        Returns:
            bytes: An even-length piece, possibly empty.
        """
        data = self._pending + chunk
        cut = len(data) - len(data) % PCM_SAMPLE_WIDTH
        self._pending = data[cut:]
        return data[:cut]

    @property
    def pending(self) -> bytes:
        """Return the byte held back, if any (a truncated final sample)."""
        return self._pending


__all__: list[str] = [
    "PCM_CHANNELS",
    "PCM_CHUNK_BYTES",
    "PCM_SAMPLE_RATE",
    "PCM_SAMPLE_WIDTH",
    "PCMAligner",
    "float_to_pcm16",
    "pcm_to_wav",
    "split_pcm",
    "wav_to_pcm",
]
