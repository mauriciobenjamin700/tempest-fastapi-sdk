"""The framework-free half of :mod:`tempest_fastapi_sdk.agents.storage`.

:class:`AgentRunSink` is the protocol the agent consumes and
:class:`InMemoryAgentRunSink` the store that needs nothing installed. They
live apart from :class:`~tempest_fastapi_sdk.agents.storage.DbAgentRunSink`
so the agent core imports without SQLAlchemy; import them from
:mod:`tempest_fastapi_sdk.agents.storage` or :mod:`tempest_fastapi_sdk.agents`,
which re-export the same objects.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents._run_sinks`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents._run_sinks import (
    AgentRunSink as AgentRunSink,
)
from tempest_agents.agents._run_sinks import (
    InMemoryAgentRunSink as InMemoryAgentRunSink,
)

__all__: list[str] = [
    "AgentRunSink",
    "InMemoryAgentRunSink",
]
