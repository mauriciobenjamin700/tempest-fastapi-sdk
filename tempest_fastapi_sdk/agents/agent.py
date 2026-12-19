"""The agent loop: a goal in, a traced run out.

`Agent` drives a text backend that supports tool calling. It asks the
model what to do, runs whatever tools the model picks, feeds the results
back, and repeats until the model answers without asking for another tool
— or until a budget stops it.

Three properties are deliberate, and each one is a bug this shape avoids:

* **A tool that raises does not end the run.** The failure is recorded on
  the step and handed to the model as an observation, because a model that
  hears "no artifact named 'chart.png'; available: plot.png" usually fixes
  it on the next turn, while an exception would throw away the work done
  so far. Only an :class:`AgentToolError` carries its text; any other
  exception reaches the model as ``"tool failed: <Type>"``, since its text
  can hold a credential the model would then be free to repeat.
* **Every ceiling is enforced, and the reason is reported.** Steps alone
  do not bound a run — one tool call can hang — so every model call and
  every tool call runs under the time left on the clock and is cancelled
  when it runs out, and the step and tool-call ceilings are checked before
  **each** call, including the calls of one many-call turn.
  :class:`~tempest_fastapi_sdk.agents.StopReasonEnum` says which one fired. A
  caller that ignores it will present truncated work as finished.
* **Binary results never enter the prompt.** Tools return text for the
  model and artifacts for the caller; artifacts are held by name so a
  later tool can consume one without base64 round-trips.

The backend is anything with ``chat_with_tools`` — the SDK's
``TextGenerator`` or ``OllamaGenerator``. A backend without it still works
for a toolless agent, which is just a single-shot answer.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.agent`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.agent import (
    DEFAULT_SYSTEM_PROMPT as DEFAULT_SYSTEM_PROMPT,
)
from tempest_agents.agents.agent import (
    Agent as Agent,
)

__all__: list[str] = [
    "DEFAULT_SYSTEM_PROMPT",
    "Agent",
]
