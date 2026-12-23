"""Ask a vision model where things are, and get boxes back.

The implementation lives in :mod:`tempest_agents.genai.grounding`, part of the
framework-free AI core of ``tempest-agents``; this module serves the very
same objects under the SDK's import path.
"""

from tempest_agents.genai.grounding import (
    LOCATE_ANYTHING_BOXES as LOCATE_ANYTHING_BOXES,
)
from tempest_agents.genai.grounding import (
    QWEN2_VL_BOXES as QWEN2_VL_BOXES,
)
from tempest_agents.genai.grounding import (
    BoundingBox as BoundingBox,
)
from tempest_agents.genai.grounding import (
    BoxFormat as BoxFormat,
)
from tempest_agents.genai.grounding import (
    GroundingFormatError as GroundingFormatError,
)
from tempest_agents.genai.grounding import (
    GroundingResult as GroundingResult,
)
from tempest_agents.genai.grounding import (
    SupportsVisionChat as SupportsVisionChat,
)
from tempest_agents.genai.grounding import (
    VisionLocator as VisionLocator,
)
from tempest_agents.genai.grounding import (
    parse_boxes as parse_boxes,
)

__all__: list[str] = [
    "LOCATE_ANYTHING_BOXES",
    "QWEN2_VL_BOXES",
    "BoundingBox",
    "BoxFormat",
    "GroundingFormatError",
    "GroundingResult",
    "SupportsVisionChat",
    "VisionLocator",
    "parse_boxes",
]
