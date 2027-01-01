"""Static rules for the ``services`` / ``repositories`` / ``routers`` layers.

The ``CLAUDE.md`` that ``tempest new`` writes lists how a service and a
repository are shaped: every service subclasses :class:`BaseService`, a
service module holds one public class and no module-level helper, a
service does not re-declare the ``__init__`` the base already has, and a
repository does not wrap a :class:`BaseRepository` method under another
name. Prose is not a gate — a service built without any of that passed
``tempest check`` clean (#520) — so this module is the gate.

It parses the project with :mod:`ast` and never imports it: the rules
only need the shape of the code, and a project whose imports are broken
should still get the report. Each finding prints as one line,
``path:line: CODE message``, where the message says what to change.

The rules:

* ``SVC001`` — a public class in ``services/`` does not inherit
  ``BaseService``. A base counts when it is ``BaseService`` itself, a
  ``*Service`` class imported from ``tempest_fastapi_sdk`` (the SDK's own
  services, such as ``UserAuthService``), or another class in the
  project's ``services/`` that passes this rule. A service with no
  repository at all — a static catalogue read from a file — opts out with
  the :data:`NO_BASE_SERVICE_MARKER` comment on its ``class`` line.
* ``SVC002`` — a module in ``services/`` defines more than one public
  class, or any module-level function. One finding per extra class and
  per function.
* ``SVC003`` — a service ``__init__`` whose body only calls
  ``super().__init__`` with its own parameters and/or stores
  ``self.repository = <parameter>``.
* ``REPO001`` — a repository method whose body only returns a call to a
  :class:`BaseRepository` method on ``self``. A method that overrides a
  base name (``delete`` forwarding to ``soft_delete``) is a policy, not a
  wrapper, and is left alone.
* ``ENUM001`` — a public class anywhere in the source root that inherits
  ``BaseStrEnum`` (directly, or through a project class that does) and
  whose name does not end in ``Enum`` (#518). Renaming is free on the
  database side: ``enum_type_name`` drops one trailing ``Enum``, so
  ``OrderStatus`` and ``OrderStatusEnum`` both map to
  ``order_status_enum``.
* ``RTR001`` — a module in ``routers/`` calls a ``*Controller`` or
  ``*Service`` class (a name that starts upper case and ends in one of
  those suffixes), anywhere in the module: in a route body, in a helper
  provider, at module level. The controller comes from a provider in
  ``api/dependencies/controllers.py`` and reaches the route through
  ``Depends``; a call that genuinely has to stay opts out with the
  :data:`ROUTER_BUILDS_MARKER` comment on its line.
* ``RTR002`` — a route function in ``routers/`` (decorated with
  ``@<router>.get`` / ``post`` / ``put`` / ``patch`` / ``delete`` /
  ``head`` / ``options`` / ``trace`` / ``api_route``) whose return
  annotation or ``response_model=`` names an ORM model, at any depth of a
  subscript or union (``list[ProductModel]``, ``ProductModel | None``).
  A name is an ORM model when it is imported from a module with a
  ``models`` segment in its dotted path (``src.db.models``,
  ``..models.product``), or when it is a class defined in a ``models/``
  directory of the project and not imported from a ``schemas`` module.
  There is no opt-out: the fix — return the response schema the
  repository maps to — has one shape.
* ``LAY001`` (warning) — a module of a layer directory
  (:data:`LAYER_DIRS`: ``controllers/``, ``services/``,
  ``repositories/``, ``models/``) that defines a second class, a class
  whose name does not end with the layer suffix
  (:data:`LAYER_CLASS_SUFFIXES`, private classes included), a
  module-level function, or an unexpected top-level statement (anything
  other than the module docstring, imports, ``if TYPE_CHECKING:``, the
  layer class, ``logger``, ``__all__`` and the assignments covered by
  ``LAY005``). In ``services/``, extra public classes and functions are
  left to ``SVC002``, while non-``*Service`` classes (including private
  ones) and unexpected top-level statements are reported here.
* ``LAY002`` (warning) — a module directly under a layer directory
  instead of under a context subpackage: ``services/order.py`` belongs in
  ``services/<context>/order.py``. Any context name is accepted;
  ``__init__.py`` is exempt.
* ``LAY003`` (warning) — a module of a layer directory whose name repeats
  the layer (:data:`LAYER_FILE_SUFFIXES`): ``services/orders/
  checkout_service.py`` belongs in ``services/orders/checkout.py``, which
  still defines ``CheckoutService``. Same for ``_controller``,
  ``_repository`` and ``_model``.
* ``LAY004`` (warning) — an import that skips a layer
  (:data:`SKIPPED_LAYERS`): ``routers/`` or ``controllers/`` importing from
  ``repositories/`` (or a ``*Repository`` re-exported by ``src.db``), and
  ``services/`` importing from ``controllers/`` or ``api/``. Only the
  project's own packages count, and a model imported to annotate a type is
  not a layer. ``controllers/`` and ``routers/`` are one at the source root
  or next to another layer: ``src/hardware/controllers/`` commands motors.
  The providers in ``api/dependencies/`` are not in ``routers/``: composing
  the layers is their job.
* ``LAY005`` (warning) — a module of a layer directory that binds a name
  to a value: a constant, a message, a type alias. The class, ``logger``,
  ``__all__`` and the docstring stay; the constant goes to
  ``core/constants/``, where a test and another module read it without
  importing the layer. A ``TypeVar`` and an association ``Table``
  (:data:`LAYER_MODULE_FACTORIES`) pass.
* ``REPO002`` (warning) — a module in ``repositories/`` imports a
  ``*Repository`` name from another repository module (an absolute import
  whose path has a ``repositories`` segment, or a relative import), uses a
  plain ``import <...>.repositories...``, or imports a module from a
  ``repositories`` package (``from app.db.repositories import orders``).
  Imports of models or schemas from a repository module stay clean. A
  repository that needs another table's rows joins in its own query; the
  orchestration between two repositories belongs to a service. A name the
  module only uses as a base class (a project base repository) is
  intentionally allowed so shared bases keep working.
* ``REPO003`` (warning) — the result of ``await <repository>.get(...)`` or
  ``get_by_id(...)`` tested against ``None`` (or for truth). Both raise when
  there is no row, so the branch is dead, and a test whose mock returns
  ``None`` still walks through it. ``get_or_none`` is the lookup that
  returns ``None``. The class of a repository comes from an annotation, from
  what it is built from, or from its name (``order_repository``,
  ``user_repo``); one that overrides the lookup to return ``None``, or that
  does not descend from the SDK's, is left alone. A name
  that also holds another value (``row = None`` before a ``try``) is left
  alone. ``REPO003``, ``REPO004`` and ``REPO005`` only run on a project that imports a
  ``*Repository`` from ``tempest_fastapi_sdk``: they describe that base.
* ``REPO004`` (warning) — pagination written by hand: an ``.offset(...)``
  in a chain with ``select``, ``limit`` or ``order_by``, or an envelope (a
  call or a dict with ``pages``, ``total`` and ``page`` or ``page_size``)
  whose ``pages`` is computed. Copying the count of another envelope
  (``pages=page.pages``), the literal of an empty page, a total read from
  another API's answer and the ``len(...)`` of a list ranked in memory pass.
  An ``offset`` that does not build a page is a declared exception.
* ``REPO005`` (warning) — a read of a repository (``get``, ``get_by_id``,
  ``get_or_none``, ``first``, ``list``, ``exists``, ``count``) awaited inside
  a ``for`` or a comprehension, with an argument the loop changes: one query
  per item. A loop over batches, a retry that reads the same row, a ``while``
  and writes pass. A loop that calls another service is not seen.
* ``DI001`` (warning) — the ``__init__`` of a class in ``services/`` or
  ``controllers/`` takes a parameter annotated with ``AsyncSession``. The
  session reaches the repository; the service receives the repository.
* ``DI002`` (warning) — the ``__init__`` of a class in ``services/``
  takes a ``*Service`` parameter, or one in ``controllers/`` takes a
  ``*Controller``. Combining two services is a controller's job; a real
  case (two services sharing one transaction) is a declared exception.
* ``DI003`` (warning) — a function or method named ``from_session``
  anywhere in the source root. A class that assembles itself hides its
  graph; assembly lives in the request providers
  (``api/dependencies/``) and, outside a request, in one composition
  root of ``build_*`` functions.
* ``STR001`` (warning) — a function defined inside another function, in
  the source root and in ``tests/``. A callback that needs state becomes
  a callable object (a class with ``__call__``); one that needs an
  argument bound goes through :func:`functools.partial`.
* ``STR002`` (warning) — a module-level function whose name starts with a
  single ``_``, in the source root and in ``tests/``. A helper with no
  home: a method of the class that uses it, a public function in
  ``utils/``, or, in the suite, a fixture.

* ``IMP001`` (warning) — an ``__init__.py`` that imports a module of its
  own package with an absolute import (``from src.services.order import
  OrderService`` inside ``src/services/__init__.py``). The package names
  its neighbours relatively: ``from .order import OrderService``.
* ``IMP002`` (warning) — outside an ``__init__.py``, an absolute import
  of a name from a submodule when an ancestor package already re-exports
  it (``from src.services.order.service import OrderService`` when
  ``src.services`` binds ``OrderService``). Re-exports are resolved
  through ``from .x import *`` too, down to the module that defines the
  name: a package above that binds another object under the same name is
  not a re-export. The suggested package is the top-most
  ancestor that binds the name and does not contain the importing module,
  so a module never imports its own package's ``__init__``; an import
  that would close a cycle anyway is a declared exception.
* ``INIT001`` (warning) — a statement of an ``__init__.py`` (source and
  tests) that does more than re-export: a ``def``, a ``class``, a call
  (``RabbitBroker(url)``, ``router.include_router(...)``), a constant.
  What stays is a docstring, imports, the ``__all__`` binding, and an
  ``if`` / ``try`` holding only those (``if TYPE_CHECKING:``, an
  optional import). Router composition goes to ``router.py``, a factory
  to ``factory.py``, a seed run to ``runner.py``, each re-exported.
* ``SIZE001`` (warning) — a module of the source root or of ``tests/``
  longer than :data:`MAX_MODULE_LINES` lines, reported at the first line
  past the limit. There is no list of files the limit skips: a big
  service splits by responsibility, a big test file by theme, a big
  ``__init__.py`` into a subpackage per domain.

* ``RTR003`` (warning) — a module in ``routers/`` that builds more than
  one router; one finding per router after the first. A router is a call
  to ``APIRouter``, ``TempestAPIRouter`` or a class the project derives
  from them (:func:`~tempest_fastapi_sdk.cli.openapi_depends.router_classes`).
  One router per file keeps a domain's routes where its name says.
* ``RTR004`` (warning) — a ``prefix`` of ``/api`` (or under it) passed to
  a router construction or ``include_router(...)`` anywhere but inside a
  ``build_api_router`` function (``routers/api.py``). The ``/api`` prefix
  is set once; a domain router declares only its own prefix.
* ``RTR005`` (warning) — a module in ``routers/`` that builds a plain
  ``fastapi.APIRouter`` outside ``build_api_router`` and pure aggregators
  (routers that only call ``include_router(...)`` and register no routes
  of their own). ``@raises`` is only read by ``TempestAPIRouter``: on a
  plain ``APIRouter`` the tag is inert and the route's error responses are
  missing from the OpenAPI document. Pure aggregators stay plain
  ``APIRouter`` so the class does not change error responses and keeps
  FastAPI 0.168.5+'s ``_IncludedRouter`` match reuse
  (``type(self.original_router) is APIRouter``).
* ``RTR006`` (warning) — a route decorator in ``routers/`` passing
  ``summary=`` or ``description=``. The OpenAPI text of a route lives in
  an ``EndpointDoc`` constant (``tempest_fastapi_sdk.api.EndpointDoc``) of
  ``api/docs/<router>.py`` and is spread
  into the decorator (``**docs.CREATE_PRODUCT``), so a literal and a
  ``SUMMARY_*`` constant declared in the router are both reported.

* ``TST001`` (warning) — a test (``test*`` at module level, or a
  ``test*`` method of a ``Test*`` class, in a ``test_*.py`` /
  ``*_test.py`` file of ``tests/``) whose docstring does not start its
  first paragraph (after ``inspect.cleandoc``) with ``Cenário:`` and hold
  exactly one ``Cenário:`` line and one ``Esperado:`` line, with no blank
  line between them. Optional prose goes in later paragraphs.
* ``TST002`` (warning) — a test that checks nothing: no ``assert``, no
  ``with pytest.raises`` / ``warns`` / ``deprecated_call`` and no call to
  an ``assert*`` function or method (``mock.assert_awaited_once()``).
* ``TST003`` (warning) — ``pytest.raises(Exception)`` or
  ``BaseException``, alone or in a tuple: any bug passes it.
* ``TST004`` (warning) — a ``parametrize`` whose test id holds a value
  drawn at import: ``random.randint()``, ``time.time()``,
  ``secrets.token_hex()`` anywhere in the values, once the import shows it
  comes from :data:`NONDETERMINISTIC_MODULES` (``datetime.time(1)`` is a
  fixed value), or ``uuid4()`` /
  ``datetime.now()`` once they become text (``str(uuid4())``,
  ``uuid4().hex``, under ``ids=`` / ``id=``). Each pytest-xdist worker
  imports the module on its own, collects different ids, and the run
  aborts. A bare ``uuid4()`` value is ided by position and passes.
* ``TST005`` (warning) — ``patch("src.x.config")`` (or ``settings``, or
  ``patch.object(module, "config")``) with nothing to put in its place. The
  ``MagicMock`` answers any attribute, so the test keeps passing after the
  field leaves the settings. A second argument, ``new=``, ``new_callable=``,
  ``spec=``, ``spec_set=`` or ``autospec=`` passes. Read in every module of
  ``tests/``, fixtures included.
* ``SEC001`` (warning) — FastAPI's or Starlette's ``HTTPException`` built by
  the project, raised or not, as an attribute or under an alias: it answers
  without a stable ``code``. A subclass passes, and so does an exception
  handler (``@app.exception_handler(...)`` or the ``(request, exc)``
  signature).
* ``SEC002`` (warning) — an ``except`` of a database error
  (:data:`DATABASE_ERRORS`) whose response carries ``str(exc)``,
  ``repr(exc)``, ``f"{exc}"``, ``"%s" % exc``, ``"{}".format(exc)``,
  ``exc.args`` or ``exc.orig``, straight or through a local variable. The
  response is the positional, ``detail=``, ``message=`` and ``details=``
  arguments of an exception that descends from ``AppException`` or
  ``HTTPException``, minus the ones its ``__init__`` only logs; the content
  of a returned ``JSONResponse``; and the ``"detail"`` key of a ``return``.
  A text used as a key or in a condition is not part of it.
* ``SEC003`` (warning) — the same with any other caught exception, or the
  one an exception handler receives. An exception of the SDK, or one that
  descends from it in the project, passes: its text was written for the
  client. A domain exception of the project whose text is meant for the
  client is a declared exception.

* ``MIG001`` — the Alembic revision files end in more than one head: two
  branches each added a migration on top of the same revision, git merged
  them without a conflict, and ``upgrade head`` only fails in the deploy.
  The message lists the heads and the ``alembic merge`` that joins them.
* ``MIG002`` — a revision ``upgrade`` cannot reach: its ``down_revision``
  names a revision no file defines, two files share one id, or revisions
  follow each other in a circle.
* ``MIG003`` — a migration that uses ``create_all`` or ``drop_all`` of a
  ``MetaData``. It builds the tables of today's models, so on an empty
  database the migrations after it fail on a duplicate table. The revision
  files are found through ``alembic.ini`` or ``[tool.alembic]`` at the
  project root and read as text: no database, no ``DATABASE_URL``. A
  project without either has nothing to check. ``MIG*`` run alone in a
  suite with :func:`tempest_fastapi_sdk.testing.assert_migration_graph`.

``tests/`` is the project's suite: ``<target>/tests``, or the one beside
a source-root target (``tempest lint-layers src`` reads ``./tests``).

What the router rules cannot see, because they read syntax and never
import the project: a route with no return annotation and no
``response_model``; a model kept outside any ``models/`` directory and
imported from a module without that segment; the SDK's own abstract ORM
bases (``BaseUserModel``) used directly; a controller built through an
alias (``factory = ProductController; factory()``) or a class whose name
does not end in ``Controller`` / ``Service``. Where a permission guard
sits (``@requires`` on the route or on the controller method) is not a
rule: the ``authz`` recipe applies ``@requires`` to the route handler as
its first form, and ``requires`` documents route handlers, controller
and service methods alike, so flagging the route would contradict the
SDK's own documentation.

The opt-out is a comment, not a class attribute, because it is an
instruction to this checker and nothing at runtime reads it; the same
reason ``# noqa`` and ``# type: ignore`` are comments.

Every rule has a severity (:data:`RULES`). An ``error`` fails the step; a
``warning`` is printed with ``(warning)`` after its code and does not,
unless the run is strict (``tempest lint-layers --strict`` or
``layers_strict = true`` under ``[tool.tempest]``). A rule enters as a
warning in one release and becomes an error in the next, so a project can
migrate one code at a time with ``tempest lint-layers --rule <CODE>``.

An exception a project keeps on purpose is declared in one place, by
:data:`EXCEPTIONS_PATH` (``tests/architecture_exceptions.py``): a module
level dict named :data:`EXCEPTIONS_NAME` whose keys are
``"<CODE> <path>"`` or ``"<CODE> <path>::<subject>"`` and whose values are
the reason, reviewed in the diff like code. The file is read with
:mod:`ast` as well. ``EXC001`` reports an entry the checker cannot use
(malformed key, unknown code, empty reason) and is always an error;
``EXC002`` warns about an entry that matches no finding, so an exception
does not outlive the code it excused.
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Collection
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from tempest_fastapi_sdk.cli._layer_lint_exceptions import _apply_exceptions
from tempest_fastapi_sdk.cli._layer_lint_exceptions import (
    read_exceptions as read_exceptions,
)
from tempest_fastapi_sdk.cli._layer_lint_layers import (
    _check_enums,
    _check_repositories,
    _check_router_constructions,
    _check_router_returns,
    _check_services,
)
from tempest_fastapi_sdk.cli._layer_lint_loops import _check_looped_lookups
from tempest_fastapi_sdk.cli._layer_lint_migrations import _check_migrations
from tempest_fastapi_sdk.cli._layer_lint_rules import API_PREFIX as API_PREFIX
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    API_ROUTER_BUILDER as API_ROUTER_BUILDER,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    BASE_REPOSITORY_METHODS as BASE_REPOSITORY_METHODS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    BROAD_EXCEPTIONS as BROAD_EXCEPTIONS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    CHECKING_CONTEXTS as CHECKING_CONTEXTS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    CONSTRUCTED_SUFFIXES as CONSTRUCTED_SUFFIXES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import CONTROLLERS_DIR as CONTROLLERS_DIR
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    DATABASE_ERRORS as DATABASE_ERRORS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    ENUM_NAME_SUFFIX as ENUM_NAME_SUFFIX,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import EXCEPTIONS_NAME as EXCEPTIONS_NAME
from tempest_fastapi_sdk.cli._layer_lint_rules import EXCEPTIONS_PATH as EXCEPTIONS_PATH
from tempest_fastapi_sdk.cli._layer_lint_rules import EXPORT_LIST as EXPORT_LIST
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    LAYER_CLASS_SUFFIXES as LAYER_CLASS_SUFFIXES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import LAYER_DIRS as LAYER_DIRS
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    LAYER_FILE_SUFFIXES as LAYER_FILE_SUFFIXES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    LAYER_MODULE_FACTORIES as LAYER_MODULE_FACTORIES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    LAYER_MODULE_NAMES as LAYER_MODULE_NAMES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    MAX_MODULE_LINES as MAX_MODULE_LINES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import MODELS_DIR as MODELS_DIR
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    NO_BASE_SERVICE_MARKER as NO_BASE_SERVICE_MARKER,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    NONDETERMINISTIC_CALLS as NONDETERMINISTIC_CALLS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    NONDETERMINISTIC_MODULES as NONDETERMINISTIC_MODULES,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    NONDETERMINISTIC_OBJECTS as NONDETERMINISTIC_OBJECTS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import PACKAGE_INIT as PACKAGE_INIT
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    PARAMETRIZE_CONTAINERS as PARAMETRIZE_CONTAINERS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    REPOSITORIES_DIR as REPOSITORIES_DIR,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    REPOSITORY_SUFFIX as REPOSITORY_SUFFIX,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    ROUTE_DECORATORS as ROUTE_DECORATORS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    ROUTE_DOC_KEYWORDS as ROUTE_DOC_KEYWORDS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    ROUTER_BUILDS_MARKER as ROUTER_BUILDS_MARKER,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import ROUTER_CLASS as ROUTER_CLASS
from tempest_fastapi_sdk.cli._layer_lint_rules import ROUTERS_DIR as ROUTERS_DIR
from tempest_fastapi_sdk.cli._layer_lint_rules import RULES as RULES
from tempest_fastapi_sdk.cli._layer_lint_rules import SCHEMAS_SEGMENT as SCHEMAS_SEGMENT
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    SELF_ASSEMBLY_METHOD as SELF_ASSEMBLY_METHOD,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import SERVICES_DIR as SERVICES_DIR
from tempest_fastapi_sdk.cli._layer_lint_rules import SESSION_TYPE as SESSION_TYPE
from tempest_fastapi_sdk.cli._layer_lint_rules import SKIPPED_DIRS as SKIPPED_DIRS
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    SKIPPED_LAYERS as SKIPPED_LAYERS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import SOURCE_ROOTS as SOURCE_ROOTS
from tempest_fastapi_sdk.cli._layer_lint_rules import STR_ENUM_BASE as STR_ENUM_BASE
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    STRICT_CONFIG_KEY as STRICT_CONFIG_KEY,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    SUBJECT_SEPARATOR as SUBJECT_SEPARATOR,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    TEST_DOCSTRING_MARKERS as TEST_DOCSTRING_MARKERS,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import TESTS_DIR as TESTS_DIR
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    DeclaredException as DeclaredException,
)
from tempest_fastapi_sdk.cli._layer_lint_rules import LayerFinding as LayerFinding
from tempest_fastapi_sdk.cli._layer_lint_rules import LayerRule as LayerRule
from tempest_fastapi_sdk.cli._layer_lint_rules import Severity as Severity
from tempest_fastapi_sdk.cli._layer_lint_scan import (
    _layer_dirs,
    _parse,
    _public_classes,
    _python_files,
    _source_files,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import (
    find_exceptions_file as find_exceptions_file,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import project_root as project_root
from tempest_fastapi_sdk.cli._layer_lint_scan import scan_roots as scan_roots
from tempest_fastapi_sdk.cli._layer_lint_security import _check_error_details
from tempest_fastapi_sdk.cli._layer_lint_structure import (
    _check_imports,
    _check_module_size,
    _check_package_inits,
    _check_structure,
)
from tempest_fastapi_sdk.cli._layer_lint_tests import _check_config_mocks, _check_tests
from tempest_fastapi_sdk.cli._layer_lint_usage import (
    _check_dead_none,
    _check_manual_pages,
    _check_skipped_layers,
    _uses_sdk_repository,
)
from tempest_fastapi_sdk.cli._layer_lint_wiring import (
    _check_api_prefix,
    _check_injection,
    _check_layer_shape,
    _check_plain_routers,
    _check_repository_imports,
    _check_route_docs,
    _check_router_count,
    _check_self_assembly,
)
from tempest_fastapi_sdk.cli.config import load_tempest_table
from tempest_fastapi_sdk.cli.openapi_depends import router_classes

if TYPE_CHECKING:
    from tempest_cli import StepOptions


def lint_layers(
    target: Path, *, rules: Collection[str] | None = None
) -> list[LayerFinding]:
    """Run the layer rules over a project.

    Args:
        target (Path): The project root (or its ``src`` / ``app``
            directory). Layer directories are found under
            :func:`scan_roots`.
        rules (Collection[str] | None): Rule codes to report. ``None``
            reports every rule. ``EXC001`` is reported whatever the
            selection, since an unusable exceptions file is never silent;
            ``EXC002`` is reported for the entries of the selected codes.

    Returns:
        list[LayerFinding]: Every violation not excused in
        :data:`EXCEPTIONS_PATH`, sorted by file and line. Empty for a
        clean project and for one with no ``services/``,
        ``repositories/`` or ``routers/`` directory, no ``BaseStrEnum``
        subclass and no Alembic revision.
    """
    roots = scan_roots(target)
    services: list[Path] = []
    repositories: list[Path] = []
    routers: list[Path] = []
    models: list[Path] = []
    layers: dict[str, list[Path]] = {name: [] for name in LAYER_DIRS}
    for root in roots:
        for name in LAYER_DIRS:
            layers[name].extend(_layer_dirs(root, name))
        services.extend(_layer_dirs(root, SERVICES_DIR))
        repositories.extend(_layer_dirs(root, REPOSITORIES_DIR))
        routers.extend(_layer_dirs(root, ROUTERS_DIR))
        models.extend(_layer_dirs(root, MODELS_DIR))
    service_modules = [
        parsed for path in _python_files(services) if (parsed := _parse(path))
    ]
    repository_modules = [
        parsed for path in _python_files(repositories) if (parsed := _parse(path))
    ]
    router_modules = [
        parsed for path in _python_files(routers) if (parsed := _parse(path))
    ]
    controller_modules = [
        parsed
        for path in _python_files(layers[CONTROLLERS_DIR])
        if (parsed := _parse(path))
    ]
    project_models = {
        node.name
        for path in _python_files(models)
        if (parsed := _parse(path))
        for node in _public_classes(parsed.tree)
    }
    source_modules = [
        parsed
        for root in roots
        for path in _source_files(root)
        if (parsed := _parse(path))
    ]
    tests_root = project_root(target) / TESTS_DIR
    test_modules = (
        [parsed for path in _source_files(tests_root) if (parsed := _parse(path))]
        if tests_root.is_dir()
        else []
    )
    sdk_repository_modules = (
        source_modules if _uses_sdk_repository(source_modules) else []
    )
    selected = set(RULES) if rules is None else {*rules, "EXC001", "EXC002"}
    classes = router_classes(parsed.tree for parsed in source_modules)
    findings = [
        finding
        for finding in (
            *_check_services(service_modules),
            *_check_repositories(repository_modules),
            *_check_enums(source_modules),
            *_check_router_constructions(router_modules),
            *_check_router_returns(router_modules, project_models),
            *_check_layer_shape(layers),
            *_check_repository_imports(repository_modules),
            *_check_injection(service_modules, controller_modules),
            *_check_self_assembly(source_modules),
            *_check_structure([*source_modules, *test_modules]),
            *_check_imports([*source_modules, *test_modules], project_root(target)),
            *_check_package_inits([*source_modules, *test_modules]),
            *_check_module_size([*source_modules, *test_modules]),
            *_check_router_count(router_modules, classes),
            *_check_api_prefix(source_modules, classes),
            *_check_plain_routers(router_modules),
            *_check_route_docs(router_modules),
            *_check_tests(test_modules),
            *_check_migrations(project_root(target)),
            *_check_skipped_layers(
                {
                    ROUTERS_DIR: router_modules,
                    CONTROLLERS_DIR: controller_modules,
                    SERVICES_DIR: service_modules,
                },
                project_root(target),
            ),
            *_check_dead_none(sdk_repository_modules),
            *_check_manual_pages(sdk_repository_modules),
            *_check_looped_lookups(sdk_repository_modules),
            *_check_config_mocks(test_modules),
            *_check_error_details(source_modules),
        )
        if finding.code in selected
    ]
    exceptions_file = find_exceptions_file(target)
    if exceptions_file is not None:
        findings = [
            finding
            for finding in _apply_exceptions(findings, exceptions_file, selected)
            if finding.code in selected
        ]
    return sorted(findings, key=lambda item: (str(item.path), item.line, item.code))


def _configured_strict(target: Path) -> bool:
    """Read :data:`STRICT_CONFIG_KEY` from the target's ``[tool.tempest]``.

    Args:
        target (Path): The check target; the nearest ``pyproject.toml``
            from it (or from its directory, for a file) is read.

    Returns:
        bool: The configured value, ``False`` when absent.

    Raises:
        ValueError: When the key holds anything but a boolean.
    """
    start = target if target.is_dir() else target.parent
    pyproject, table = load_tempest_table(start)
    value = table.get(STRICT_CONFIG_KEY, False)
    if not isinstance(value, bool):
        raise ValueError(
            f"{pyproject}: [tool.tempest] {STRICT_CONFIG_KEY} must be true or "
            f"false, got {value!r}."
        )
    return value


def run_lint_layers(
    target: str,
    *,
    rules: Collection[str] | None = None,
    strict: bool | None = None,
    stream: TextIO | None = None,
) -> int:
    """Print the layer findings for ``target`` and return an exit code.

    This is the callable ``tempest check`` runs as its ``lint-layers``
    step (with the defaults) and ``tempest lint-layers`` runs on its own.

    Args:
        target (str): The path to check, ``.`` for the current project.
        rules (Collection[str] | None): Rule codes to report, any case.
            ``None`` reports every rule.
        strict (bool | None): Whether a warning fails the run. ``None``
            reads ``layers_strict`` from ``[tool.tempest]``.
        stream (TextIO | None): Where the report goes. ``None`` means
            standard output.

    Returns:
        int: ``1`` when an error (or, strict, any finding) is reported,
        ``2`` for an unknown rule code or an invalid ``layers_strict``,
        ``0`` otherwise.
    """
    output = stream or sys.stdout
    path = Path(target)
    selected = None if rules is None else {code.upper() for code in rules}
    unknown = sorted((selected or set()) - set(RULES))
    if unknown:
        output.write(
            f"unknown rule code(s): {', '.join(unknown)}; known: {', '.join(RULES)}.\n"
        )
        return 2
    if strict is None:
        try:
            strict = _configured_strict(path)
        except (ValueError, tomllib.TOMLDecodeError) as exc:
            output.write(f"{exc}\n")
            return 2
    findings = lint_layers(path, rules=selected)
    for finding in findings:
        output.write(finding.render(relative_to=Path.cwd()) + "\n")
    if not findings:
        output.write("Layer rules: no findings.\n")
        return 0
    warnings = sum(1 for finding in findings if finding.severity == "warning")
    errors = len(findings) - warnings
    if warnings:
        output.write(
            f"{len(findings)} layer finding(s): {errors} error(s), "
            f"{warnings} warning(s).\n"
        )
    else:
        output.write(f"{len(findings)} layer finding(s).\n")
    return 1 if errors or strict else 0


def run_lint_layers_with_options(target: str, options: StepOptions) -> int:
    """Run the layer rules with what ``tempest check`` parsed.

    The ``lint-layers`` step of ``tempest check`` declares this as its
    ``run_with_options``, so ``tempest check --rule <CODE>`` and
    ``--strict`` / ``--no-strict`` reach :func:`run_lint_layers` the way
    they do from ``tempest lint-layers``. With no option typed, the rules
    are all reported and strictness comes from ``[tool.tempest]``.

    Standard output is flushed before returning: ``check`` echoes the next
    step's ``$ <name>`` on standard error, and a piped (block-buffered)
    report would otherwise print after it, under the wrong step.

    Args:
        target (str): The ``check`` target.
        options (StepOptions): ``--rule`` codes (empty for all) and the
            ``--strict`` choice (``None`` when not typed).

    Returns:
        int: The exit code of :func:`run_lint_layers`.
    """
    code = run_lint_layers(target, rules=options.rules or None, strict=options.strict)
    sys.stdout.flush()
    return code


__all__: list[str] = [
    "API_PREFIX",
    "API_ROUTER_BUILDER",
    "BASE_REPOSITORY_METHODS",
    "BROAD_EXCEPTIONS",
    "CHECKING_CONTEXTS",
    "CONSTRUCTED_SUFFIXES",
    "CONTROLLERS_DIR",
    "DATABASE_ERRORS",
    "ENUM_NAME_SUFFIX",
    "EXCEPTIONS_NAME",
    "EXCEPTIONS_PATH",
    "LAYER_CLASS_SUFFIXES",
    "LAYER_DIRS",
    "LAYER_MODULE_FACTORIES",
    "LAYER_MODULE_NAMES",
    "MODELS_DIR",
    "NONDETERMINISTIC_CALLS",
    "NONDETERMINISTIC_MODULES",
    "NONDETERMINISTIC_OBJECTS",
    "NO_BASE_SERVICE_MARKER",
    "PARAMETRIZE_CONTAINERS",
    "REPOSITORIES_DIR",
    "REPOSITORY_SUFFIX",
    "ROUTERS_DIR",
    "ROUTER_BUILDS_MARKER",
    "ROUTER_CLASS",
    "ROUTE_DECORATORS",
    "ROUTE_DOC_KEYWORDS",
    "RULES",
    "SCHEMAS_SEGMENT",
    "SELF_ASSEMBLY_METHOD",
    "SERVICES_DIR",
    "SESSION_TYPE",
    "SKIPPED_DIRS",
    "SKIPPED_LAYERS",
    "SOURCE_ROOTS",
    "STRICT_CONFIG_KEY",
    "STR_ENUM_BASE",
    "SUBJECT_SEPARATOR",
    "TESTS_DIR",
    "TEST_DOCSTRING_MARKERS",
    "DeclaredException",
    "LayerFinding",
    "LayerRule",
    "Severity",
    "find_exceptions_file",
    "lint_layers",
    "project_root",
    "read_exceptions",
    "run_lint_layers",
    "run_lint_layers_with_options",
    "scan_roots",
]
