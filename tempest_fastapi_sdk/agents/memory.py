"""Three kinds of agent memory, because they answer different questions.

"The agent should remember" hides three separate needs, and picking the
wrong one is why memory features disappoint. They are all here, all
opt-in, and the table below is the whole decision:

* **Scratchpad** — lives for one run. Park a finding so a later step can
  use it without re-deriving or re-reading it.
* **Facts** — durable and editable. Something is *true* and should stay
  true: a preference, an account id, a policy. You want to read and
  correct it outside the model.
* **Recall** — durable and fuzzy. Past conversations might be relevant
  and you cannot know in advance which; semantic search decides.

The distinction that matters most is **facts vs recall**. A fact is
asserted and exact: you can list facts, edit one, delete one, and show a
user what the system believes about them. Recall is retrieved and
approximate: it surfaces text that *looks* related, which is powerful and
unauditable. Storing "the user's plan is enterprise" in recall means
nobody can correct it; storing a whole conversation as a fact means
nothing useful comes back.

Each layer is a set of tools you add to an agent, so the model reaches
for memory deliberately rather than everything being injected always:

    >>> agent = Agent(
    ...     generator,
    ...     tools=[
    ...         *scratchpad_tools(),
    ...         *fact_tools(InMemoryFactStore()),
    ...     ],
    ... )

Recall additionally injects what it finds into the system prompt, because
by the time the model knows to ask, it has usually already answered.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.memory`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.memory import (
    Fact as Fact,
)
from tempest_agents.agents.memory import (
    FactStore as FactStore,
)
from tempest_agents.agents.memory import (
    InMemoryFactStore as InMemoryFactStore,
)
from tempest_agents.agents.memory import (
    RedisFactStore as RedisFactStore,
)
from tempest_agents.agents.memory import (
    SupportsMemorySearch as SupportsMemorySearch,
)
from tempest_agents.agents.memory import (
    fact_tools as fact_tools,
)
from tempest_agents.agents.memory import (
    facts_prompt as facts_prompt,
)
from tempest_agents.agents.memory import (
    recall_prompt as recall_prompt,
)
from tempest_agents.agents.memory import (
    scratchpad as scratchpad,
)
from tempest_agents.agents.memory import (
    scratchpad_tools as scratchpad_tools,
)

__all__: list[str] = [
    "Fact",
    "FactStore",
    "InMemoryFactStore",
    "RedisFactStore",
    "SupportsMemorySearch",
    "fact_tools",
    "facts_prompt",
    "recall_prompt",
    "scratchpad",
    "scratchpad_tools",
]
