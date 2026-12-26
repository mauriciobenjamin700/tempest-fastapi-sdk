"""Guard: no SDK route reads a credential from the query string in clear.

``redact_request_url`` hid the OAuth ``code`` / ``state`` pair while the SSE
router of the same package read its ticket from ``?ticket=``, so the access log
kept a credential that opens another user's stream (#1244). Nothing connected
"this route reads a query parameter" to "this name is masked".

The guard lists every query parameter the package reads — a route handler or
dependency argument declared with ``Query(...)``, a scalar argument of a
decorated route handler that is not a path segment, and
``request.query_params.get(...)`` — and requires each one to be **either**
masked by ``redact_request_url`` **or** named in :data:`HARMLESS`. A new
parameter in neither fails, which forces the question at review time.

A name computed at run time (``query_params.get(ticket_param)``) cannot be
checked by its value, so the module that reads it must call
``register_credential_query_keys`` with the same expression, or have the
expression in :data:`HARMLESS`.

Blind spots: ``HARMLESS`` is a judgment, and a credential listed there by
mistake passes; a value read from ``scope["query_string"]`` by hand; a query
parameter declared as a Pydantic model or through ``Annotated`` aliases; a
credential the application puts in the URL of its own routes.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tempest_fastapi_sdk.core import (
    CREDENTIAL_QUERY_KEYS,
    RedactionPolicy,
    redact_request_url,
    register_credential_query_keys,
)

KEPT_IN_LOGS: frozenset[str] = frozenset({"code", "state"})
"""Credential names the default log policy leaves alone: a log line often
quotes a URL whose ``code`` is an error code."""

PACKAGE: Path = Path(__file__).resolve().parent.parent / "tempest_fastapi_sdk"

ROUTE_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options"}
    | {"api_route", "route", "websocket"}
)
"""Decorator attributes that mount a function as a route."""

SCALARS: frozenset[str] = frozenset(
    {"str", "int", "float", "bool", "UUID", "Literal", "date", "datetime"}
)
"""Annotations FastAPI reads from the query string when the name is not in
the path."""

NOT_QUERY_MARKERS: tuple[str, ...] = (
    "Depends(",
    "Header(",
    "Cookie(",
    "Body(",
    "File(",
    "Form(",
    "Path(",
)
"""Parameter markers that take the value from elsewhere."""

HARMLESS: frozenset[str] = frozenset(
    {
        "amount_cents",
        "delete_backups",
        "dir",
        "download",
        "encoding",
        "end",
        "error",
        "exp",
        "expires",
        "filters",
        "flash",
        "flash_cat",
        "format",
        "include_archived",
        "key",
        "language",
        "lens",
        "limit",
        "max_latitude",
        "max_longitude",
        "min_latitude",
        "min_longitude",
        "minutes",
        "missing_ok",
        "next",
        "page",
        "page_size",
        "path",
        "prefix",
        "probe",
        "q",
        "share_history",
        "sort",
        "source",
        "start",
        "status",
        "type",
        "unread",
        "user_id",
        "with_receipts",
        "=LOCALE_QUERY_PARAM",
        "=MERCADO_PAGO_DATA_ID_QUERY",
        "=_VERSION_PARAM",
        "=f'filter_{field}'",
        "=f'filter_{field}_from'",
        "=f'filter_{field}_to'",
        "api/error_locale.py=query_param",
    }
)
"""Query parameters that carry no credential.

A plain entry is a parameter name. ``=<expression>`` is a name computed at
run time, by its source text; prefixed with a module path it holds for that
module only, because ``query_param`` is a locale in ``error_locale`` and an
access token in ``dependencies/auth``. ``filters`` is an argument, not a
parameter: the ``SyncFilterSchema`` of ``sync/router``, whose fields are
``since``, ``cursor``, ``limit`` and ``include_deleted``.
"""


def _is_query_argument(
    argument: ast.arg, default: ast.expr | None, *, routed: bool, path: str
) -> bool:
    """Tell whether FastAPI fills ``argument`` from the query string.

    Args:
        argument (ast.arg): The function argument.
        default (ast.expr | None): Its default value.
        routed (bool): Whether the function is decorated as a route.
        path (str): Source text of the route paths, to tell path segments.

    Returns:
        bool: ``True`` for a ``Query(...)`` argument and for a scalar one of
        a route that is not a path segment.
    """
    annotation = ast.unparse(argument.annotation) if argument.annotation else ""
    source = f"{annotation} {ast.unparse(default) if default is not None else ''}"
    if "Query(" in source:
        return True
    if not routed or any(marker in source for marker in NOT_QUERY_MARKERS):
        return False
    segments = (f"{{{argument.arg}}}", f"{{{argument.arg}:")
    if any(segment in path for segment in segments):
        return False
    return annotation.split("[")[0].split(" ")[0] in SCALARS


def query_reads(source: str) -> set[str]:
    """List the query parameters a module reads.

    Args:
        source (str): The module's source.

    Returns:
        set[str]: Parameter names, and ``=<expression>`` for a name that is
        only known at run time.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "getlist"}
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "query_params"
        ):
            key = node.args[0]
            literal = isinstance(key, ast.Constant)
            found.add(str(key.value) if literal else f"={ast.unparse(key)}")
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        routes = [
            ast.unparse(decorator)
            for decorator in node.decorator_list
            if isinstance(decorator, ast.Call)
            and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr in ROUTE_METHODS
        ]
        path = " ".join(routes).replace("{{", "{").replace("}}", "}")
        positional = [*node.args.posonlyargs, *node.args.args]
        padding = [None] * (len(positional) - len(node.args.defaults))
        pairs = [
            *zip(positional, [*padding, *node.args.defaults], strict=True),
            *zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True),
        ]
        found.update(
            argument.arg
            for argument, default in pairs
            if _is_query_argument(argument, default, routed=bool(routes), path=path)
        )
    return found


def registered_expressions(source: str) -> set[str]:
    """List what a module passes to ``register_credential_query_keys``.

    Args:
        source (str): The module's source.

    Returns:
        set[str]: Literal names, and ``=<expression>`` for the others.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "register_credential_query_keys"
        ):
            for key in node.args:
                literal = isinstance(key, ast.Constant)
                found.add(str(key.value) if literal else f"={ast.unparse(key)}")
    return found


def unmasked(source: str, module: str) -> list[str]:
    """List the query parameters of a module nobody classified.

    Args:
        source (str): The module's source.
        module (str): Its path under the package, for scoped entries.

    Returns:
        list[str]: One message per parameter that is not masked by default,
        not registered by the module and not in :data:`HARMLESS`.
    """
    registered = registered_expressions(source)
    problems: list[str] = []
    for name in sorted(query_reads(source)):
        if name in registered or name in HARMLESS or f"{module}{name}" in HARMLESS:
            continue
        computed = name.startswith("=")
        if not computed and "SECRET" not in redact_request_url(f"{name}=SECRET"):
            continue
        problems.append(
            f"{module}: query parameter {name.lstrip('=')!r} is neither masked nor "
            "declared harmless; register it with register_credential_query_keys() "
            "or add it to HARMLESS"
        )
    return problems


@pytest.fixture(autouse=True)
def _defaults_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Judge names by the default list, not by what another test registered.

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the replacement.
    """
    monkeypatch.setattr(
        "tempest_common.redaction.url_redaction._registered_keys", set()
    )


def _modules() -> dict[str, str]:
    """Read every module of the package.

    Returns:
        dict[str, str]: Path under the package to source.
    """
    return {
        path.relative_to(PACKAGE).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(PACKAGE.rglob("*.py"))
    }


class TestPackage:
    def test_every_query_parameter_is_masked_or_harmless(self) -> None:
        problems = [
            problem
            for module, source in _modules().items()
            for problem in unmasked(source, module)
        ]
        assert problems == []

    def test_no_harmless_entry_is_stale(self) -> None:
        read = {
            entry
            for module, source in _modules().items()
            for name in query_reads(source)
            for entry in (name, f"{module}{name}")
        }
        assert HARMLESS - read == set()

    def test_the_known_credentials_are_seen(self) -> None:
        modules = _modules()
        assert "=ticket_param" in query_reads(modules["sse/router.py"])
        assert "token" in query_reads(modules["websockets/router.py"])
        assert "password" in query_reads(modules["hostbridge/router.py"])
        assert "=query_param" in query_reads(modules["api/dependencies/auth.py"])
        assert {"code", "state"} <= query_reads(modules["auth/_routes_oauth.py"])


class TestLogPolicy:
    """The default log filter hides what a route takes as a credential (#1287)."""

    @pytest.mark.parametrize("name", sorted({*CREDENTIAL_QUERY_KEYS} - KEPT_IN_LOGS))
    def test_a_default_credential_is_hidden_in_a_log_line(self, name: str) -> None:
        line = RedactionPolicy().redact_text(f"GET /x?a=1&{name}=SEGREDO failed")
        assert line == f"GET /x?a=1&{name}=[REDACTED] failed"

    def test_a_registered_name_is_hidden_in_a_log_line(self) -> None:
        register_credential_query_keys("passe")
        line = RedactionPolicy().redact_text("GET /x?passe=SEGREDO failed")
        assert line == "GET /x?passe=[REDACTED] failed"


class TestGuardFires:
    @pytest.mark.parametrize(
        ("source", "name"),
        [
            (
                "ticket = request.query_params.get(ticket_param)",
                "ticket_param",
            ),
            ("value = request.query_params.get('api_key')", "api_key"),
            (
                "async def dep(pin: str = Query(default='')) -> None: ...",
                "pin",
            ),
            (
                "@router.get('/files/pdf')\n"
                "async def pdf(password: str | None = None) -> None: ...",
                "password",
            ),
            (
                "@router.websocket('/ws')\n"
                "async def ws(ws: WebSocket, grant: str) -> None: ...",
                "grant",
            ),
        ],
    )
    def test_an_unclassified_parameter_fails(self, source: str, name: str) -> None:
        [problem] = unmasked(source, "x.py")
        assert repr(name) in problem

    @pytest.mark.parametrize(
        "source",
        [
            "register_credential_query_keys(ticket_param)\n"
            "ticket = request.query_params.get(ticket_param)",
            "@router.get('/r/{token_id}')\n"
            "async def r(token_id: str, page: int = 1) -> None: ...",
            "@router.get('/x')\n"
            "async def x(key_id: str = Header(), db: str = Depends(f)) -> None: ...",
        ],
    )
    def test_registered_path_and_header_values_pass(self, source: str) -> None:
        assert unmasked(source, "x.py") == []

    @pytest.mark.parametrize("name", CREDENTIAL_QUERY_KEYS)
    def test_a_default_credential_passes(self, name: str) -> None:
        source = f"value = request.query_params.get({name!r})"
        assert unmasked(source, "x.py") == []
