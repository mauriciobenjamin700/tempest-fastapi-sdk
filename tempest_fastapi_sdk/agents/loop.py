"""Running an agent more than once, on purpose.

A single `Agent.run` stops when the model says it is done. That is the
right default and it is often not good enough: the model is a poor judge
of its own output, and "done" frequently means "out of ideas". These two
loops keep going.

* :func:`run_until` repeats the goal until a **predicate you wrote**
  accepts the answer. The predicate is ordinary Python — a regex, a schema
  parse, a compile step, a call to your own service — which makes it a far
  harder gate than asking the model whether it is satisfied.
* :func:`refine` runs the generate-critique-revise pattern with **two**
  agents. A second agent reading the first one's output catches what the
  author cannot, for the same reason a human reviewer does.

Both accumulate every round in a :class:`LoopResult`, so what you get back
is not just the last answer but the path to it — the earlier attempts and
each critique are usually where you learn that a prompt is wrong.

Costs add up multiplicatively here: `rounds` runs of an agent whose own
budget allows N steps is `rounds * N` model calls. That is the point of
these loops, and it is why every one of them takes a hard ceiling.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.loop`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.loop import (
    APPROVAL_TOKEN as APPROVAL_TOKEN,
)
from tempest_agents.agents.loop import (
    DEFAULT_CRITIC_PROMPT as DEFAULT_CRITIC_PROMPT,
)
from tempest_agents.agents.loop import (
    LoopIteration as LoopIteration,
)
from tempest_agents.agents.loop import (
    LoopResult as LoopResult,
)
from tempest_agents.agents.loop import (
    Verdict as Verdict,
)
from tempest_agents.agents.loop import (
    refine as refine,
)
from tempest_agents.agents.loop import (
    run_until as run_until,
)
from tempest_agents.agents.loop import (
    succeeded as succeeded,
)

__all__: list[str] = [
    "APPROVAL_TOKEN",
    "DEFAULT_CRITIC_PROMPT",
    "LoopIteration",
    "LoopResult",
    "Verdict",
    "refine",
    "run_until",
    "succeeded",
]
