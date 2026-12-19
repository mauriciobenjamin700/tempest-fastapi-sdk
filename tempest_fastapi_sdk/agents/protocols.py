"""What an agent needs from the model it drives.

`Agent` used to take ``generator: Any``, which typed nothing: a caller
passing an embedder, a router, or a plain string only found out at the
first `await`, deep inside the loop. These protocols name the contract
instead, so a wrong object is a type error at the call site and any
engine — the SDK's ``TextGenerator``/``OllamaGenerator``, vLLM, TGI, a
hosted API — is a valid backend the moment it implements them.

The split is deliberate. `ChatBackend` is the floor: `chat` alone runs a
toolless agent, which is a single-shot answer. `ToolCallingBackend` adds
`chat_with_tools`, which is what makes the loop worth having. The agent
probes for it at runtime and falls back to `chat`, so both are accepted
where a backend is asked for.

Both describe a client we do not own, so they state only what `Agent`
actually does with it: every argument is passed **positionally** (so the
parameters are positional-only and an implementation may name them as it
likes), and no keyword option is ever passed (so an implementation does not
need ``**kwargs``). The message dicts are ``dict[str, Any]`` because the
conversation carries more than role/content strings — an assistant turn
holds its ``tool_calls`` list.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.protocols`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.protocols import (
    AgentBackend as AgentBackend,
)
from tempest_agents.agents.protocols import (
    ChatBackend as ChatBackend,
)
from tempest_agents.agents.protocols import (
    SupportsImageGeneration as SupportsImageGeneration,
)
from tempest_agents.agents.protocols import (
    SupportsVisionGenerate as SupportsVisionGenerate,
)
from tempest_agents.agents.protocols import (
    SupportsWebRetrieve as SupportsWebRetrieve,
)
from tempest_agents.agents.protocols import (
    ToolCallingBackend as ToolCallingBackend,
)
