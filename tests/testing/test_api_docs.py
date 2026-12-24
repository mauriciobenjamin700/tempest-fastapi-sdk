"""``assert_documented_routes`` and ``assert_endpoint_docs`` (#1220).

The first reads Markdown against ``app.openapi()``; the second imports a
routers package and a docs package, written to disk by each test, and pairs
the handlers with their ``EndpointDoc``.
"""

from __future__ import annotations

import importlib
import itertools
import textwrap
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
from fastapi import FastAPI

from tempest_fastapi_sdk.testing import assert_documented_routes, assert_endpoint_docs

PROJECT_NUMBERS: itertools.count[int] = itertools.count()
"""One package name per test, so an import never answers from another test's."""

ORDER_ROUTER: str = '''
from fastapi import APIRouter

from {package}.docs import order as docs

router: APIRouter = APIRouter(prefix="/orders")


@router.post("", **docs.CREATE_ORDER)
async def create_order() -> None:
    """Create."""
'''
"""A router whose only handler spreads its doc."""

ORDER_DOCS: str = """
CREATE_ORDER = {"summary": "Create an order", "description": "Creates it."}
"""
"""The doc of :data:`ORDER_ROUTER`."""


@pytest.fixture
def app() -> FastAPI:
    """An app with a login route, an order route and a hidden page."""
    application = FastAPI()

    @application.post("/api/users/login")
    async def login() -> None: ...

    @application.get("/api/orders/{order_id}")
    async def get_order(order_id: str) -> None: ...

    @application.get("/admin/orders", include_in_schema=False)
    async def admin_orders() -> None: ...

    return application


@pytest.fixture
def packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, str]], tuple[ModuleType, ModuleType]]:
    """Write a project and import its ``routers`` and ``docs`` packages."""
    name = f"api_docs_project_{next(PROJECT_NUMBERS)}"
    monkeypatch.syspath_prepend(str(tmp_path))

    def build(files: dict[str, str]) -> tuple[ModuleType, ModuleType]:
        root = tmp_path / name
        for relative in ("", "routers", "docs"):
            (root / relative).mkdir(parents=True, exist_ok=True)
            (root / relative / "__init__.py").touch()
        for relative, source in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            (path.parent / "__init__.py").touch()
            path.write_text(
                textwrap.dedent(source).replace("{package}", name), encoding="utf-8"
            )
        importlib.invalidate_caches()
        return (
            importlib.import_module(f"{name}.routers"),
            importlib.import_module(f"{name}.docs"),
        )

    return build


def _write(path: Path, text: str) -> Path:
    """Write one documentation file.

    Args:
        path (Path): The file.
        text (str): Its content.

    Returns:
        Path: ``path``.
    """
    path.write_text(text, encoding="utf-8")
    return path


class TestDocumentedRoutes:
    @pytest.mark.parametrize(
        "text",
        [
            "Call POST /api/users/login.",
            "`POST /api/users/login`",
            "`POST` `/api/users/login`",
            "**POST** /api/users/login",
            "| POST | /api/users/login |",
            "| `POST` | `/api/users/login` |",
            "`POST /api/users/login?next=/home`",
            "GET /api/orders/{id}",
            "GET /api/orders/<id>",
            "GET /api/orders/:id",
            "GET /api/orders/42",
            "GET /api/orders/3f2a5c1e-0b7d-4c1a-9d52-6a1f0c9b7e11",
            "GET /api/orders/{order_id}/",
        ],
    )
    def test_served_route_passes(self, app: FastAPI, tmp_path: Path, text: str) -> None:
        """Cenário: a rota escrita solta, com crase, em tabela, com parâmetro ou valor.

        Esperado: nenhum erro.
        """
        assert_documented_routes(app, [_write(tmp_path / "api.md", text)])

    def test_missing_route_names_the_file_the_line_and_a_way_out(
        self, app: FastAPI, tmp_path: Path
    ) -> None:
        """Cenário: uma rota sem o ``/api``, outra com método errado, outra que sumiu.

        Esperado: uma linha por rota, com arquivo, linha e a pista quando há uma.
        """
        document = _write(
            tmp_path / "api.md",
            "# API\n\nPOST /users/login\n\n`DELETE /api/orders/{id}`\n\nGET /gone\n",
        )
        with pytest.raises(AssertionError) as caught:
            assert_documented_routes(app, [document])
        assert str(caught.value).splitlines() == [
            "3 documented route(s) the app does not serve:",
            f"{document}:3: POST /users/login (did you mean POST /api/users/login?)",
            f"{document}:5: DELETE /api/orders/{{id}} (the path answers GET)",
            f"{document}:7: GET /gone",
        ]

    def test_an_action_segment_does_not_pass_for_a_parameter(
        self, app: FastAPI, tmp_path: Path
    ) -> None:
        """Cenário: ``GET /api/orders/summary``, com só a rota por id na app.

        Esperado: acusa: um segmento escrito por extenso não é valor de parâmetro.
        """
        document = _write(tmp_path / "api.md", "GET /api/orders/summary")
        with pytest.raises(AssertionError, match="GET /api/orders/summary"):
            assert_documented_routes(app, [document])

    @pytest.mark.parametrize(
        "allowed", ["GET /admin/orders", "GET /admin/*", "* /admin/*"]
    )
    def test_route_outside_the_schema_is_allowed_by_name(
        self, app: FastAPI, tmp_path: Path, allowed: str
    ) -> None:
        """Cenário: uma página com ``include_in_schema=False`` citada na doc.

        Esperado: acusa sem o ``allow`` e passa com ele, com ou sem ``*``.
        """
        document = _write(tmp_path / "api.md", "GET /admin/orders")
        with pytest.raises(AssertionError, match="GET /admin/orders"):
            assert_documented_routes(app, [document])
        assert_documented_routes(app, [document], allow=[allowed])

    def test_a_list_of_methods_is_not_a_route(
        self, app: FastAPI, tmp_path: Path
    ) -> None:
        """Cenário: a prosa diz ``GET / POST`` ao lado de uma rota servida.

        Esperado: nenhum erro.
        """
        text = "Answers GET / POST. Log in with POST /api/users/login."
        assert_documented_routes(app, [_write(tmp_path / "api.md", text)])

    def test_reading_nothing_fails(self, app: FastAPI, tmp_path: Path) -> None:
        """Cenário: um glob que não casa nada, e um arquivo sem rota.

        Esperado: os dois falham, porque o teste passaria sem conferir nada.
        """
        with pytest.raises(AssertionError, match="`files` is empty"):
            assert_documented_routes(app, tmp_path.glob("missing/*.md"))
        with pytest.raises(AssertionError, match="no `METHOD /path` found in 1"):
            assert_documented_routes(app, [_write(tmp_path / "a.md", "Hello.")])


class TestEndpointDocs:
    def test_every_handler_documented_passes(
        self,
        packages: Callable[[dict[str, str]], tuple[ModuleType, ModuleType]],
    ) -> None:
        """Cenário: um handler com a constante do nome dele, num subpacote.

        Esperado: nenhum erro.
        """
        routers, docs = packages(
            {"routers/sales/order.py": ORDER_ROUTER, "docs/order.py": ORDER_DOCS}
        )
        assert_endpoint_docs(routers, docs)

    def test_missing_orphan_and_swapped_docs_are_named(
        self,
        packages: Callable[[dict[str, str]], tuple[ModuleType, ModuleType]],
    ) -> None:
        """Cenário: um handler sem doc, um que espalha a doc de outro, uma doc órfã.

        Esperado: uma linha por problema, com o nome completo do item.
        """
        routers, docs = packages(
            {
                "routers/order.py": ORDER_ROUTER
                + '''

@router.get("", **docs.CREATE_ORDER)
async def list_orders() -> None:
    """List."""


@router.delete("")
async def drop_orders() -> None:
    """Drop."""
''',
                "docs/order.py": ORDER_DOCS
                + """
LIST_ORDERS = {"summary": "List orders", "description": "Lists them."}
GET_ORDER = {"summary": "Get an order", "description": "Gets it."}
""",
            }
        )
        with pytest.raises(AssertionError) as caught:
            assert_endpoint_docs(routers, docs)
        assert str(caught.value).splitlines() == [
            f"3 mismatch(es) between {routers.__name__} and {docs.__name__}:",
            f"{routers.__name__}.order.list_orders: the route does not spread "
            f"{docs.__name__}.order.LIST_ORDERS",
            f"{routers.__name__}.order.drop_orders: no DROP_ORDERS in {docs.__name__}",
            f"{docs.__name__}.order.GET_ORDER: no handler get_order in "
            f"{routers.__name__}",
        ]

    def test_hidden_and_library_routes_need_no_doc(
        self,
        packages: Callable[[dict[str, str]], tuple[ModuleType, ModuleType]],
    ) -> None:
        """Cenário: página fora do schema, rota montada por outra lib, router agregador.

        Esperado: nenhum erro; a rota da lib pode ter doc sem virar órfã.
        """
        routers, docs = packages(
            {
                "library.py": '''
                from fastapi import APIRouter


                def make_router(**doc: str) -> APIRouter:
                    """Build."""
                    router = APIRouter()

                    @router.get("/ping", **doc)
                    async def ping() -> None:
                        """Ping."""

                    @router.get("/pong")
                    async def pong() -> None:
                        """Pong."""

                    return router
                ''',
                "routers/order.py": ORDER_ROUTER
                + '''

@router.get("/page", include_in_schema=False)
async def page() -> None:
    """A page."""
''',
                "routers/ping.py": """
                from {package}.docs import order as docs
                from {package}.library import make_router

                router = make_router(**docs.PING)
                """,
                "routers/api.py": """
                from fastapi import APIRouter

                from .order import router as order_router

                router = APIRouter(prefix="/api")
                router.include_router(order_router)
                """,
                "docs/order.py": ORDER_DOCS
                + 'PING = {"summary": "Ping", "description": "Pings."}\n',
            }
        )
        assert_endpoint_docs(routers, docs)

    def test_a_routers_package_without_handlers_fails(
        self,
        packages: Callable[[dict[str, str]], tuple[ModuleType, ModuleType]],
    ) -> None:
        """Cenário: o pacote errado foi passado como ``routers``.

        Esperado: falha, em vez de passar sem ter comparado nada.
        """
        routers, docs = packages({"docs/order.py": ORDER_DOCS})
        with pytest.raises(AssertionError, match="no route handler found in"):
            assert_endpoint_docs(routers, docs)
