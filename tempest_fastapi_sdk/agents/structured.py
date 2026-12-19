"""Getting a typed object out of an agent, not a paragraph.

An agent that ends with prose is fine for a chat and useless for a
pipeline: something downstream has to turn "The invoice totals R$ 1.240,50
and is due on the 15th" back into fields, and that step fails on the day
the model phrases it differently.

The reliable way to avoid that is **not** to ask the model for JSON and
parse the reply. It is to give the model a tool shaped like the answer and
let it finish by calling that tool. The arguments *are* the structured
output, they arrive already validated against your schema, and the same
tool-calling machinery that makes the rest of the agent work carries them
— no second format for the model to get wrong.

    >>> class Invoice(BaseSchema):
    ...     total_cents: int
    ...     due_date: str
    ...
    >>> run = await agent.run_structured("Read invoice.pdf", output=Invoice)
    >>> run.data.total_cents
    124050

Free-text parsing survives only as a fallback, for backends whose tool
calling is weak; when it runs at all, it is reported rather than hidden.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.structured`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.structured import (
    FINAL_ANSWER_TOOL as FINAL_ANSWER_TOOL,
)
from tempest_agents.agents.structured import (
    StructuredRun as StructuredRun,
)
from tempest_agents.agents.structured import (
    final_answer_tool as final_answer_tool,
)
from tempest_agents.agents.structured import (
    run_structured as run_structured,
)
from tempest_agents.agents.structured import (
    structured_verdict as structured_verdict,
)

__all__: list[str] = [
    "FINAL_ANSWER_TOOL",
    "StructuredRun",
    "final_answer_tool",
    "run_structured",
    "structured_verdict",
]
