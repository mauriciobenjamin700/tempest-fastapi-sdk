"""What an agent can do, and what it knows while doing it.

An :class:`AgentTool` is a name, a description, a JSON-schema of its
arguments, and an async handler. The model reads the first three to decide
what to call; the agent runs the fourth.

The handler takes **two** positional arguments — ``(arguments, context)``.
The context is what makes multimodal chaining work: a tool that draws
registers ``chart.png`` on the run, and the next tool can read those bytes
back by name instead of the agent having to write them to disk or the model
having to carry base64 through a prompt.

Nothing here imports a model library; the tools are closures over objects
the caller already built.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.tools`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.tools import (
    AgentContext as AgentContext,
)
from tempest_agents.agents.tools import (
    AgentTool as AgentTool,
)
from tempest_agents.agents.tools import (
    AgentToolError as AgentToolError,
)
from tempest_agents.agents.tools import (
    ToolHandler as ToolHandler,
)
from tempest_agents.agents.tools import (
    ToolReturn as ToolReturn,
)
from tempest_agents.agents.tools import (
    text_tool as text_tool,
)

__all__: list[str] = [
    "AgentContext",
    "AgentTool",
    "AgentToolError",
    "ToolHandler",
    "ToolReturn",
    "text_tool",
]
