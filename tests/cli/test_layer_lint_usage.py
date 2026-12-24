"""``LAY004``, ``REPO003``, ``REPO004``, ``TST005``: code that goes around a layer.

Each rule is fed the shape of #1209 and the near-misses that must stay
quiet: a model imported to annotate a type, ``get_or_none``, a page count
copied from another envelope, a ``patch`` that says what to put in place.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.layer_lint import RULES, lint_layers

USAGE_RULES: frozenset[str] = frozenset({"LAY004", "REPO003", "REPO004", "TST005"})
"""The rules this file pins."""

SDK_REPOSITORY: str = """
from tempest_fastapi_sdk import BaseRepository


class OrderRepository(BaseRepository):
    \"\"\"Orders.\"\"\"
"""
"""A repository on the SDK's base, which is what turns ``REPO003``/``REPO004`` on."""


def _write(root: Path, relative: str, source: str = "") -> Path:
    """Write a dedented source file under ``root``.

    Args:
        root (Path): The project root.
        relative (str): Path of the file below ``root``.
        source (str): The file content.

    Returns:
        Path: The written file.
    """
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
    return path


def _found(root: Path) -> list[tuple[str, int, str | None]]:
    """Run the four rules and reduce the findings.

    Args:
        root (Path): The project root.

    Returns:
        list[tuple[str, int, str | None]]: ``(code, line, subject)`` each.
    """
    return [
        (item.code, item.line, item.subject)
        for item in lint_layers(root, rules=USAGE_RULES)
    ]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project whose repository inherits the SDK's ``BaseRepository``."""
    _write(tmp_path, "src/db/repositories/orders/order.py", SDK_REPOSITORY)
    return tmp_path


def test_the_rules_enter_as_warnings() -> None:
    """Cenário: as quatro regras chegam a serviços que já existem.

    Esperado: todas são aviso.
    """
    assert {RULES[code].severity for code in USAGE_RULES} == {"warning"}


class TestSkippedLayer:
    @pytest.mark.parametrize(
        ("relative", "statement", "subject"),
        [
            (
                "src/controllers/orders/order.py",
                "from src.db.repositories import OrderRepository",
                "OrderRepository",
            ),
            (
                "src/controllers/orders/order.py",
                "from src.db import OrderRepository",
                "OrderRepository",
            ),
            (
                "src/controllers/orders/order.py",
                "from src.db import repositories",
                "repositories",
            ),
            (
                "src/controllers/orders/order.py",
                "from ...db.repositories.orders import OrderRepository",
                "OrderRepository",
            ),
            (
                "src/api/routers/orders/order.py",
                "import src.db.repositories.orders.order",
                "src.db.repositories.orders.order",
            ),
            (
                "src/services/orders/order.py",
                "from src.controllers import OrderController",
                "OrderController",
            ),
            (
                "src/services/orders/order.py",
                "from src.api.dependencies import get_session",
                "get_session",
            ),
            (
                "src/services/orders/order.py",
                "from src import api",
                "api",
            ),
            (
                "src/services/orders/order.py",
                "from src.billing.controllers.invoice import InvoiceController",
                "InvoiceController",
            ),
        ],
    )
    def test_import_that_skips_a_layer_is_reported(
        self, project: Path, relative: str, statement: str, subject: str
    ) -> None:
        """Cenário: router e controller importam repository; service, quem o chama.

        Esperado: um ``LAY004`` na linha do import, com o nome importado. O módulo
        ``src/billing`` também tem camadas, com o service ao lado do controller.
        """
        _write(project, "src/billing/services/invoice.py")
        _write(project, relative, statement)
        assert _found(project) == [("LAY004", 1, subject)]

    @pytest.mark.parametrize(
        ("relative", "statement"),
        [
            (
                "src/controllers/orders/order.py",
                "from src.db.models import OrderModel",
            ),
            ("src/api/routers/orders/order.py", "from src.db import OrderModel"),
            (
                "src/controllers/orders/order.py",
                "from src.services import OrderService",
            ),
            (
                "src/services/orders/order.py",
                "from src.db.repositories import OrderRepository",
            ),
            (
                "src/services/orders/order.py",
                "from tempest_fastapi_sdk.api import EndpointDoc",
            ),
            ("src/services/orders/order.py", "from src.services.api import client"),
            ("src/services/orders/order.py", "from src.utils.api import client"),
            (
                "src/services/orders/order.py",
                "from src.hardware.controllers.motor import MotorController",
            ),
            (
                "src/services/orders/order.py",
                "from src.hardware import controllers",
            ),
            (
                "src/hardware/controllers/motor.py",
                "from src.db.repositories import MotorRepository",
            ),
            (
                "src/api/dependencies/orders.py",
                "from src.db.repositories import OrderRepository",
            ),
        ],
    )
    def test_reachable_layer_passes(
        self, project: Path, relative: str, statement: str
    ) -> None:
        """Cenário: model para anotar, a camada de baixo, o ``api`` do SDK, o provider.

        Esperado: nenhum achado, nem num ``controllers`` que comanda hardware.
        """
        _write(project, relative, statement)
        assert _found(project) == []


class TestDeadNone:
    @pytest.mark.parametrize(
        ("body", "line"),
        [
            (
                """
                row = await self.repository.get({"id": 1})
                if row is None:
                    return None
                """,
                5,
            ),
            (
                """
                row: object = await self.order_repository.get_by_id(1)
                if not row:
                    return None
                """,
                5,
            ),
            (
                """
                if (row := await self._repo.get_by_id(1)) is not None:
                    return row
                """,
                4,
            ),
            (
                """
                return (await OrderRepository(self.session).get({})) or None
                """,
                4,
            ),
        ],
    )
    def test_none_test_after_a_raising_lookup_is_reported(
        self, project: Path, body: str, line: int
    ) -> None:
        """Cenário: ``get``/``get_by_id`` seguido de teste contra ``None``.

        Esperado: um ``REPO003`` na linha do teste, com o método como alvo.
        """
        _write(
            project,
            "src/services/orders/order.py",
            "class OrderService:\n    async def load(self) -> object:\n"
            + textwrap.indent(textwrap.dedent(body), "        "),
        )
        assert _found(project) == [("REPO003", line, "OrderService.load")]

    @pytest.mark.parametrize(
        "body",
        [
            """
            row = await self.repository.get_or_none({"id": 1})
            if row is None:
                return None
            """,
            """
            row = None
            try:
                row = await self.repository.get({"id": 1})
            except LookupError:
                pass
            if row is None:
                return None
            """,
            """
            payload = await self.cache.get("k")
            if payload is None:
                return None
            """,
            """
            row = await self.repository.get({"id": 1})
            if row.paid_at is None:
                return None
            """,
            """
            row = self.settings_repository.get("k")
            if row is None:
                return None
            """,
            """
            row = await self.cache_repo.get("k")
            if row is None:
                return None
            """,
        ],
    )
    def test_value_that_can_be_none_passes(self, project: Path, body: str) -> None:
        """Cenário: ``get_or_none``, nome com dois valores, cache, coluna, sem await.

        Esperado: nenhum achado.
        """
        _write(
            project,
            "src/services/orders/order.py",
            "class OrderService:\n    async def load(self) -> object:\n"
            + textwrap.indent(textwrap.dedent(body), "        "),
        )
        assert _found(project) == []

    @pytest.mark.parametrize(
        "override",
        [
            "async def get_by_id(self, id: int) -> OrderModel | None: ...",
            "async def get_by_id(self, id: int) -> Optional[OrderModel]: ...",
            'async def get_by_id(self, id: int) -> "OrderModel | None": ...',
            "async def get_by_id(self, id: int): ...",
        ],
    )
    @pytest.mark.parametrize(
        ("source", "receiver"),
        [
            ("", "self.vip_repository"),
            ("", "self._vip_repo"),
            ("", "VipOrderRepository(session)"),
            ("from src.db.repositories import VipOrderRepository", "self.repository"),
            ("def build(orders_repo: VipOrderRepository): ...", "self.orders_repo"),
            ("orders_repo = VipOrderRepository(session)", "orders_repo"),
        ],
    )
    def test_an_override_that_returns_none_passes(
        self, project: Path, override: str, source: str, receiver: str
    ) -> None:
        """Cenário: o repository, ou o pai dele, redefine ``get_by_id``.

        Esperado: nenhum achado: ali o ``None`` existe.
        """
        _write(
            project,
            "src/db/repositories/orders/vip.py",
            f"""
            class NullableRepository(OrderRepository):
                {override}


            class VipOrderRepository(NullableRepository):
                pass


            class VipRepository(NullableRepository):
                pass
            """,
        )
        _write(
            project,
            "src/services/orders/order.py",
            f"{source}\nasync def load(self) -> object:\n"
            f"    row = await {receiver}.get_by_id(1)\n    return row or 0\n",
        )
        assert _found(project) == []

    def test_the_other_lookups_and_repositories_still_raise(
        self, project: Path
    ) -> None:
        """Cenário: um repository redefine ``get_by_id``; o outro, com tipo certo.

        Esperado: acusa o ``get`` do primeiro e o ``get_by_id`` do segundo.
        """
        _write(
            project,
            "src/db/repositories/orders/vip.py",
            """
            class VipRepository(OrderRepository):
                async def get_by_id(self, id: int) -> OrderModel | None: ...


            class PaidRepository(OrderRepository):
                async def get_by_id(self, id: int) -> OrderModel: ...
            """,
        )
        _write(
            project,
            "src/services/orders/order.py",
            """
            async def load(self) -> object:
                first = await self.vip_repository.get({"id": 1})
                second = await self.paid_repository.get_by_id(1)
                return first or second or None
            """,
        )
        assert _found(project) == [("REPO003", 4, "load")]

    def test_the_sdk_repository_used_without_a_subclass(self, tmp_path: Path) -> None:
        """Cenário: um projeto sem repository próprio, só o ``BaseRepository``.

        Esperado: acusa no service que o parametriza, no que o recebe por tipo e
        no que só diz ``self.repository``.
        """
        _write(
            tmp_path,
            "src/services/orders/order.py",
            """
            from tempest_fastapi_sdk.db import BaseRepository


            class OrderService(BaseService[BaseRepository[OrderModel, Out], Out]):
                async def load(self) -> object:
                    return (await self.repository.get_by_id(1)) or None


            async def read(orders_repo: BaseRepository[OrderModel, Out]) -> object:
                return (await orders_repo.get_by_id(1)) or None
            """,
        )
        _write(
            tmp_path,
            "src/services/orders/other.py",
            """
            class OtherService:
                async def load(self) -> object:
                    return (await self.repository.get_by_id(1)) or None
            """,
        )
        assert _found(tmp_path) == [
            ("REPO003", 6, "OrderService.load"),
            ("REPO003", 10, "read"),
            ("REPO003", 3, "OtherService.load"),
        ]

    def test_a_repository_outside_the_sdk_passes(self, project: Path) -> None:
        """Cenário: um repository sobre Redis, que não herda do SDK.

        Esperado: nenhum achado: o ``get`` dele não é o do ``BaseRepository``.
        """
        _write(
            project,
            "src/db/repositories/session.py",
            """
            class SessionRepository:
                async def get(self, key: str) -> str: ...
            """,
        )
        _write(
            project,
            "src/services/orders/order.py",
            """
            async def load(self) -> object:
                return (await self.session_repository.get("k")) or None
            """,
        )
        assert _found(project) == []

    def test_a_kept_branch_is_declared(self, project: Path) -> None:
        """Cenário: o projeto decide manter o ramo.

        Esperado: a entrada em ``architecture_exceptions.py`` tira o achado.
        """
        _write(
            project,
            "src/services/orders/inbox.py",
            """
            class InboxService:
                async def load(self) -> object:
                    row = await self.order_repository.get({"id": 1})
                    if row is None:
                        return None
                    return row
            """,
        )
        assert _found(project) == [("REPO003", 4, "InboxService.load")]
        _write(
            project,
            "tests/architecture_exceptions.py",
            """
            ARCHITECTURE_EXCEPTIONS: dict[str, str] = {
                "REPO003 src/services/orders/inbox.py::InboxService.load": (
                    "the branch narrows the type for a checker"
                ),
            }
            """,
        )
        assert _found(project) == []


class TestManualPages:
    @pytest.mark.parametrize(
        "body",
        [
            "return select(OrderModel).offset((page - 1) * size).limit(size)",
            "return select(OrderModel).limit(size).offset(offset=(page - 1) * size)",
            "return query.order_by(OrderModel.id).offset(size)",
            "return PageSchema(page=page, total=total, pages=-(-total // size))",
            "return PageSchema(page=1, total=total, pages=math.ceil(total / size))",
            'return {"page_size": size, "total": total, "pages": count(total, size)}',
            "return PageSchema(page_size=size, total=0, pages=count(0, size))",
        ],
    )
    def test_page_written_by_hand_is_reported(self, project: Path, body: str) -> None:
        """Cenário: ``.offset(...)`` e o envelope com ``pages`` calculado.

        Esperado: um ``REPO004`` por ocorrência, com o método como alvo.
        """
        _write(
            project,
            "src/services/orders/order.py",
            "class OrderService:\n"
            "    def page(self, total: int, page: int, size: int) -> object:\n"
            f"        {body}\n",
        )
        assert _found(project) == [("REPO004", 3, "OrderService.page")]

    @pytest.mark.parametrize(
        ("body", "line"),
        [
            (
                """
                query = select(OrderModel)
                query = query.offset(10)
                return query
                """,
                4,
            ),
            (
                """
                query = build().limit(size)
                return query.offset(10)
                """,
                4,
            ),
            (
                """
                pages = max(1, -(-total // size))
                return PageSchema(total=total, page=page, pages=pages)
                """,
                4,
            ),
        ],
    )
    def test_a_name_in_between_does_not_hide_it(
        self, project: Path, body: str, line: int
    ) -> None:
        """Cenário: a query ou a contagem guardada numa variável antes.

        Esperado: um ``REPO004`` na linha que pagina.
        """
        _write(
            project,
            "src/services/orders/order.py",
            "class OrderService:\n"
            "    def page(self, total: int, page: int, size: int) -> object:\n"
            + textwrap.indent(textwrap.dedent(body).lstrip(), "        "),
        )
        assert _found(project) == [("REPO004", line, "OrderService.page")]

    def test_a_query_received_as_a_parameter(self, project: Path) -> None:
        """Cenário: a função recebe um ``Select`` e só aplica o ``.offset``.

        Esperado: um ``REPO004``.
        """
        _write(
            project,
            "src/services/orders/order.py",
            "def skip(query: Select[tuple[OrderModel]], rows: int) -> object:\n"
            "    return query.offset(rows)\n",
        )
        assert _found(project) == [("REPO004", 2, "skip")]

    @pytest.mark.parametrize(
        "body",
        [
            "return PageSchema(items=rows, total=page.total, pages=page.pages)",
            'return PageSchema(items=rows, total=9, pages=page["pages"])',
            "return PageSchema(items=[], total=0, pages=0)",
            "return render(pages=count(rows))",
            "return cursor.offset()",
            "return cell.offset(1, 0)",
            "return rect.offset(dx=3, dy=4)",
            "return DocumentSchema(name='a', pages=len(pdf.pages), size=len(raw))",
            "return {'pages': [page.text for page in pdf], 'total': len(pdf)}",
            "return ExcerptSchema(page=blocks[0], pages=sorted(blocks))",
            """return PageSchema(
            total=data["total"], page=data["page"], pages=data.get("pages", 0))""",
            """return PageSchema(
            total=data["total"], page=data["page"], pages=int(data["last_page"]))""",
            """return PageSchema(total=data["total"], page=data["page"],
            pages=math.ceil(data["total"] / data["per_page"]))""",
            """return PageSchema(items=ranked[start : start + size],
            total=len(ranked), page=page, pages=count(len(ranked), size))""",
            """total = len(ranked)
        pages = (total + size - 1) // size
        return PageSchema(items=ranked[:9], total=total, page=page, pages=pages)""",
        ],
    )
    def test_page_that_is_not_computed_passes(self, project: Path, body: str) -> None:
        """Cenário: contagem copiada, página vazia, ``pages`` que não é envelope.

        Também o ``.offset`` que não é de query, a resposta de outra API e a lista
        ordenada em memória, que ``paginate`` não saberia montar. Esperado: nenhum
        achado.
        """
        _write(
            project,
            "src/services/orders/order.py",
            f"class OrderService:\n    def page(self) -> object:\n        {body}\n",
        )
        assert _found(project) == []

    @pytest.mark.parametrize(
        ("returned", "expected"),
        [
            ("return ranked[start:], len(ranked)", []),
            ("return rows, await self.repository.count()", ["OrderService.page"]),
        ],
    )
    def test_a_list_ranked_by_another_method(
        self, project: Path, returned: str, expected: list[str]
    ) -> None:
        """Cenário: a lista e o total vêm de um método da mesma classe.

        Esperado: nada quando ele devolve ``len(...)`` da lista que ordenou; um
        ``REPO004`` quando o total foi contado no banco.
        """
        _write(
            project,
            "src/services/orders/order.py",
            f"""
            class OrderService:
                async def search(self, start: int) -> tuple[list[object], int]:
                    ranked = rank(await self.repository.list())
                    {returned}

                async def page(self, page: int, size: int) -> object:
                    rows, total = await self.search((page - 1) * size)
                    return PageSchema(total=total, page=page, pages=-(-total // size))
            """,
        )
        assert [item[2] for item in _found(project)] == expected

    def test_an_offset_that_is_not_a_page_is_declared(self, project: Path) -> None:
        """Cenário: um repository usa ``.offset(...)`` para pegar a mediana.

        Esperado: acusa sem a entrada e passa com ela.
        """
        path = _write(
            project,
            "src/db/repositories/orders/order.py",
            SDK_REPOSITORY
            + "\n    async def median(self, middle: int) -> object:\n"
            + "        return select(OrderModel).offset(middle).limit(1)\n",
        )
        assert [(item[0], item[2]) for item in _found(project)] == [
            ("REPO004", "OrderRepository.median")
        ]
        _write(
            project,
            "tests/architecture_exceptions.py",
            f"""
            ARCHITECTURE_EXCEPTIONS: dict[str, str] = {{
                "REPO004 {path.relative_to(project).as_posix()}": (
                    "the offset picks the median row, it is not a page"
                ),
            }}
            """,
        )
        assert _found(project) == []


def test_a_base_of_its_own_turns_the_repository_rules_off(tmp_path: Path) -> None:
    """Cenário: projeto com ``BaseRepository`` próprio, cujo ``get`` devolve ``None``.

    Esperado: ``REPO003`` e ``REPO004`` não acusam: descrevem a base do SDK.
    """
    _write(
        tmp_path,
        "src/services/orders/order.py",
        """
        from company_kit.repository import BaseRepository


        class OrderService:
            async def load(self) -> object:
                row = await self.repository.get(1)
                if row is None:
                    return select(OrderModel).offset(10)
                return row
        """,
    )
    assert _found(tmp_path) == []


class TestBareConfigMock:
    @pytest.mark.parametrize(
        ("call", "subject"),
        [
            ('patch("src.core.app.config")', "src.core.app.config"),
            ('mock.patch("src.core.settings")', "src.core.settings"),
            ('mocker.patch("src.core.app.config")', "src.core.app.config"),
            ('patch.object(app, "config")', "config"),
            ('patch("src.core.app.config", create=True)', "src.core.app.config"),
        ],
    )
    def test_patch_without_a_substitute_is_reported(
        self, tmp_path: Path, call: str, subject: str
    ) -> None:
        """Cenário: ``patch`` das settings sem dizer o que entra no lugar.

        Esperado: um ``TST005`` com o alvo, também num ``conftest.py``.
        """
        _write(tmp_path, "src/core/app.py")
        if call.startswith("mocker"):
            source = f"def stub(mocker) -> None:\n    {call}\n"
        else:
            source = f"def stub() -> None:\n    {call}\n"
        _write(tmp_path, "tests/conftest.py", source)
        assert _found(tmp_path) == [("TST005", 2, subject)]

    @pytest.mark.parametrize(
        "call",
        [
            'patch("src.core.app.config", SimpleNamespace(DEBUG=True))',
            'patch("src.core.app.config", new=SimpleNamespace(DEBUG=True))',
            'patch("src.core.app.config", autospec=True)',
            'patch.object(app, "config", SimpleNamespace(DEBUG=True))',
            'patch.object(app, "config", new=SimpleNamespace(DEBUG=True))',
            'patch("src.core.app.send")',
            'patch("src.core.app.config.DEBUG")',
            'client.patch("/api/config")',
            "patch.dict(config)",
        ],
    )
    def test_patch_with_a_substitute_passes(self, tmp_path: Path, call: str) -> None:
        """Cenário: substituto posicional, ``new=``, ``autospec``, ou outro alvo.

        Esperado: nenhum achado.
        """
        _write(tmp_path, "src/core/app.py")
        _write(tmp_path, "tests/conftest.py", f"def stub() -> None:\n    {call}\n")
        assert _found(tmp_path) == []
