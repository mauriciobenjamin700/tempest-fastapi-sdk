"""Which path parameter of an exposed route may carry a slash.

FastMCP 4.2.10 started refusing ``/`` in every path parameter and added
``allow_path_slashes`` to accept it again, for the whole provider. A route
declares the choice per parameter (``{key:path}``), so these tests pin the
per-parameter answer: the declared one receives its slashes, every other
one refuses them, also when both live in the same route or when another
exposed tool is the one that accepts them.

The routes are declared on the app and, in :class:`TestIncludedRouter`, on
nested routers: FastAPI keeps an included router as one entry of
``app.routes``, and the call used to be answered ``404`` for every one of
its routes.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

pytest.importorskip("fastmcp")

from fastapi import APIRouter, FastAPI
from fastmcp import Client, FastMCP
from fastmcp.server.providers.openapi import OpenAPIProvider
from mcp.types import TextContent

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.mcp import _routes, add_fastapi_routes

ACCEPTS_SLASH_OPTION: bool = (
    "allow_path_slashes" in inspect.signature(OpenAPIProvider).parameters
)
"""Whether the installed fastmcp refuses slashes on its own (4.2.10 on)."""

Hits = list[tuple[str, dict[str, str]]]


def _storage_router(hits: Hits, *, prefix: str = "") -> APIRouter:
    """Build the routes under test, recording what each one received.

    Args:
        hits (Hits): Where every call is recorded.
        prefix (str): The router's own prefix.

    Returns:
        APIRouter: ``get_file``, ``get_secret``, ``get_blob`` and
        ``get_tenant_blob``.
    """
    router = APIRouter(prefix=prefix)

    @router.get("/files/{name}", operation_id="get_file")
    async def get_file(name: str) -> dict[str, str]:
        hits.append(("get_file", {"name": name}))
        return {"name": name}

    @router.get("/files/{name}/secret", operation_id="get_secret")
    async def get_secret(name: str) -> dict[str, str]:
        hits.append(("get_secret", {"name": name}))
        return {"secret": name}

    @router.get("/blobs/{key:path}", operation_id="get_blob")
    async def get_blob(key: str) -> dict[str, str]:
        hits.append(("get_blob", {"key": key}))
        return {"key": key}

    @router.get("/tenants/{tenant}/blobs/{key:path}", operation_id="get_tenant_blob")
    async def get_tenant_blob(tenant: str, key: str) -> dict[str, str]:
        hits.append(("get_tenant_blob", {"tenant": tenant, "key": key}))
        return {"tenant": tenant, "key": key}

    @router.get("/from/{source:path}/to/{target:path}", operation_id="copy_blob")
    async def copy_blob(source: str, target: str) -> dict[str, str]:
        hits.append(("copy_blob", {"source": source, "target": target}))
        return {"source": source, "target": target}

    return router


def _app(hits: Hits) -> FastAPI:
    """Build an app that declares the routes itself.

    Args:
        hits (Hits): Where every call is recorded.

    Returns:
        FastAPI: The app, its routes flat in ``app.routes``.
    """
    app = FastAPI()
    register_exception_handlers(app, log_traceback=False)
    app.router.routes.extend(_storage_router(hits).routes)
    return app


async def _call(
    app: FastAPI,
    operations: list[str],
    name: str,
    arguments: dict[str, str],
) -> tuple[bool, str]:
    """Expose ``operations`` of ``app`` and call one of them.

    Args:
        app (FastAPI): The app whose routes are exposed.
        operations (list[str]): The ``operation_id`` values to expose.
        name (str): The tool to call.
        arguments (dict[str, str]): Its arguments.

    Returns:
        tuple[bool, str]: Whether the tool failed, and its text.
    """
    server = FastMCP("storage")
    add_fastapi_routes(server, app, operations=operations)
    async with Client(server) as client:
        result = await client.call_tool(name, arguments, raise_on_error=False)
    text = "".join(
        part.text for part in result.content if isinstance(part, TextContent)
    )
    return result.is_error, text


class TestDeclaredPathParameter:
    @pytest.mark.parametrize(
        "key",
        ["a", "a/b", "2026/12/relatório final.pdf", "/abs/path", "a//b"],
    )
    async def test_the_route_receives_the_value_as_sent(self, key: str) -> None:
        hits: Hits = []
        failed, text = await _call(_app(hits), ["get_blob"], "get_blob", {"key": key})
        assert not failed, text
        assert hits == [("get_blob", {"key": key})]

    async def test_the_other_parameters_of_the_route_still_work(self) -> None:
        hits: Hits = []
        failed, text = await _call(
            _app(hits),
            ["get_tenant_blob"],
            "get_tenant_blob",
            {"tenant": "acme", "key": "a/b"},
        )
        assert not failed, text
        assert hits == [("get_tenant_blob", {"tenant": "acme", "key": "a/b"})]

    async def test_a_dot_segment_stays_refused(self) -> None:
        hits: Hits = []
        failed, _ = await _call(
            _app(hits),
            ["get_blob"],
            "get_blob",
            {"key": "a/../../secret"},
        )
        assert failed
        assert hits == []

    async def test_a_value_the_route_would_split_elsewhere_is_refused(self) -> None:
        """Two ``:path`` parameters leave the split to a greedy match.

        ``source="a"``, ``target="b/to/c"`` is routed as ``source="a/to/b"``,
        ``target="c"``: the call would copy something the tool did not name.
        """
        hits: Hits = []
        app = _app(hits)
        failed, text = await _call(
            app,
            ["copy_blob"],
            "copy_blob",
            {"source": "a", "target": "b/to/c"},
        )
        assert failed
        assert hits == []
        assert "changes the value of source, target" in text
        failed, text = await _call(
            app,
            ["copy_blob"],
            "copy_blob",
            {"source": "a/x", "target": "b/c"},
        )
        assert not failed, text
        assert hits == [("copy_blob", {"source": "a/x", "target": "b/c"})]


class TestOtherParameters:
    async def test_a_slash_is_refused_beside_a_path_parameter(self) -> None:
        """``acme/blobs/x`` as a tenant would be routed as tenant ``acme``."""
        hits: Hits = []
        failed, text = await _call(
            _app(hits),
            ["get_tenant_blob"],
            "get_tenant_blob",
            {"tenant": "acme/blobs/x", "key": "a"},
        )
        assert failed
        assert hits == []
        assert "changes the value of key, tenant" in text

    async def test_a_slash_is_refused_when_another_tool_accepts_it(self) -> None:
        """Exposing ``get_blob`` does not open ``get_file`` to slashes.

        All three operations are exposed, so the check on the selection
        alone would let ``get_file`` run ``get_secret``.
        """
        hits: Hits = []
        failed, _ = await _call(
            _app(hits),
            ["get_file", "get_secret", "get_blob"],
            "get_file",
            {"name": "x/secret"},
        )
        assert failed
        assert hits == []

    @pytest.mark.skipif(
        not ACCEPTS_SLASH_OPTION,
        reason="this fastmcp refuses no separator, so nothing was turned off",
    )
    @pytest.mark.parametrize(
        "tenant",
        ["acme%2Fx", "acme%252Fx", "acme\\x", "acme%5Cx"],
    )
    @pytest.mark.parametrize("operation", ["get_file", "get_tenant_blob"])
    async def test_a_separator_fastmcp_refuses_stays_refused(
        self,
        operation: str,
        tenant: str,
    ) -> None:
        """What fastmcp refuses with the option off is refused with it on."""
        hits: Hits = []
        app = _app(hits)
        arguments = (
            {"name": tenant}
            if operation == "get_file"
            else {"tenant": tenant, "key": "a/b"}
        )
        failed, _ = await _call(
            app, ["get_file", "get_tenant_blob"], operation, arguments
        )
        assert failed
        assert hits == []

    async def test_a_value_with_other_reserved_characters_arrives_whole(self) -> None:
        hits: Hits = []
        name = "relatório 50% #1?x=1&y=ç.pdf"
        failed, text = await _call(
            _app(hits),
            ["get_file", "get_blob"],
            "get_file",
            {"name": name},
        )
        assert not failed, text
        assert hits == [("get_file", {"name": name})]


class TestSlashOption:
    def test_it_is_left_out_when_fastmcp_does_not_know_it(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The floor (4.1.0) raises ``TypeError`` for the unknown option."""

        class FloorProvider(OpenAPIProvider):
            """The provider with the arguments fastmcp 4.1.0 accepts."""

            def __init__(
                self,
                openapi_spec: dict[str, Any],
                client: Any = None,
                *,
                route_map_fn: Any = None,
                mcp_component_fn: Any = None,
            ) -> None:
                super().__init__(
                    openapi_spec,
                    client,
                    route_map_fn=route_map_fn,
                    mcp_component_fn=mcp_component_fn,
                )

        monkeypatch.setattr(_routes, "OpenAPIProvider", FloorProvider)
        exposed = add_fastapi_routes(
            FastMCP("floor"),
            _app([]),
            operations=["get_blob"],
        )
        assert exposed == ["get_blob"]

    @pytest.mark.skipif(not ACCEPTS_SLASH_OPTION, reason="no option to record")
    @pytest.mark.parametrize(
        ("operations", "expected"),
        [
            (["get_file"], None),
            (["get_file", "get_secret"], None),
            (["get_blob"], True),
            (["get_file", "get_tenant_blob"], True),
        ],
    )
    def test_it_is_on_only_when_an_exposed_route_declares_path(
        self,
        monkeypatch: pytest.MonkeyPatch,
        operations: list[str],
        expected: bool | None,
    ) -> None:
        seen: list[dict[str, Any]] = []

        class Recording(OpenAPIProvider):
            """A provider that records its options."""

            def __init__(
                self,
                *args: Any,
                allow_path_slashes: bool | None = None,
                **kwargs: Any,
            ) -> None:
                seen.append({"allow_path_slashes": allow_path_slashes})
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(_routes, "OpenAPIProvider", Recording)
        add_fastapi_routes(FastMCP("recorded"), _app([]), operations=operations)
        assert seen == [{"allow_path_slashes": expected}]


class TestIncludedRouter:
    @staticmethod
    def _nested(hits: Hits) -> FastAPI:
        """Build an app whose routes arrive through two ``include_router``.

        Args:
            hits (Hits): Where every call is recorded.

        Returns:
            FastAPI: The app; the paths start with ``/api/v1/storage``.
        """
        app = FastAPI()
        register_exception_handlers(app, log_traceback=False)
        version = APIRouter(prefix="/v1")
        version.include_router(_storage_router(hits, prefix="/storage"))
        app.include_router(version, prefix="/api")
        return app

    async def test_a_route_of_an_included_router_answers(self) -> None:
        hits: Hits = []
        failed, text = await _call(
            self._nested(hits),
            ["get_file"],
            "get_file",
            {"name": "x"},
        )
        assert not failed, text
        assert hits == [("get_file", {"name": "x"})]

    async def test_its_path_parameter_receives_slashes(self) -> None:
        hits: Hits = []
        failed, text = await _call(
            self._nested(hits),
            ["get_blob"],
            "get_blob",
            {"key": "a/b"},
        )
        assert not failed, text
        assert hits == [("get_blob", {"key": "a/b"})]

    async def test_an_unselected_route_stays_out_of_reach(self) -> None:
        hits: Hits = []
        failed, _ = await _call(
            self._nested(hits),
            ["get_file", "get_blob"],
            "get_file",
            {"name": "x/secret"},
        )
        assert failed
        assert hits == []


class TestRootPath:
    """An app with ``root_path`` removes it from the path before routing.

    ``tenant="api"`` on ``/{tenant}/orders`` is then ``/orders``, another
    operation, and no slash is involved.
    """

    @staticmethod
    def _app(hits: Hits) -> FastAPI:
        """Build an app mounted at ``/api`` by a proxy.

        ``root_path`` is assigned rather than passed because FastAPI
        deprecated the constructor argument.

        Args:
            hits (Hits): Where every call is recorded.

        Returns:
            FastAPI: The app, with ``all_orders``, ``tenant_orders`` and
            ``get_any``.
        """
        app = FastAPI()
        app.root_path = "/api"
        register_exception_handlers(app, log_traceback=False)

        @app.get("/orders", operation_id="all_orders")
        async def all_orders() -> dict[str, str]:
            hits.append(("all_orders", {}))
            return {}

        @app.get("/{tenant}/orders", operation_id="tenant_orders")
        async def tenant_orders(tenant: str) -> dict[str, str]:
            hits.append(("tenant_orders", {"tenant": tenant}))
            return {"tenant": tenant}

        @app.get("/{key:path}", operation_id="get_any")
        async def get_any(key: str) -> dict[str, str]:
            hits.append(("get_any", {"key": key}))
            return {"key": key}

        return app

    @pytest.mark.parametrize(
        ("operation", "arguments"),
        [
            ("tenant_orders", {"tenant": "api"}),
            ("get_any", {"key": "api"}),
            ("get_any", {"key": "api/orders"}),
            ("get_any", {"key": "api/x"}),
        ],
    )
    async def test_a_path_the_app_would_shorten_is_refused(
        self,
        operation: str,
        arguments: dict[str, str],
    ) -> None:
        hits: Hits = []
        failed, text = await _call(
            self._app(hits),
            ["tenant_orders", "get_any"],
            operation,
            arguments,
        )
        assert failed
        assert hits == []
        assert "root_path" in text

    @pytest.mark.parametrize(
        ("operation", "arguments"),
        [
            ("tenant_orders", {"tenant": "acme"}),
            ("tenant_orders", {"tenant": "apis"}),
            ("get_any", {"key": "x/api/orders"}),
        ],
    )
    async def test_every_other_path_arrives_whole(
        self,
        operation: str,
        arguments: dict[str, str],
    ) -> None:
        hits: Hits = []
        failed, text = await _call(
            self._app(hits),
            ["tenant_orders", "get_any"],
            operation,
            arguments,
        )
        assert not failed, text
        assert hits == [(operation, arguments)]
