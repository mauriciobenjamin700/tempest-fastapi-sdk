"""Tests for the name and municipality agent tools."""

from __future__ import annotations

from typing import Any

import pytest

from tempest_fastapi_sdk.agents import (
    AgentToolError,
    municipality_search_tool,
)


async def _call(tool: Any, arguments: dict[str, Any]) -> str:
    """Run a tool's handler outside an agent.

    Args:
        tool (Any): The ``AgentTool``.
        arguments (dict[str, Any]): What the model would pass.

    Returns:
        str: The handler's text.
    """
    return str(await tool.handler(arguments, None))


class TestMunicipalitySearchTool:
    async def test_city_in_a_sentence(self) -> None:
        """Cenário: frase do usuário com cidade e UF.

        Esperado: a cidade, a UF, o código IBGE e a coordenada.
        """
        text = await _call(
            municipality_search_tool(), {"text": "moro em sao jose dos campos - sp"}
        )
        assert text.startswith("São José dos Campos/SP — IBGE 3549904, lat ")
        assert "state confirmed" in text

    async def test_uf_filters_homonyms(self) -> None:
        """Cenário: ``Bom Jesus`` com ``uf=PI``.

        Esperado: só a do Piauí.
        """
        text = await _call(
            municipality_search_tool(), {"text": "bom jesus", "uf": "PI"}
        )
        assert text.splitlines() == [
            line for line in text.splitlines() if "/PI " in line
        ]
        assert "Bom Jesus/PI" in text

    async def test_bad_state_is_a_tool_error(self) -> None:
        """Cenário: ``uf`` que não é estado.

        Esperado: ``AgentToolError`` nomeando o valor.
        """
        with pytest.raises(AgentToolError, match="XX"):
            await _call(municipality_search_tool(), {"text": "campinas", "uf": "XX"})

    async def test_nothing_found(self) -> None:
        """Cenário: texto sem cidade.

        Esperado: frase dizendo que nada foi achado.
        """
        assert await _call(
            municipality_search_tool(), {"text": "estou feliz hoje"}
        ) == ("No Brazilian municipality found in 'estou feliz hoje'.")


async def test_a_state_filters_the_sentence_instead_of_replacing_it() -> None:
    """Cenário: o modelo passa ``uf="SC"`` junto da frase inteira.

    Esperado: Florianópolis achada na frase; antes a frase inteira era
    buscada como nome de cidade e a tool respondia "nada encontrado" (2 de
    11 execuções do exemplo com ``qwen2.5:3b``).
    """
    text = await _call(
        municipality_search_tool(),
        {"text": "vou pra floripa semana que vem", "uf": "SC"},
    )
    assert text.startswith("Florianópolis/SC — IBGE 4205407")
