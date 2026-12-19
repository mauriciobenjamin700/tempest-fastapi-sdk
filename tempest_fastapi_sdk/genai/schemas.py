"""Typed schemas for the self-hosted GenAI module.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.schemas`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.schemas import (
    DTYPE_KWARG_RENAMED_IN as DTYPE_KWARG_RENAMED_IN,
)
from tempest_agents.genai.schemas import (
    AudioGenerationConfig as AudioGenerationConfig,
)
from tempest_agents.genai.schemas import (
    CapacityReport as CapacityReport,
)
from tempest_agents.genai.schemas import (
    GenAIRequestLimits as GenAIRequestLimits,
)
from tempest_agents.genai.schemas import (
    GeneratedAudio as GeneratedAudio,
)
from tempest_agents.genai.schemas import (
    GeneratedImage as GeneratedImage,
)
from tempest_agents.genai.schemas import (
    GenerationConfig as GenerationConfig,
)
from tempest_agents.genai.schemas import (
    GPUInfo as GPUInfo,
)
from tempest_agents.genai.schemas import (
    HardwareInfo as HardwareInfo,
)
from tempest_agents.genai.schemas import (
    ImageGenerationConfig as ImageGenerationConfig,
)
from tempest_agents.genai.schemas import (
    ModelDtypeEnum as ModelDtypeEnum,
)
from tempest_agents.genai.schemas import (
    precision_kwarg as precision_kwarg,
)

__all__: list[str] = [
    "DTYPE_KWARG_RENAMED_IN",
    "AudioGenerationConfig",
    "CapacityReport",
    "GPUInfo",
    "GenAIRequestLimits",
    "GeneratedAudio",
    "GeneratedImage",
    "GenerationConfig",
    "HardwareInfo",
    "ImageGenerationConfig",
    "ModelDtypeEnum",
    "precision_kwarg",
]
