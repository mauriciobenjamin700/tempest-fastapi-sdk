"""Testing an agent without a model.

An agent's behaviour is a function of what the model decides, which makes
it feel untestable: you cannot assert on a 0.5B model's mood. But almost
every bug worth catching is in *your* code, not the model's — a tool that
mishandles an argument, a budget that never fires, a skill whose tools
never unlock, a delegation that loses its artifacts.

All of that is testable by **scripting the model's decisions**. You state
what the model would reply, and assert on what your agent did with it:

    >>> backend = ScriptedBackend([
    ...     replies_with_tool("get_weather", city="Recife"),
    ...     replies("It is 22 degrees."),
    ... ])
    >>> run = await Agent(backend, tools=[get_weather]).run("weather?")
    >>> assert_used_tools(run, "get_weather")
    >>> assert run.output == "It is 22 degrees."

These are the same helpers the SDK's own agent suite uses. They are
exported because your agent needs the identical treatment, and because a
test that boots a real model is slow, flaky and tests the wrong thing.

Import needs no extra and no model. For the cases scripting cannot reach —
does the model actually pick the right tool? — run it against a small
local model in a separate, marked test, and keep it out of the fast suite.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.testing`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.testing import (
    FailingBackend as FailingBackend,
)
from tempest_agents.agents.testing import (
    ScriptedBackend as ScriptedBackend,
)
from tempest_agents.agents.testing import (
    assert_artifact as assert_artifact,
)
from tempest_agents.agents.testing import (
    assert_completed as assert_completed,
)
from tempest_agents.agents.testing import (
    assert_used_tools as assert_used_tools,
)
from tempest_agents.agents.testing import (
    failed_steps as failed_steps,
)
from tempest_agents.agents.testing import (
    replies as replies,
)
from tempest_agents.agents.testing import (
    replies_with_tool as replies_with_tool,
)
from tempest_agents.agents.testing import (
    replies_with_tools as replies_with_tools,
)
from tempest_agents.agents.testing import (
    tool_call as tool_call,
)
from tempest_agents.agents.testing import (
    tool_steps as tool_steps,
)

__all__: list[str] = [
    "FailingBackend",
    "ScriptedBackend",
    "assert_artifact",
    "assert_completed",
    "assert_used_tools",
    "failed_steps",
    "replies",
    "replies_with_tool",
    "replies_with_tools",
    "tool_call",
    "tool_steps",
]
