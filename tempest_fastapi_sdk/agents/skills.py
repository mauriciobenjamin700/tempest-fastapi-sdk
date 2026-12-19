"""Capabilities the agent loads only when it decides to use them.

Every tool an agent can call sits in its prompt, and every line there
costs context and dilutes attention. Ten well-documented capabilities —
each with its conventions, its edge cases, its worked example — is more
instruction than a small local model can hold, and quality drops on all
ten.

A **skill** solves that by splitting what the model needs to *choose*
from what it needs to *do*:

* the **name and one-line description** are always in the prompt, which
  is all it takes to decide the skill is relevant;
* the **full instructions and the skill's own tools** arrive only after
  the model loads it.

So a hundred capabilities cost a hundred short lines, and the one being
used gets the whole page.

    >>> invoicing = Skill(
    ...     name="invoicing",
    ...     description="Read and validate Brazilian invoices (NF-e).",
    ...     instructions=INVOICE_GUIDE,      # as long as it needs to be
    ...     tools=[parse_nfe, validate_cnpj],
    ... )
    >>> agent = Agent(generator, skills=[invoicing])

This is the same progressive-disclosure shape Claude Code uses for its
own skills, for the same reason: the limit is attention, not storage.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.skills`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.skills import (
    LOAD_SKILL_TOOL as LOAD_SKILL_TOOL,
)
from tempest_agents.agents.skills import (
    Skill as Skill,
)
from tempest_agents.agents.skills import (
    discover_skills as discover_skills,
)
from tempest_agents.agents.skills import (
    load_skill_tool as load_skill_tool,
)
from tempest_agents.agents.skills import (
    loaded_skills as loaded_skills,
)
from tempest_agents.agents.skills import (
    skill_from_markdown as skill_from_markdown,
)
from tempest_agents.agents.skills import (
    skills_prompt as skills_prompt,
)

__all__: list[str] = [
    "LOAD_SKILL_TOOL",
    "Skill",
    "discover_skills",
    "load_skill_tool",
    "loaded_skills",
    "skill_from_markdown",
    "skills_prompt",
]
