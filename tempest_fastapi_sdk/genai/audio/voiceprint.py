"""Voice embeddings — turning a recorded voice into a comparable vector.

A voiceprint is a fixed-length vector summarising *how someone sounds*,
not *what they said*. Two recordings of the same person land close
together; two people land far apart. Measured on the reference
recording with the bundled model: the same speaker across two utterances
scored 0.687 cosine similarity, while different speakers scored 0.146
and 0.074.

**This is biometric data.** Under the LGPD a voiceprint is *dado pessoal
sensível* (Art. 5, II), which is why
:class:`~tempest_fastapi_sdk.db.voice_profile_model.BaseVoiceProfileModel`
records consent alongside the vector and why nothing here writes audio to
disk. The embedding is not reversible into speech — you cannot play it
back — but it identifies a person as reliably as a fingerprint template,
so treat it with the same care.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.audio.voiceprint`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.audio.voiceprint import (
    DEFAULT_MATCH_THRESHOLD as DEFAULT_MATCH_THRESHOLD,
)
from tempest_agents.genai.audio.voiceprint import (
    EMBEDDING_DIMENSIONS as EMBEDDING_DIMENSIONS,
)
from tempest_agents.genai.audio.voiceprint import (
    MIN_ENROLLMENT_SECONDS as MIN_ENROLLMENT_SECONDS,
)
from tempest_agents.genai.audio.voiceprint import (
    VoiceEmbedder as VoiceEmbedder,
)
from tempest_agents.genai.audio.voiceprint import (
    VoiceMatch as VoiceMatch,
)
from tempest_agents.genai.audio.voiceprint import (
    cosine_similarity as cosine_similarity,
)
from tempest_agents.genai.audio.voiceprint import (
    pack_embedding as pack_embedding,
)
from tempest_agents.genai.audio.voiceprint import (
    unpack_embedding as unpack_embedding,
)

__all__: list[str] = [
    "DEFAULT_MATCH_THRESHOLD",
    "EMBEDDING_DIMENSIONS",
    "MIN_ENROLLMENT_SECONDS",
    "VoiceEmbedder",
    "VoiceMatch",
    "cosine_similarity",
    "pack_embedding",
    "unpack_embedding",
]
