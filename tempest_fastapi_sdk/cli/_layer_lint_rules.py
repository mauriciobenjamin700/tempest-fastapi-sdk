"""Rule registry, constants and finding types of the layer linter."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

NO_BASE_SERVICE_MARKER: str = "# tempest: no-base-service"
"""Comment on a ``class`` line that exempts a service from ``SVC001``.

For a service that has no repository to hand to ``BaseService`` (a static
catalogue read from a file, a facade over an external API). It also
skips ``SVC003`` for that class, since its ``__init__`` is its own.
"""


ROUTER_BUILDS_MARKER: str = "# tempest: router-builds"
"""Comment on a call line that exempts that call from ``RTR001``.

For a construction that has to happen in the router module — an SDK
router factory that takes an instance at import time, say. The marker
names the exception; review reads why.
"""


ROUTE_DECORATORS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "trace", "api_route"}
)
"""Attribute names that make ``@<router>.<name>(...)`` a route (``RTR002``)."""


CONSTRUCTED_SUFFIXES: tuple[str, ...] = ("Controller", "Service")
"""Class-name suffixes ``RTR001`` reports when called in ``routers/``."""


BASE_REPOSITORY_METHODS: frozenset[str] = frozenset(
    {
        "add",
        "add_all",
        "add_audited",
        "add_or_return",
        "bulk_create_values",
        "bulk_update",
        "bulk_upsert",
        "changes_since",
        "commit",
        "count",
        "count_by",
        "cursor_paginate",
        "delete",
        "delete_audited",
        "delete_batch",
        "delete_many",
        "exists",
        "exists_excluding",
        "explain",
        "first",
        "flush",
        "full_text_condition",
        "full_text_search",
        "get",
        "get_by_id",
        "get_or_create",
        "get_or_none",
        "list",
        "map_to_model",
        "map_to_response",
        "map_to_schema",
        "paginate",
        "record_event",
        "resolve",
        "restore",
        "rollback",
        "save_with_outbox",
        "savepoint",
        "search",
        "search_condition",
        "snapshot",
        "soft_delete",
        "transaction",
        "update",
        "update_audited",
        "update_many",
        "update_returning",
    }
)
"""Public methods of :class:`tempest_fastapi_sdk.BaseRepository`.

Kept as a literal so the checker never imports SQLAlchemy;
``tests/cli/test_layer_lint.py`` compares it with the class, so a method
added to the base shows up as a failing test instead of a wrapper this
rule stops seeing.
"""


SOURCE_ROOTS: tuple[str, ...] = ("src", "app")
"""Directory names a project keeps its code under."""


SERVICES_DIR: str = "services"
"""Directory name whose modules the ``SVC*`` rules read."""


REPOSITORIES_DIR: str = "repositories"
"""Directory name whose modules the ``REPO*`` rules read."""


ENUM_NAME_SUFFIX: str = "Enum"
"""Suffix every ``BaseStrEnum`` subclass name ends in (``ENUM001``).

The same string :data:`tempest_fastapi_sdk.db.enums.ENUM_CLASS_SUFFIX`
strips before naming the database type; kept as a literal so the checker
never imports SQLAlchemy, and pinned to that constant by
``tests/cli/test_layer_lint.py``.
"""


ROUTERS_DIR: str = "routers"
"""Directory name whose modules the ``RTR*`` rules read."""


MODELS_DIR: str = "models"
"""Directory name whose classes ``RTR002`` treats as ORM models.

Also the module path segment that marks an import as a model
(``from src.db.models import ProductModel``).
"""


SCHEMAS_SEGMENT: str = "schemas"
"""Module path segment that marks an import as a schema, never a model."""


LAYER_DIRS: tuple[str, ...] = ("controllers", "services", "repositories", "models")
"""Layer directories whose modules hold one class under a context package.

Read by ``LAY001`` and ``LAY002``.
"""


CONTROLLERS_DIR: str = "controllers"
"""Directory name whose classes ``DI001`` and ``DI002`` read with services."""


SESSION_TYPE: str = "AsyncSession"
"""Annotation name ``DI001`` reports in a service or controller ``__init__``."""


SELF_ASSEMBLY_METHOD: str = "from_session"
"""Function name ``DI003`` reports."""


ROUTER_CLASS: str = "APIRouter"
"""FastAPI's router class, the one ``RTR005`` reports in ``routers/``.

``RTR003`` and ``RTR004`` count every router class instead —
:data:`~tempest_fastapi_sdk.cli.openapi_depends.ROUTER_CLASS_NAMES` plus
the project's own subclasses.
"""


ROUTE_DOC_KEYWORDS: tuple[str, ...] = ("summary", "description")
"""Route-decorator keywords ``RTR006`` reports: the required keys of ``EndpointDoc``.

The optional keys (``deprecated``, ``operation_id``, ``response_description``,
``tags``, ``include_in_schema``) are not reported: a route that does not spread
an ``EndpointDoc`` may keep them in the decorator.
"""


API_PREFIX: str = "/api"
"""The prefix only :data:`API_ROUTER_BUILDER` may set (``RTR004``)."""


API_ROUTER_BUILDER: str = "build_api_router"
"""The function that mounts every domain router under :data:`API_PREFIX`."""


TEST_DOCSTRING_MARKERS: tuple[str, ...] = ("Cenário:", "Esperado:")
"""Labels every test docstring carries (``TST001``)."""


CHECKING_CONTEXTS: frozenset[str] = frozenset({"raises", "warns", "deprecated_call"})
"""``with`` callees that count as a test's check (``TST002``)."""


BROAD_EXCEPTIONS: frozenset[str] = frozenset({"Exception", "BaseException"})
"""Exception names ``pytest.raises`` must not be given (``TST003``)."""


NONDETERMINISTIC_CALLS: frozenset[str] = frozenset(
    {
        "choice",
        "choices",
        "randint",
        "random",
        "randrange",
        "sample",
        "time",
        "token_bytes",
        "token_hex",
        "token_urlsafe",
        "uniform",
        "urandom",
    }
)
"""Callees whose value pytest prints into the test id (``TST004``).

They return ``str`` / ``bytes`` / numbers, which pytest renders as the id
itself, so two pytest-xdist workers collect different tests. Measured
with ``pytest -n 2``: ``random.randint()``, ``time.time()``,
``secrets.token_hex()`` and ``os.urandom()`` all abort the run with
"Different tests were collected".
"""


NONDETERMINISTIC_MODULES: frozenset[str] = frozenset(
    {"numpy.random", "os", "random", "secrets", "time"}
)
"""Modules a :data:`NONDETERMINISTIC_CALLS` name must come from (``TST004``).

``datetime.time(hour=1)`` is a fixed value under the name of
``time.time()``, so the callee is resolved through the imports of the test
module before it is reported.
"""


NONDETERMINISTIC_OBJECTS: frozenset[str] = frozenset(
    {"now", "today", "utcnow", "uuid1", "uuid4"}
)
"""Callees that return an object pytest ids by position (``v0``, ``v1``).

A bare ``uuid4()`` or ``datetime.now()`` value collects the same ids on
every worker (measured), so ``TST004`` reports them only once they reach
the id: under ``ids=`` / ``id=``, or wrapped (``str(uuid4())``,
``uuid4().hex``, ``f"{uuid4()}"``), each of which aborted ``pytest -n 2``.
"""


PARAMETRIZE_CONTAINERS: tuple[type[ast.AST], ...] = (
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.Starred,
)
"""Parents that keep a value an object for pytest's id (``TST004``)."""


TESTS_DIR: str = "tests"
"""The suite directory, beside the source root, that ``STR*`` also reads."""


API_PACKAGE: str = "api"
"""Package that holds the routers and their providers (``src/api``)."""


DB_PACKAGE: str = "db"
"""Package that may re-export the repositories (``from src.db import ...``)."""


SKIPPED_LAYERS: dict[str, frozenset[str]] = {
    ROUTERS_DIR: frozenset({REPOSITORIES_DIR}),
    CONTROLLERS_DIR: frozenset({REPOSITORIES_DIR}),
    SERVICES_DIR: frozenset({CONTROLLERS_DIR, API_PACKAGE, ROUTERS_DIR}),
}
"""Per layer, the layers ``LAY004`` does not let it import."""


RAISING_LOOKUPS: frozenset[str] = frozenset({"get", "get_by_id"})
"""``BaseRepository`` lookups that raise instead of returning ``None``."""


LOOPED_LOOKUPS: frozenset[str] = frozenset(
    {"count", "exists", "first", "get", "get_by_id", "get_or_none", "list"}
)
"""``BaseRepository`` reads that ``REPO005`` does not want in a loop."""


BATCH_WORDS: tuple[str, ...] = ("batch", "chunk")
"""What names a loop that already reads in groups (``REPO005``)."""


REPOSITORY_ALIASES: tuple[str, ...] = ("repository", "repo")
"""What the name of a variable holding a repository ends in (``REPO003``)."""


NULLABLE_NAMES: frozenset[str] = frozenset({"Any", "Optional"})
"""Names that let an annotation admit ``None`` without writing it."""


PAGE_COUNT_KEY: str = "pages"
"""Field of the page envelope that ``REPO004`` looks for."""


PAGE_TOTAL_KEY: str = "total"
"""Field that, with one of :data:`PAGE_POSITION_KEYS`, makes the envelope."""


PAGE_POSITION_KEYS: frozenset[str] = frozenset({"page", "page_size"})
"""Fields that say which page it is. A document has ``pages`` and ``size``."""


PAGE_DIVISIONS: frozenset[str] = frozenset({"ceil", "divmod"})
"""Functions that, like ``/`` and ``//``, tell a page count is computed."""


PAGE_QUERY_METHODS: frozenset[str] = frozenset({"limit", "order_by", "select"})
"""What the chain of an ``.offset(...)`` has when it pages a SQL query."""


QUERY_TYPE: str = "Select"
"""SQLAlchemy's class of a query, as an annotation names it."""


HTTP_EXCEPTION: str = "HTTPException"
"""The class ``SEC001`` does not let a project build."""


HTTP_EXCEPTION_PACKAGES: frozenset[str] = frozenset({"fastapi", "starlette"})
"""Packages :data:`HTTP_EXCEPTION` is imported from."""


EXCEPTION_HANDLER_DECORATOR: str = "exception_handler"
"""``FastAPI`` method that registers an exception handler."""


EXCEPTION_SUFFIXES: tuple[str, ...] = ("Exception", "Error")
"""What the name of an exception class ends in."""


DATABASE_ERRORS: frozenset[str] = frozenset(
    {
        "SQLAlchemyError",
        "StatementError",
        "DBAPIError",
        "DatabaseError",
        "DataError",
        "IntegrityError",
        "InterfaceError",
        "InternalError",
        "OperationalError",
        "ProgrammingError",
    }
)
"""``sqlalchemy.exc`` classes whose text carries the SQL (``SEC002``)."""


DETAIL_ARGUMENTS: frozenset[str] = frozenset({"detail", "details", "message"})
"""Exception arguments the error envelope sends to the client."""


LEAKY_ATTRIBUTES: frozenset[str] = frozenset({"args", "orig", "params", "statement"})
"""Exception attributes that hold its text, or the query behind it."""


TEXT_CALLS: frozenset[str] = frozenset({"format", "repr", "str"})
"""Calls that turn an exception into its text, ``"{}".format(exc)`` included."""


LOOKUP_METHODS: frozenset[str] = frozenset({"get", "pop"})
"""Mapping methods whose first argument is a key, not part of the answer."""


RESPONSE_CLASSES: frozenset[str] = frozenset(
    {
        "HTMLResponse",
        "JSONResponse",
        "ORJSONResponse",
        "PlainTextResponse",
        "Response",
        "UJSONResponse",
    }
)
"""Response classes whose content reaches the client whatever its keys."""


RESPONSE_ARGUMENTS: frozenset[str] = frozenset({"content", "headers"})
"""Keyword arguments of :data:`RESPONSE_CLASSES` the client receives."""


CONFIG_NAMES: frozenset[str] = frozenset({"config", "settings"})
"""Names of the settings object ``TST005`` does not let a mock replace."""


PATCH_SUBSTITUTES: frozenset[str] = frozenset(
    {"new", "new_callable", "spec", "spec_set", "autospec"}
)
"""``patch`` arguments that keep a wrong attribute from passing."""


REPOSITORY_SUFFIX: str = "Repository"
"""Name suffix ``REPO002`` treats as a repository class."""


STR_ENUM_BASE: str = "BaseStrEnum"
"""The SDK base class whose subclasses ``ENUM001`` reads."""


LAYER_MODULE_NAMES: frozenset[str] = frozenset({"logger", "__all__"})
"""Names a layer module may bind besides its class (``LAY005``)."""


LAYER_MODULE_FACTORIES: frozenset[str] = frozenset(
    {"ParamSpec", "Table", "TypeVar", "TypeVarTuple"}
)
"""Calls whose result ``LAY005`` leaves in a layer module.

A ``TypeVar`` belongs to the generic class beside it, and an association
``Table`` is part of the mapping. Neither is a constant.
"""


LAYER_CLASS_SUFFIXES: dict[str, str] = {
    "controllers": "Controller",
    "services": "Service",
    "repositories": "Repository",
    "models": "Model",
}
"""The class-name suffix every class in a layer directory ends in (``LAY001``).

A module in ``controllers/`` holds a ``*Controller``, in ``services/`` a
``*Service``, in ``repositories/`` a ``*Repository`` and in ``models/`` a
``*Model``.
"""


LAYER_FILE_SUFFIXES: dict[str, str] = {
    "controllers": "_controller",
    "services": "_service",
    "repositories": "_repository",
    "models": "_model",
}
"""The file-name suffix ``LAY003`` reports in each layer directory.

The directory already says the layer, so ``services/orders/checkout.py``
holds ``CheckoutService``; ``checkout_service.py`` repeats it. The class
keeps its suffix — it is the name every caller reads.
"""


MAX_MODULE_LINES: int = 1000
"""The most lines a source or test module may have before ``SIZE001``."""


PACKAGE_INIT: str = "__init__.py"
"""File name of a package module, the only one ``INIT001`` reads."""


EXPORT_LIST: str = "__all__"
"""Module-level name an ``__init__.py`` may bind besides its imports."""


SKIPPED_DIRS: frozenset[str] = frozenset(
    {"tests", "node_modules", "__pycache__", "site-packages"}
)
"""Directory names never descended into, besides any starting with ``.``."""


Severity = Literal["error", "warning"]
"""How a finding counts: an ``error`` fails the run, a ``warning`` does not."""


@dataclass(frozen=True)
class LayerRule:
    """One rule the checker knows, with the severity it reports at.

    Attributes:
        code (str): The rule code (``SVC001``, ``EXC002``, ...).
        severity (Severity): ``error`` or ``warning``.
        summary (str): One line on what the rule reports.
    """

    code: str
    severity: Severity
    summary: str


RULES: dict[str, LayerRule] = {
    rule.code: rule
    for rule in (
        LayerRule("SVC001", "error", "public class in services/ without BaseService"),
        LayerRule("SVC002", "error", "second public class or a function in services/"),
        LayerRule("SVC003", "error", "service __init__ only storing the repository"),
        LayerRule("REPO001", "error", "repository method that only wraps the base"),
        LayerRule("ENUM001", "error", "BaseStrEnum subclass not named *Enum"),
        LayerRule("RTR001", "error", "controller or service built inside routers/"),
        LayerRule("RTR002", "error", "route that returns an ORM model"),
        LayerRule("MIG001", "error", "Alembic tree with more than one head"),
        LayerRule("MIG002", "error", "Alembic revision that cannot be reached"),
        LayerRule("MIG003", "error", "create_all or drop_all inside a migration"),
        LayerRule(
            "LAY001",
            "warning",
            "extra class, non-layer class, function or statement in a layer module",
        ),
        LayerRule("LAY002", "warning", "layer module outside a context package"),
        LayerRule("LAY003", "warning", "layer module named after its layer"),
        LayerRule("LAY004", "warning", "import that skips a layer"),
        LayerRule("LAY005", "warning", "module constant in a layer module"),
        LayerRule("REPO002", "warning", "repository importing another repository"),
        LayerRule("REPO003", "warning", "None test on a lookup that raises"),
        LayerRule("REPO004", "warning", "pagination written by hand"),
        LayerRule("REPO005", "warning", "one query per item of a loop"),
        LayerRule("DI001", "warning", "AsyncSession in a service or controller"),
        LayerRule("DI002", "warning", "collaborator of the same layer injected"),
        LayerRule("DI003", "warning", "from_session self-assembly"),
        LayerRule("STR001", "warning", "function defined inside a function"),
        LayerRule("STR002", "warning", "private module-level function"),
        LayerRule("IMP001", "warning", "absolute import of a neighbour in __init__"),
        LayerRule("IMP002", "warning", "submodule import of a re-exported name"),
        LayerRule("INIT001", "warning", "__init__.py doing more than re-exporting"),
        LayerRule("SIZE001", "warning", f"module longer than {MAX_MODULE_LINES} lines"),
        LayerRule("RTR003", "warning", "more than one APIRouter in a module"),
        LayerRule("RTR004", "warning", "/api prefix outside build_api_router"),
        LayerRule(
            "RTR005",
            "warning",
            "fastapi.APIRouter outside build_api_router and pure aggregators",
        ),
        LayerRule("RTR006", "warning", "summary=/description= in a route decorator"),
        LayerRule("SEC001", "warning", "raw HTTPException"),
        LayerRule("SEC002", "warning", "database error text in a response"),
        LayerRule("SEC003", "warning", "caught exception text in a response"),
        LayerRule(
            "TST001",
            "warning",
            "test docstring first paragraph not a single Cenário/Esperado pair",
        ),
        LayerRule("TST002", "warning", "test that checks nothing"),
        LayerRule("TST003", "warning", "pytest.raises(Exception)"),
        LayerRule("TST004", "warning", "non-deterministic parametrize value"),
        LayerRule("TST005", "warning", "settings replaced by a bare mock"),
        LayerRule("EXC001", "error", "declared exception the checker cannot use"),
        LayerRule("EXC002", "warning", "declared exception that matches no finding"),
    )
}
"""Every rule code, with its severity. ``--rule`` only accepts these."""


EXCEPTIONS_PATH: str = "tests/architecture_exceptions.py"
"""Where a project declares its exceptions, relative to the project root.

Looked up under the check target and, when the target is the source root
(``tempest lint-layers src``), under its parent.
"""


EXCEPTIONS_NAME: str = "ARCHITECTURE_EXCEPTIONS"
"""Name of the module-level dict in :data:`EXCEPTIONS_PATH`."""


SUBJECT_SEPARATOR: str = "::"
"""Separates the path from the subject in an exception key."""


STRICT_CONFIG_KEY: str = "layers_strict"
"""``[tool.tempest]`` key that makes warnings fail ``tempest check``."""


@dataclass(frozen=True)
class LayerFinding:
    """One rule violation at one place in the source.

    Attributes:
        path (Path): The file the violation is in.
        line (int): The 1-based line of the offending definition.
        code (str): The rule code (``SVC001``, ``REPO001``, ...).
        message (str): What is wrong and what to change.
        subject (str | None): The name the finding is about (a class,
            ``Class.method``, a function), which an exception key can
            narrow to after ``::``. ``None`` when there is none.
    """

    path: Path
    line: int
    code: str
    message: str
    subject: str | None = None

    @property
    def severity(self) -> Severity:
        """Return the severity :data:`RULES` gives this finding's code.

        Returns:
            Severity: ``error`` for a code :data:`RULES` does not list.
        """
        rule = RULES.get(self.code)
        return rule.severity if rule is not None else "error"

    def render(self, relative_to: Path | None = None) -> str:
        """Format the finding as ``path:line: CODE message``.

        Args:
            relative_to (Path | None): Directory the path is shown
                relative to, when it lives under it. ``None`` keeps the
                path as stored.

        Returns:
            str: The one-line report.
        """
        shown = self.path
        if relative_to is not None:
            try:
                shown = self.path.resolve().relative_to(relative_to.resolve())
            except ValueError:
                shown = self.path
        tag = " (warning)" if self.severity == "warning" else ""
        return f"{shown}:{self.line}: {self.code}{tag} {self.message}"


@dataclass(frozen=True)
class DeclaredException:
    """One entry of the project's :data:`EXCEPTIONS_NAME` dict.

    Attributes:
        key (str): The key as written.
        code (str): The rule code it excuses.
        path (str): The file, POSIX, relative to the project root.
        subject (str | None): The finding subject it narrows to, or
            ``None`` for every finding of ``code`` in ``path``.
        reason (str): Why the exception stands.
        line (int): The key's line in the exceptions file.
    """

    key: str
    code: str
    path: str
    subject: str | None
    reason: str
    line: int

    def matches(self, finding: LayerFinding, relative: str) -> bool:
        """Tell whether this entry excuses a finding.

        Args:
            finding (LayerFinding): The finding.
            relative (str): The finding's path relative to the project
                root, POSIX.

        Returns:
            bool: True when code and path match and the subject, if the
            entry names one, is the finding's.
        """
        return (
            finding.code == self.code
            and relative == self.path
            and (self.subject is None or self.subject == finding.subject)
        )


@dataclass(frozen=True)
class _ParsedModule:
    """A parsed source file and the lines its markers are read from.

    Attributes:
        path (Path): The file.
        tree (ast.Module): Its syntax tree.
        lines (list[str]): Its source, one entry per line.
    """

    path: Path
    tree: ast.Module
    lines: list[str]
