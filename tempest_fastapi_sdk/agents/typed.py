"""Tools whose arguments are a Pydantic model, not a hand-written schema.

Writing JSON-schema by hand next to a Python handler means two
descriptions of the same thing, drifting apart from the first edit — the
schema says ``city`` is required, the handler reads ``arguments["town"]``,
and nothing catches it until a model calls the tool. The `@tool` decorator
removes the duplicate: declare the arguments once as a Pydantic model, and
the schema the model sees is generated from it.

    >>> class WeatherArgs(BaseSchema):
    ...     city: str = Field(description="City to look up.")
    ...
    >>> @tool("get_weather", "Get the current weather for a city.")
    ... async def get_weather(args: WeatherArgs, ctx: AgentContext) -> str:
    ...     return f"{args.city}: 22 degrees"

The handler receives a **validated instance**, so `args.city` is typed and
`mypy` checks it. And because validation now happens before the handler
runs, a model that invents an argument gets Pydantic's own error message
back as an observation — precise enough to correct from — instead of the
handler failing on a `KeyError` halfway through its work.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.typed`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.typed import (
    ToolResult as ToolResult,
)
from tempest_agents.agents.typed import (
    TypedHandler as TypedHandler,
)
from tempest_agents.agents.typed import (
    schema_of as schema_of,
)
from tempest_agents.agents.typed import (
    tool as tool,
)
from tempest_agents.agents.typed import (
    typed_tool as typed_tool,
)

__all__: list[str] = [
    "ToolResult",
    "TypedHandler",
    "schema_of",
    "tool",
    "typed_tool",
]
