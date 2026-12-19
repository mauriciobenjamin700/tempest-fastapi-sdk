"""Local music generation with MusicGen over HuggingFace transformers.

:class:`MusicGenerator` loads a MusicGen checkpoint
(``facebook/musicgen-small``, ``facebook/musicgen-stereo-small``, ...) and
renders on your own hardware, with the conventions of
:class:`~tempest_fastapi_sdk.genai.AudioGenerator`: lazy load on a worker
thread, idle unload, one render at a time, :class:`GeneratedAudio` WAVs
carrying their seed. It satisfies
:class:`~tempest_fastapi_sdk.genai.SupportsAudioGeneration`, so it backs
``POST /audio`` on :func:`~tempest_fastapi_sdk.genai.make_genai_router`.

MusicGen is autoregressive, not a diffusion model, and that shapes the
config. Measured on an RTX 4070 Ti SUPER with transformers 4.57.6 and 5.22.1
(2026-10-31):

* Length is a token budget: the model emits 50 frames per second, and
  ``n`` new tokens decode to ``(n - 3) * 640`` samples at 32 kHz, so a clip
  comes out 60 ms shorter than asked (5 s requested gave 4.94 s).
  ``seconds`` is converted to ``round(seconds * 50)`` tokens and the
  returned :attr:`GeneratedAudio.seconds` is the real length.
* The decoder has 2048 positions. 2048 tokens rendered 40.9 s; 2049 raised a
  CUDA device-side assert, and that error is sticky -- every later CUDA call
  in the process failed. :meth:`MusicGenerator.generate` refuses a length
  past the window with ``422`` before the model runs.
* ``steps`` and ``negative_prompt`` have no MusicGen equivalent and are
  refused with ``422`` rather than ignored.
* Without ``seconds`` the checkpoint's own default applies: 29.92 s for
  ``musicgen-small`` and ``musicgen-stereo-small`` (``max_length`` 1500).
* The same seed reproduced the same waveform, and the clips of one batched
  call differed from each other. transformers' ``generate`` takes no RNG
  object, so the seed is applied with ``torch.manual_seed``, which seeds the
  process-wide generator.

MusicGen weights are ``cc-by-nc-4.0`` (non-commercial). ``torch`` and
``transformers`` are imported inside the methods that need them, so this
module imports without the ``[genai]`` extra.

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.music_generation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.music_generation import (
    MAX_MELODY_SECONDS as MAX_MELODY_SECONDS,
)
from tempest_agents.genai.music_generation import (
    MELODY_MODEL_TYPE as MELODY_MODEL_TYPE,
)
from tempest_agents.genai.music_generation import (
    UNSUPPORTED_FIELDS as UNSUPPORTED_FIELDS,
)
from tempest_agents.genai.music_generation import (
    MusicGenerator as MusicGenerator,
)
from tempest_agents.genai.music_generation import (
    _require_transformers as _require_transformers,
)
from tempest_agents.genai.music_generation import (
    check_music_config as check_music_config,
)
from tempest_agents.genai.music_generation import (
    music_tokens as music_tokens,
)
from tempest_agents.genai.music_generation import (
    refuse_unsupported_fields as refuse_unsupported_fields,
)

__all__: list[str] = [
    "MAX_MELODY_SECONDS",
    "MELODY_MODEL_TYPE",
    "UNSUPPORTED_FIELDS",
    "MusicGenerator",
    "check_music_config",
    "music_tokens",
    "refuse_unsupported_fields",
]
