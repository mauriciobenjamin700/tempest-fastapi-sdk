"""Use an external MCP server's tools from the SDK's agents.

:class:`MCPToolset` holds one connection to an MCP server — a subprocess
spoken to over stdio, or a streamable HTTP endpoint — and turns the tools it
lists into :class:`~tempest_fastapi_sdk.agents.AgentTool` objects, so an
:class:`~tempest_fastapi_sdk.agents.Agent` calls them like any other tool::

    async with MCPToolset.stdio("uvx", ["mcp-server-time"], name="time") as mcp:
        agent = Agent(backend, tools=await mcp.tools())
        run = await agent.run("What time is it in Tokyo?")

It satisfies :class:`~tempest_fastapi_sdk.tasks.LifecycleResource`
(``connect``/``disconnect``), so it can also be opened by an app lifespan or
by ``TaskQueue(resources=[...])`` and shared for the life of the process.

Needs the ``[fastmcp]`` extra; the module imports without it, and the
constructors raise an ``ImportError`` naming the ``tempest-agents[mcp]``
extra that ``[fastmcp]`` installs.

Since #1243 the implementation lives in :mod:`tempest_agents.mcp.client`,
part of the framework-free AI core of ``tempest-agents``; this module keeps
the historical import path and serves the very same objects.
"""

from tempest_agents.mcp.client import (
    DEFAULT_MCP_CALL_TIMEOUT as DEFAULT_MCP_CALL_TIMEOUT,
)
from tempest_agents.mcp.client import MCPToolset as MCPToolset

__all__: list[str] = ["DEFAULT_MCP_CALL_TIMEOUT", "MCPToolset"]
