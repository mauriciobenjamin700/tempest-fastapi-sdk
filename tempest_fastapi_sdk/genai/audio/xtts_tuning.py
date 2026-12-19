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

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.xtts_tuning`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.xtts_tuning import (
    XTTS_WHOLE_PAUSE_MS as XTTS_WHOLE_PAUSE_MS,
)
from tempest_agents.genai.audio.xtts_tuning import (
    XTTSSampling as XTTSSampling,
)
from tempest_agents.genai.audio.xtts_tuning import (
    drop_final_period as drop_final_period,
)
from tempest_agents.genai.audio.xtts_tuning import (
    silence_pcm as silence_pcm,
)

__all__: list[str] = [
    "XTTS_WHOLE_PAUSE_MS",
    "XTTSSampling",
    "drop_final_period",
    "silence_pcm",
]
