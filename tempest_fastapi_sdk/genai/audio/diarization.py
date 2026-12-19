"""Who spoke when — speaker diarization on ONNX Runtime.

Transcription answers *what was said*; diarization answers *who said
it*, by cutting the recording into turns and clustering the voices. The
two are independent, which is why they are separate objects here:
:class:`SpeakerDiarizer` never loads Whisper, and
:class:`~tempest_fastapi_sdk.genai.audio.stt.SpeechToText` never loads a
segmentation model.

**Why sherpa-onnx and not pyannote.** Measured, not assumed:
``pyannote.audio`` 4.0.7 declares 21 runtime dependencies including
``torch>=2.8``, ``lightning``, ``matplotlib``, three OpenTelemetry
packages and a client for its vendor's paid API — and its pretrained
pipeline is *gated* on HuggingFace, so a container build needs a token
and a manually accepted licence. ``sherpa-onnx`` declares one
dependency, runs on ONNX Runtime with no PyTorch, and its models are
openly downloadable. On a 57-second four-speaker recording it separated
all four at RTF 0.125 on CPU — eight times faster than real time.

The models are not bundled: 46 MB of weights do not belong in a wheel
that most services install for other reasons. :func:`ensure_models`
fetches them once into a cache directory, and the deployment can do that
at build time so the first request does not.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.diarization`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.diarization import (
    DEFAULT_CLUSTERING_THRESHOLD as DEFAULT_CLUSTERING_THRESHOLD,
)
from tempest_agents.genai.audio.diarization import (
    DEFAULT_MIN_DURATION_OFF as DEFAULT_MIN_DURATION_OFF,
)
from tempest_agents.genai.audio.diarization import (
    DEFAULT_MIN_DURATION_ON as DEFAULT_MIN_DURATION_ON,
)
from tempest_agents.genai.audio.diarization import (
    DIARIZATION_SAMPLE_RATE as DIARIZATION_SAMPLE_RATE,
)
from tempest_agents.genai.audio.diarization import (
    EMBEDDING_MODEL as EMBEDDING_MODEL,
)
from tempest_agents.genai.audio.diarization import (
    SEGMENTATION_MODEL as SEGMENTATION_MODEL,
)
from tempest_agents.genai.audio.diarization import (
    DiarizationModel as DiarizationModel,
)
from tempest_agents.genai.audio.diarization import (
    SpeakerDiarizer as SpeakerDiarizer,
)
from tempest_agents.genai.audio.diarization import (
    default_cache_dir as default_cache_dir,
)
from tempest_agents.genai.audio.diarization import (
    ensure_models as ensure_models,
)
from tempest_agents.genai.audio.diarization import (
    load_audio as load_audio,
)

__all__: list[str] = [
    "DEFAULT_CLUSTERING_THRESHOLD",
    "DEFAULT_MIN_DURATION_OFF",
    "DEFAULT_MIN_DURATION_ON",
    "DIARIZATION_SAMPLE_RATE",
    "EMBEDDING_MODEL",
    "SEGMENTATION_MODEL",
    "DiarizationModel",
    "SpeakerDiarizer",
    "default_cache_dir",
    "ensure_models",
    "load_audio",
]
