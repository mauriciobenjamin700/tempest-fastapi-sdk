"""Agents that delegate to other agents.

There is no separate "team" object here, and that is the design. An agent
already knows how to pick a tool by name and read what it returns, so the
cheapest way to let it hand work to a specialist is to make the specialist
**a tool**. `agent_tool` does exactly that: one `Agent` in, one
:class:`~tempest_fastapi_sdk.agents.AgentTool` out. Composition falls out
of what already exists rather than needing a second mechanism.

What delegation *does* need is three guards, because the failure modes are
not the same as a plain tool's:

* **The clock is inherited.** A sub-agent may finish sooner than its own
  budget allows but never later than its parent's, since the parent is the
  one holding a request open. `AgentContext.deadline` carries the earlier
  of the two.
* **Depth is bounded.** Nothing stops a model from having A delegate to B
  which delegates back to A. `max_depth` turns that from an infinite loop
  into a refusal the model can read.
* **The child's work comes back.** Its artifacts merge into the parent's
  namespace under a prefix, and its trace hangs off the parent's step
  instead of vanishing.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.multi`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.multi import (
    DEFAULT_MAX_DEPTH as DEFAULT_MAX_DEPTH,
)
from tempest_agents.agents.multi import (
    agent_tool as agent_tool,
)
from tempest_agents.agents.multi import (
    team_tools as team_tools,
)

__all__: list[str] = [
    "DEFAULT_MAX_DEPTH",
    "agent_tool",
    "team_tools",
]
