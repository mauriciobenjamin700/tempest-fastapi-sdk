"""``REPO005``: a repository read inside a loop (#1345)."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.layer_lint import RULES, lint_layers

REPOSITORY: str = """
from tempest_fastapi_sdk import BaseRepository


class OrderRepository(BaseRepository):
    pass
"""


def _lines(root: Path, body: str) -> list[int]:
    """Lint a service whose method has ``body``.

    Args:
        root (Path): The project root.
        body (str): Statements of an async function, from line 1.

    Returns:
        list[int]: The lines of ``body`` that were flagged.
    """
    repository = root / "src/db/repositories/orders/order.py"
    repository.parent.mkdir(parents=True, exist_ok=True)
    repository.write_text(REPOSITORY)
    service = root / "src/services/orders/order.py"
    service.parent.mkdir(parents=True, exist_ok=True)
    service.write_text(
        "async def run(order_repository, github_repo, ids, orders):\n"
        + textwrap.indent(textwrap.dedent(body).strip("\n"), "    ")
        + "\n"
    )
    return [item.line - 1 for item in lint_layers(root, rules=frozenset({"REPO005"}))]


def test_it_enters_as_a_warning() -> None:
    assert RULES["REPO005"].severity == "warning"


@pytest.mark.parametrize(
    "method",
    ["get", "get_or_none", "get_by_id", "first", "list", "exists", "count"],
)
def test_every_read_in_a_loop(tmp_path: Path, method: str) -> None:
    body = f"""
        for order in orders:
            await order_repository.{method}({{"id": order.id}})
    """
    assert _lines(tmp_path, body) == [2]


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        ("rows = [await order_repository.get_by_id(i) for i in ids]", [1]),
        ("for batch_id in ids: await order_repository.get(batch_id)", [1]),
        ("for i in batch_ids: await order_repository.get(i)", [1]),
        ("rows = {i: await order_repository.get_by_id(i) for i in ids}", [1]),
        (
            """
            async for order in orders:
                key = order.parent_id
                if key:
                    await order_repository.get_by_id(key)
            """,
            [4],
        ),
        (
            """
            for order in orders:
                for item in order.items:
                    await order_repository.get_by_id(item.id)
            """,
            [3],
        ),
    ],
    ids=[
        "list",
        "batch-entity",
        "ids-of-batches",
        "dict",
        "derived-name",
        "nested-once",
    ],
)
def test_shapes_of_the_loop(tmp_path: Path, body: str, lines: list[int]) -> None:
    assert _lines(tmp_path, body) == lines


@pytest.mark.parametrize(
    "body",
    [
        "for order in await order_repository.list(ids): print(order)",
        "rows = [row.id for row in await order_repository.list(ids)]",
        "for order in orders: await order_repository.update(order)",
        "for chunk in ids: await order_repository.list({'id': chunk})",
        "for group in batched(ids, 9): await order_repository.list({'id': group})",
        "for at in range(0, 9, 3): await order_repository.list(ids[at:])",
        "for attempt in range(3): await order_repository.get_by_id(ids)",
        "for i in ids: await github_repo.get(i)",
        "for i in ids: await client.get(i)",
        "while ids: await order_repository.get_by_id(ids.pop())",
        "rows = await order_repository.list({'id': ids})",
    ],
    ids=[
        "source",
        "source-of-comprehension",
        "write",
        "chunks",
        "batched",
        "stepped-range",
        "retry",
        "repository-of-something-else",
        "not-a-repository",
        "while",
        "at-once",
    ],
)
def test_what_passes(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_declared_exception(tmp_path: Path) -> None:
    body = "for i in ids: await order_repository.get_by_id(i)"
    assert _lines(tmp_path, body) == [1]
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/architecture_exceptions.py").write_text(
        "ARCHITECTURE_EXCEPTIONS: dict[str, str] = {\n"
        '    "REPO005 src/services/orders/order.py": "three rows at most",\n'
        "}\n"
    )
    assert _lines(tmp_path, body) == []
