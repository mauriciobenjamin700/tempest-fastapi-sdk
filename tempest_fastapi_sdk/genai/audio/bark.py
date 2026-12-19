"""Local multilingual text-to-speech with Bark over HuggingFace transformers.

:class:`BarkSpeech` runs ``suno/bark-small`` (or ``suno/bark``) with
``transformers.BarkModel``. The weights are MIT-licensed, and the model ships
voice presets for 13 languages, Portuguese included. It satisfies
:class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer`, so it backs
``POST /tts`` on :func:`~tempest_fastapi_sdk.genai.make_genai_router`.

Measured on an RTX 4070 Ti SUPER with ``suno/bark-small`` on transformers
4.57.6 and 5.22.1 alike (2026-10-31); the ceiling and the fp16 timing through
the raw model, the rest through this class in bf16 (its default on CUDA):

* One ``generate`` call stops at 13.95 s of audio. Portuguese text of 180
  characters came out whole (12.68 s); 240 characters were cut at 13.95 s.
  :meth:`BarkSpeech.synthesize` therefore splits the text at sentence
  boundaries into pieces of at most ``max_chunk_chars`` (160 by default),
  speaks each, and joins them with a short pause.
* It is slower than real time: 12.7 s of audio took 24 to 27 s in fp16, and
  35.75 s took 88.6 s in bf16.
* The output is mono at 24 kHz, and the same seed reproduced the same
  samples. ``generate`` takes no RNG object, so the seed goes through
  ``torch.manual_seed`` (process-wide).
* ``processor.speaker_embeddings`` lists 261 presets: 130 ``v2/`` ones
  (``v2/pt_speaker_0`` to ``v2/pt_speaker_9`` among them) and 131 legacy
  names without the prefix. An unknown preset made the processor
  raise ``FileNotFoundError`` with a file path; here it answers ``422``.
* The weights are a pickle (``pytorch_model.bin``); torch 2.14 loads it with
  ``weights_only=True``.

``torch`` and ``transformers`` are imported inside the methods that need
them, so this module imports without the ``[genai]`` extra.

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.bark`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.bark import (
    ABBREVIATIONS as ABBREVIATIONS,
)
from tempest_agents.genai.audio.bark import (
    DEFAULT_BARK_MODEL as DEFAULT_BARK_MODEL,
)
from tempest_agents.genai.audio.bark import (
    DEFAULT_MAX_CHUNK_CHARS as DEFAULT_MAX_CHUNK_CHARS,
)
from tempest_agents.genai.audio.bark import (
    MAX_SEED as MAX_SEED,
)
from tempest_agents.genai.audio.bark import (
    BarkSpeech as BarkSpeech,
)
from tempest_agents.genai.audio.bark import (
    _require_transformers as _require_transformers,
)
from tempest_agents.genai.audio.bark import (
    bark_language_code as bark_language_code,
)
from tempest_agents.genai.audio.bark import (
    split_for_bark as split_for_bark,
)

__all__: list[str] = [
    "ABBREVIATIONS",
    "DEFAULT_BARK_MODEL",
    "DEFAULT_MAX_CHUNK_CHARS",
    "MAX_SEED",
    "BarkSpeech",
    "bark_language_code",
    "split_for_bark",
]
