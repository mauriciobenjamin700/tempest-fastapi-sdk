"""Agent tools that look things up in a known list: names and municipalities.

* :func:`name_search_tool` — search any name index the service built: a
  :class:`~tempest_fastapi_sdk.text.FuzzyIndex` (spelling), a
  :class:`~tempest_fastapi_sdk.genai.rag.SemanticNameIndex` (meaning) or a
  :class:`~tempest_fastapi_sdk.genai.rag.HybridNameIndex` (both).
* :func:`municipality_search_tool` — find the Brazilian municipality a text
  mentions, with its state, IBGE code and coordinate, offline.

Both return plain text the model reads, one match per line, and tell the
model when nothing matched instead of returning an empty string.

Since 1.3.1 (#1099) :func:`name_search_tool` lives in
:mod:`tempest_agents.agents.search_tools`, the framework-free AI core of
``tempest-agents``, and this module serves the very same object;
:func:`municipality_search_tool` reads the SDK's ``geo`` data and stays here.
"""

from __future__ import annotations

from typing import Any

from tempest_agents.agents.search_tools import name_search_tool as name_search_tool
from tempest_agents.agents.tools import AgentContext, AgentTool, AgentToolError


def municipality_search_tool(
    *,
    name: str = "find_brazilian_city",
    description: str = (
        "Find the Brazilian city (municipality) a text mentions, with its "
        "state, IBGE code and coordinates. Pass the user's sentence as it "
        "was written, or just the city name; pass 'uf' when the state is "
        "known. When several cities share the name and no state is given, "
        "all are returned and you should ask the user which one."
    ),
    limit: int = 5,
) -> AgentTool:
    """Build a tool that finds Brazilian municipalities in a text.

    Uses :func:`~tempest_fastapi_sdk.geo.find_municipalities_in_text` on the
    text, keeping only the given state when the model passes ``uf``; when
    that finds nothing, falls back to
    :func:`~tempest_fastapi_sdk.geo.search_municipalities` on the whole text
    as a name. Offline: no model and no network.

    The state filters the sentence's matches rather than replacing the
    sentence search: a model that passed ``uf="SC"`` together with
    ``"vou pra floripa semana que vem"`` got "nothing found" before, because
    the whole sentence was looked up as a city name.

    Args:
        name (str): The function name the model calls.
        description (str): What the tool does, written for the model.
        limit (int): Matches to return.

    Returns:
        AgentTool: The municipality tool.
    """
    from tempest_geo.municipalities import (
        find_municipalities_in_text,
        search_municipalities,
    )

    from tempest_fastapi_sdk.utils.locations import UFEnum

    async def handler(arguments: dict[str, Any], _context: AgentContext) -> str:
        """Find the municipalities and render one per line.

        Args:
            arguments (dict[str, Any]): ``text`` and optional ``uf``.
            _context (AgentContext): Unused.

        Returns:
            str: The municipalities, or a sentence saying there were none.

        Raises:
            AgentToolError: When ``text`` is missing or ``uf`` is not a
                Brazilian state.
        """
        text = str(arguments.get("text", "")).strip()
        if not text:
            raise AgentToolError("'text' is required")
        raw_uf = str(arguments.get("uf") or "").strip().upper()
        state: UFEnum | None = None
        if raw_uf:
            try:
                state = UFEnum(raw_uf)
            except ValueError as exc:
                raise AgentToolError(
                    f"'uf' must be a Brazilian state: {raw_uf!r}"
                ) from exc
        matches = [
            match
            for match in find_municipalities_in_text(text, limit=None)
            if state is None or match.municipality.uf is state
        ][:limit]
        if not matches:
            matches = search_municipalities(text, uf=state, limit=limit)
        if not matches:
            return f"No Brazilian municipality found in {text!r}."
        lines = []
        for match in matches:
            city = match.municipality
            confirmed = "state confirmed" if match.uf_confirmed else "state not given"
            lines.append(
                f"{city.name}/{city.uf.value} — IBGE {city.ibge_code}, "
                f"lat {city.coordinate.latitude}, lon {city.coordinate.longitude}"
                f" (score {match.score:.2f}, {confirmed})"
            )
        return "\n".join(lines)

    return AgentTool(
        name=name,
        description=description,
        parameters={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "The user's sentence, or the city name.",
                },
                "uf": {
                    "type": "string",
                    "description": "Two-letter state, when known (e.g. SP).",
                },
            },
            "required": ["text"],
        },
        handler=handler,
    )


__all__: list[str] = [
    "municipality_search_tool",
    "name_search_tool",
]
