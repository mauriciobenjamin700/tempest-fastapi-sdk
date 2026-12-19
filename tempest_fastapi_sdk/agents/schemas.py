"""Typed shapes for an agent run: budget, trace, artifacts, verdict.

Everything here is plain Pydantic + :class:`~tempest_fastapi_sdk.core.BaseStrEnum`,
so this module imports with **no** optional extra installed. The models a
run actually drives are injected by the caller.

The design decision worth stating: an agent's value is not only its final
answer but the **record of how it got there**. A run that produced a good
answer through a tool that silently errored is a run you need to see. So
every step — the model's own turns and each tool call, with arguments,
output, elapsed time and error — is captured in :class:`AgentStep`, and the
run reports why it stopped rather than just stopping.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.schemas`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.schemas import (
    AgentArtifact as AgentArtifact,
)
from tempest_agents.agents.schemas import (
    AgentBudget as AgentBudget,
)
from tempest_agents.agents.schemas import (
    AgentRun as AgentRun,
)
from tempest_agents.agents.schemas import (
    AgentStep as AgentStep,
)
from tempest_agents.agents.schemas import (
    StepKindEnum as StepKindEnum,
)
from tempest_agents.agents.schemas import (
    StopReasonEnum as StopReasonEnum,
)
from tempest_agents.agents.schemas import (
    ToolResult as ToolResult,
)

__all__: list[str] = [
    "AgentArtifact",
    "AgentBudget",
    "AgentRun",
    "AgentStep",
    "StepKindEnum",
    "StopReasonEnum",
    "ToolResult",
]
