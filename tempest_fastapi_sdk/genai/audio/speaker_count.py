"""Estimating how many people are in a recording.

Diarization has to answer two questions, and only one of them is easy.
*Where does each turn start and end* comes from the segmentation model.
*How many distinct voices are there* does not come from any model — it
has to be inferred from how the turn embeddings group, and that is the
part that gets a transcript wrong in ways nobody notices: eight
participants in a two-person call, or four people collapsed into one.

Two ways to infer it, measured on a ten-case benchmark whose speaker
count is correct **by construction** (turns drawn from distinct
recordings, so distinct people, rather than from a diarizer's own
output):

| method             | exact | mean error |
| ------------------ | ----- | ---------- |
| threshold 0.5      | 4/10  | 1.90       |
| threshold 0.7      | 8/10  | 0.40       |
| threshold 0.9      | 8/10  | 0.20       |
| **spectral gap**   | 9/10  | 0.10       |

The spectral gap wins, and it wins for a structural reason rather than a
lucky constant: a threshold asks *how close is close enough*, a question
whose answer changes with the microphone, the language and the room,
while the gap asks *where does this affinity matrix naturally split*,
which is a property of the recording itself.

The cost is one embedding per turn plus an eigendecomposition of a
matrix the size of the turn count — negligible next to the segmentation
pass that produced the turns.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.speaker_count`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.speaker_count import (
    DEFAULT_AFFINITY_PERCENTILE as DEFAULT_AFFINITY_PERCENTILE,
)
from tempest_agents.genai.audio.speaker_count import (
    DEFAULT_MAX_SPEAKERS as DEFAULT_MAX_SPEAKERS,
)
from tempest_agents.genai.audio.speaker_count import (
    SOLO_COHESION_P10 as SOLO_COHESION_P10,
)
from tempest_agents.genai.audio.speaker_count import (
    SUPPRESSION_FACTOR as SUPPRESSION_FACTOR,
)
from tempest_agents.genai.audio.speaker_count import (
    affinity_report as affinity_report,
)
from tempest_agents.genai.audio.speaker_count import (
    estimate_speaker_count as estimate_speaker_count,
)

__all__: list[str] = [
    "DEFAULT_AFFINITY_PERCENTILE",
    "DEFAULT_MAX_SPEAKERS",
    "SOLO_COHESION_P10",
    "SUPPRESSION_FACTOR",
    "affinity_report",
    "estimate_speaker_count",
]
