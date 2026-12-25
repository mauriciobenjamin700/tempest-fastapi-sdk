"""Guard: code extracted from the SDK still raises the SDK's exceptions (#1234).

Extracted code raises through ``tempest_common.errors.make_error``. With
nothing registered that is a plain ``TempestError``, which FastAPI answers
with a ``500`` and which ``except GooglePlacesException`` misses. The SDK
registers its own class for each error, by extracted package, in
``tempest_fastapi_sdk/_extracted_errors.py``, without importing FastAPI.

What this guard holds:

* every SDK module that re-exports extracted code able to raise registers the
  errors that code names: a module-level ``register_extracted_errors(...)``
  with the right package, or an import of ``tempest_fastapi_sdk.exceptions``,
  in the module or in the ``__init__`` of a package above it;
* the table resolves, and each SDK class is an ``AppException`` that inherits
  from the framework-free class it stands for;
* with nothing imported but the registry, each error comes out of
  ``make_error`` as the SDK class, with its status and code, and FastAPI is
  loaded only then;
* a module that registers lazily imports without a framework, except the
  ones listed in :data:`NOT_YET_FREE`, each with the reason; an entry that
  imports clean is stale and fails.

A new extraction is covered without touching this file: its re-export
modules are found by the ``tempest_*`` package they import from.

An error class that carries its own ``build`` classmethod, as every class of
``tempest_integrations.errors`` does, counts as a raise site too:
``raise ApifyRequestError.build(...)`` ends in ``make_error``.

Blind spots: an extracted module that raises an exception class directly,
without ``make_error``, a ``make_<area>_error`` wrapper of it or ``build``; and a raise
site that names the class through a variable (``make_error(error_class)`` in
``tempest_common.storage._errors``), which is covered only because its package
is registered as a whole.
"""

from __future__ import annotations

import ast
import functools
import importlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from tempest_common.errors import (
    DEFAULT_ERRORS,
    ErrorKindEnum,
    InvalidInputError,
    NotFoundError,
    TempestError,
    factories,
    make_error,
    register_error_class,
)

from tempest_fastapi_sdk import _extracted_errors
from tempest_fastapi_sdk._extracted_errors import (
    CATEGORY_ERRORS,
    EXTRACTED_ERRORS,
    register_extracted_errors,
    resolve_error_class,
)
from tempest_fastapi_sdk.exceptions import AppException, NotFoundException
from tests._framework_blocker import BLOCKED, ROOT, blocked_imports

SDK: str = "tempest_fastapi_sdk"
"""The package whose re-exports are read."""

EXTRACTED_ROOT: re.Pattern[str] = re.compile(r"^tempest_(?!fastapi_sdk(?:\.|$))\w+")
"""Import roots that hold code extracted from the SDK."""

ERROR_FACTORY: re.Pattern[str] = re.compile(r"\bmake_(?:\w+_)?error\(")
"""``make_error(`` and the package wrappers over it (``make_host_error(``)."""

NOT_YET_FREE: dict[str, str] = {
    "tempest_fastapi_sdk.api": (
        "the package __init__ imports the routers and the middlewares"
    ),
    "tempest_fastapi_sdk.artifacts.digest": (
        "the package __init__ imports the admin action and the SQLAlchemy model"
    ),
    "tempest_fastapi_sdk.alerts.notifier": (
        "the package __init__ imports the builders, which import the FastAPI layer"
    ),
    "tempest_fastapi_sdk.authz": (
        "the package __init__ imports the FastAPI permission checker"
    ),
    "tempest_fastapi_sdk.hostbridge": (
        "the package __init__ imports the router and the agent app"
    ),
    "tempest_fastapi_sdk.modelops.router": (
        "the module is the FastAPI prediction router itself"
    ),
    "tempest_fastapi_sdk.privacy.storage": (
        "the package __init__ imports SubjectGraph, which reads SQLAlchemy metadata"
    ),
    "tempest_fastapi_sdk.mcp": (
        "the package __init__ imports mount_mcp, which mounts on a FastAPI app"
    ),
    "tempest_fastapi_sdk.storage": (
        "the package __init__ imports the download responses and the routers"
    ),
    "tempest_fastapi_sdk.testing.fakes": (
        "the tempest_fastapi_sdk.testing __init__ imports the app fixtures"
    ),
    "tempest_fastapi_sdk.testing.fakes.email": (
        "the tempest_fastapi_sdk.testing __init__ imports the app fixtures"
    ),
}
"""Packages that register lazily but still import a framework → why."""


@functools.cache
def _source(module: str) -> str | None:
    """Read the source of an installed module.

    Args:
        module (str): Dotted module name.

    Returns:
        str | None: The source, or ``None`` when it is not a plain ``.py``.
    """
    try:
        spec = importlib.util.find_spec(module)
    except ImportError:
        return None
    if spec is None or spec.origin is None or not spec.origin.endswith(".py"):
        return None
    return Path(spec.origin).read_text(encoding="utf-8")


@functools.cache
def _is_package(module: str) -> bool:
    """Tell a package from a plain module.

    Args:
        module (str): Dotted module name, already known to exist.

    Returns:
        bool: Whether it has submodules.
    """
    spec = importlib.util.find_spec(module)
    return spec is not None and spec.submodule_search_locations is not None


def _defining_modules(source: str) -> set[str]:
    """List the extracted modules whose names ``source`` imports.

    A name imported from a package is followed to the module that defines
    it, so ``from tempest_common.security import verify_path`` counts as
    ``tempest_common.security.signed_url`` and not as the whole package.

    Args:
        source (str): Python source.

    Returns:
        set[str]: Dotted names of plain modules.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        if not EXTRACTED_ROOT.match(node.module) or _source(node.module) is None:
            continue
        if not _is_package(node.module):
            found.add(node.module)
            continue
        package = importlib.import_module(node.module)
        for alias in node.names:
            owner = getattr(getattr(package, alias.name, None), "__module__", None)
            if isinstance(owner, str) and EXTRACTED_ROOT.match(owner):
                found.add(owner)
    return found


def _error_named(
    name: str, namespace: dict[str, object], tree: ast.AST
) -> type[TempestError] | None:
    """Resolve a name a raise site uses to the error class it stands for.

    Args:
        name (str): The bare name, e.g. ``ApifyRequestError``.
        namespace (dict[str, object]): The module's globals.
        tree (ast.AST): The module, searched for an import inside a function
            when the name is not global.

    Returns:
        type[TempestError] | None: The class, or ``None`` when the name is a
        variable or not an error.
    """
    value = namespace.get(name)
    if value is None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for alias in node.names:
                    if (alias.asname or alias.name) == name:
                        value = getattr(
                            importlib.import_module(node.module), alias.name, None
                        )
    if isinstance(value, type) and issubclass(value, TempestError):
        return value
    return None


def _named_errors(module: str) -> set[type[TempestError]]:
    """List the errors the raise sites of an extracted module name.

    A raise site is a ``make_error(Name, ...)`` or a ``Name.build(...)``.

    Args:
        module (str): Dotted name of the extracted module.

    Returns:
        set[type[TempestError]]: The classes, with a kind turned into its
        category. A call that names a variable is skipped.
    """
    source = _source(module)
    if source is None or (
        ERROR_FACTORY.search(source) is None and ".build(" not in source
    ):
        return set()
    errors: set[type[TempestError]] = set()
    namespace = vars(importlib.import_module(module))
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        builder = node.func
        if (
            isinstance(builder, ast.Attribute)
            and builder.attr == "build"
            and isinstance(builder.value, ast.Name)
        ):
            built = _error_named(builder.value.id, namespace, tree)
            if built is not None:
                errors.add(built)
            continue
        if not node.args:
            continue
        if not ERROR_FACTORY.fullmatch(ast.unparse(node.func).rpartition(".")[2] + "("):
            continue
        named = node.args[0]
        if isinstance(named, ast.Attribute) and (
            ast.unparse(named.value) == "ErrorKindEnum"
        ):
            errors.add(DEFAULT_ERRORS[ErrorKindEnum[named.attr]])
        elif isinstance(named, ast.Name):
            value = _error_named(named.id, namespace, tree)
            if value is not None:
                errors.add(value)
    return errors


def _raisable(source: str) -> set[type[TempestError]]:
    """List the errors reachable from the extracted modules ``source`` imports.

    Args:
        source (str): Source of an SDK module.

    Returns:
        set[type[TempestError]]: What those modules, and the extracted ones
        they import in turn, name in ``make_error``.
    """
    errors: set[type[TempestError]] = set()
    seen: set[str] = set()
    pending = list(_defining_modules(source))
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        errors |= _named_errors(module)
        extracted_source = _source(module)
        if extracted_source is not None:
            pending.extend(_defining_modules(extracted_source))
    return errors


def _lazy_packages(source: str) -> list[str]:
    """List what the module-level ``register_extracted_errors`` calls name.

    Args:
        source (str): Source of an SDK module.

    Returns:
        list[str]: The string arguments, in order.
    """
    return [
        argument.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and ast.unparse(node.value.func) == "register_extracted_errors"
        for argument in node.value.args
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
    ]


def _registered(source: str) -> set[type[TempestError]]:
    """List the errors importing a module with this source registers.

    Args:
        source (str): Source of an SDK module.

    Returns:
        set[type[TempestError]]: The framework-free classes.
    """
    paths: set[str] = set()
    packages = _lazy_packages(source)
    if packages:
        paths.update(CATEGORY_ERRORS)
    for package in packages:
        paths.update(EXTRACTED_ERRORS[package])
    imports_exceptions = any(
        isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith(f"{SDK}.exceptions")
        for node in ast.parse(source).body
    )
    if imports_exceptions:
        paths.update(CATEGORY_ERRORS)
        for errors in EXTRACTED_ERRORS.values():
            paths.update(
                error_path
                for error_path, sdk_path in errors.items()
                if sdk_path.startswith(f"{SDK}.exceptions.")
            )
    return {resolve_error_class(path) for path in paths}


def _unregistered(source: str, ancestors: list[str]) -> list[str]:
    """List the errors a module can raise as a framework-free class.

    Args:
        source (str): Source of an SDK module.
        ancestors (list[str]): Sources of the ``__init__`` files that run
            before it.

    Returns:
        list[str]: Class names, sorted; empty when all are registered.
    """
    missing = _raisable(source)
    for registering in (source, *ancestors):
        if missing:
            missing -= _registered(registering)
    return sorted(error.__name__ for error in missing)


def _sdk_modules() -> dict[str, str]:
    """Read every SDK module that imports from an extracted package.

    Returns:
        dict[str, str]: Dotted module name → source. The templates of
        ``tempest new`` are not modules and are left out.
    """
    modules: dict[str, str] = {}
    for path in sorted((ROOT / SDK).rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if not re.search(r"^\s*from tempest_(?!fastapi_sdk)", source, re.MULTILINE):
            continue
        parts = list(path.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        modules[".".join(parts)] = source
    return modules


def _ancestors(module: str) -> list[str]:
    """Read the ``__init__`` files Python runs before a module.

    Args:
        module (str): Dotted name of an SDK module.

    Returns:
        list[str]: Their sources, without the root's.
    """
    parts = module.split(".")
    parents = [".".join(parts[:end]) for end in range(2, len(parts))]
    return [source for parent in parents if (source := _source(parent)) is not None]


class TestReexports:
    """Every re-export that can raise registers what it can raise."""

    def test_no_reexport_raises_a_framework_free_class(self) -> None:
        unregistered = {
            module: missing
            for module, source in _sdk_modules().items()
            if not module.startswith(f"{SDK}.exceptions")
            and (missing := _unregistered(source, _ancestors(module)))
        }
        assert unregistered == {}

    def test_the_scan_sees_the_extracted_raise_sites(self) -> None:
        """An empty scan would pass the check above."""
        modules = _sdk_modules()
        raisable = {
            module: {error.__name__ for error in _raisable(modules[f"{SDK}.{module}"])}
            for module in (
                "utils.jwt",
                "storage.local_client",
                "genai.audio.stt",
                "hostbridge.paths",
            )
        }
        assert raisable["utils.jwt"] == {"ExpiredTokenError", "InvalidTokenError"}
        assert {"StorageIntegrityError", "InvalidSignedURLError"} <= raisable[
            "storage.local_client"
        ]
        assert raisable["genai.audio.stt"] == {"InvalidInputError"}
        assert {"InvalidHostPathError", "HostCommandTimeoutError"} <= raisable[
            "hostbridge.paths"
        ]

    def test_lazy_registrations_do_not_load_a_framework(self) -> None:
        lazy = {
            module
            for module, source in _sdk_modules().items()
            if _lazy_packages(source)
        }
        lazy |= {
            path.relative_to(ROOT).parent.as_posix().replace("/", ".")
            for path in (ROOT / SDK).rglob("__init__.py")
            if _lazy_packages(path.read_text(encoding="utf-8"))
        }
        assert {f"{SDK}.genai", f"{SDK}.agents", f"{SDK}.utils.jwt"} <= lazy
        assert set(NOT_YET_FREE) <= lazy
        assert blocked_imports(sorted(lazy - set(NOT_YET_FREE))) == {}

    def test_every_not_yet_free_entry_is_still_blocked(self) -> None:
        assert set(blocked_imports(sorted(NOT_YET_FREE))) == set(NOT_YET_FREE)


ENTRIES: list[tuple[str, str]] = sorted(
    {
        **CATEGORY_ERRORS,
        **{
            error_path: sdk_path
            for errors in EXTRACTED_ERRORS.values()
            for error_path, sdk_path in errors.items()
        },
    }.items()
)
"""Every framework-free error of the table and its SDK class."""


class TestTable:
    """The strings of the table name real classes that fit each other."""

    @pytest.mark.parametrize(("error_path", "sdk_path"), ENTRIES)
    def test_the_sdk_class_is_an_app_exception_of_that_error(
        self, error_path: str, sdk_path: str
    ) -> None:
        error_class = resolve_error_class(error_path)
        sdk_class = resolve_error_class(sdk_path)

        assert issubclass(sdk_class, error_class)
        assert issubclass(sdk_class, AppException)
        assert sdk_class.status_code == error_class.status_code
        assert sdk_class.code == error_class.code

    def test_a_package_lists_only_its_own_errors(self) -> None:
        foreign = [
            (package, error_path)
            for package, errors in EXTRACTED_ERRORS.items()
            for error_path in errors
            if not error_path.startswith(f"{package}.")
        ]
        assert foreign == []

    def test_an_unknown_package_is_refused(self) -> None:
        with pytest.raises(KeyError, match="tempest_nothing"):
            register_extracted_errors("tempest_nothing")


RAISE_EACH: str = """
import json
import sys

from tempest_common.errors import factories, make_error

from tempest_fastapi_sdk._extracted_errors import (
    CATEGORY_ERRORS,
    EXTRACTED_ERRORS,
    register_extracted_errors,
    resolve_error_class,
)

register_extracted_errors(*EXTRACTED_ERRORS)
loaded = [name for name in json.loads(sys.argv[1]) if name in sys.modules]
built = {}
for errors in (CATEGORY_ERRORS, *EXTRACTED_ERRORS.values()):
    for error_path in errors:
        factories._CLASS_FACTORIES.clear()
        register_extracted_errors(*EXTRACTED_ERRORS)
        error = make_error(resolve_error_class(error_path), "boom", details={})
        built[error_path] = [
            f"{type(error).__module__}:{type(error).__qualname__}",
            error.message,
            error.code,
            error.status_code,
        ]
print(json.dumps([loaded, built]))
"""
"""Builds each error through the stand-in, before the exceptions replace it."""


def test_each_error_is_built_as_the_sdk_class_and_only_then_loads_fastapi() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", RAISE_EACH, json.dumps(BLOCKED)],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    loaded, built = json.loads(completed.stdout)

    assert loaded == []
    assert built == {
        error_path: [
            sdk_path,
            "boom",
            resolve_error_class(error_path).code,
            resolve_error_class(error_path).status_code,
        ]
        for error_path, sdk_path in ENTRIES
    }


class TestRegistration:
    """What a project registered, and the SDK class itself, are not undone."""

    @pytest.fixture(autouse=True)
    def _restored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Give each test its own copy of the process-wide registry.

        Args:
            monkeypatch (pytest.MonkeyPatch): Puts the original back.
        """
        monkeypatch.setattr(
            factories, "_CLASS_FACTORIES", dict(factories._CLASS_FACTORIES)
        )

    def test_the_sdk_class_stays_registered(self) -> None:
        register_error_class(NotFoundError, NotFoundException)

        register_extracted_errors("tempest_common.authz")

        assert factories._CLASS_FACTORIES[NotFoundError] is NotFoundException

    def test_a_class_the_project_registered_stays(self) -> None:
        class ProjectInputError(InvalidInputError):
            """A Django project's own class."""

        register_error_class(InvalidInputError, ProjectInputError)

        register_extracted_errors("tempest_agents")

        assert type(make_error(ErrorKindEnum.INVALID_INPUT)) is ProjectInputError

    def test_a_factory_the_project_registered_stays(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Up to 1.9.0 importing ``genai`` replaced it with the SDK's."""

        def build(message: str, /, *, code: str | None, details: object) -> LookupError:
            return LookupError(message)

        monkeypatch.setitem(factories._FACTORIES, ErrorKindEnum.INVALID_INPUT, build)

        register_extracted_errors("tempest_agents")

        assert type(make_error(ErrorKindEnum.INVALID_INPUT)) is LookupError

    def test_registering_again_changes_nothing(self) -> None:
        factories._CLASS_FACTORIES.clear()
        register_extracted_errors("tempest_common.security")
        first = dict(factories._CLASS_FACTORIES)

        register_extracted_errors("tempest_common.security")

        assert first == factories._CLASS_FACTORIES
        assert len(first) == len(CATEGORY_ERRORS) + len(
            EXTRACTED_ERRORS["tempest_common.security"]
        )

    def test_a_new_extracted_package_needs_one_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The steps ``CLAUDE.md`` gives for an extraction, on a made-up package."""
        (tmp_path / "tempest_fixture_places.py").write_text(
            "from tempest_common.errors import NotFoundError, make_error\n"
            "class PlaceGone(NotFoundError):\n"
            "    message = 'Place gone'\n"
            "    code = 'PLACE_GONE'\n"
            "def find() -> None:\n"
            "    raise make_error(PlaceGone, details={'id': 7})\n",
            encoding="utf-8",
        )
        (tmp_path / "fixture_sdk_exceptions.py").write_text(
            "from tempest_fastapi_sdk.exceptions import NotFoundException\n"
            "from tempest_fixture_places import PlaceGone\n"
            "class PlaceGoneException(NotFoundException, PlaceGone):\n"
            "    message = 'Place gone'\n"
            "    code = 'PLACE_GONE'\n",
            encoding="utf-8",
        )
        monkeypatch.syspath_prepend(tmp_path)
        for fixture in ("tempest_fixture_places", "fixture_sdk_exceptions"):
            monkeypatch.setitem(sys.modules, fixture, None)
            monkeypatch.delitem(sys.modules, fixture)
        monkeypatch.setitem(
            EXTRACTED_ERRORS,
            "tempest_fixture_places",
            {
                "tempest_fixture_places:PlaceGone": (
                    "fixture_sdk_exceptions:PlaceGoneException"
                )
            },
        )

        register_extracted_errors("tempest_fixture_places")

        assert "fixture_sdk_exceptions" not in sys.modules
        with pytest.raises(NotFoundException) as caught:
            importlib.import_module("tempest_fixture_places").find()
        assert type(caught.value).__name__ == "PlaceGoneException"
        assert (caught.value.status_code, caught.value.code) == (404, "PLACE_GONE")
        assert caught.value.details == {"id": 7}


class TestGuardFires:
    """The scan catches a re-export that forgot to register."""

    REEXPORT: str = "from tempest_common.security.jwt import JWTUtils as JWTUtils\n"
    REGISTER: str = (
        "from tempest_fastapi_sdk._extracted_errors import register_extracted_errors\n"
        "register_extracted_errors({!r})\n"
    )

    def test_a_reexport_without_a_registration(self) -> None:
        assert _unregistered(self.REEXPORT, []) == [
            "ExpiredTokenError",
            "InvalidTokenError",
        ]

    def test_a_registration_of_another_package(self) -> None:
        source = self.REEXPORT + self.REGISTER.format("tempest_common.pdf")
        assert _unregistered(source, []) == ["ExpiredTokenError", "InvalidTokenError"]

    def test_a_registration_inside_a_function_does_not_count(self) -> None:
        source = (
            self.REEXPORT
            + "def later() -> None:\n"
            + "    register_extracted_errors('tempest_common.security')\n"
        )
        assert _unregistered(source, []) == ["ExpiredTokenError", "InvalidTokenError"]

    def test_a_name_imported_from_the_package_is_followed(self) -> None:
        source = "from tempest_common.security import verify_path as verify_path\n"
        assert _unregistered(source, []) == [
            "ExpiredSignedURLError",
            "InvalidSignedURLError",
        ]

    def test_an_error_built_by_its_own_classmethod(self) -> None:
        """``raise ApifyRequestError.build(...)`` names the class too."""
        source = (
            "from tempest_integrations.scraping.apify.client import "
            "ApifyClient as ApifyClient\n"
        )
        registered = self.REGISTER.format("tempest_integrations")
        assert "ApifyRequestError" in _unregistered(source, [])
        assert "ApifyRequestError" not in _unregistered(source, [registered])

    def test_the_three_accepted_forms(self) -> None:
        registered = self.REGISTER.format("tempest_common.security")
        eager = "from tempest_fastapi_sdk.exceptions.jwt import InvalidTokenException\n"
        assert _unregistered(self.REEXPORT + registered, []) == []
        assert _unregistered(self.REEXPORT, [registered]) == []
        assert _unregistered(self.REEXPORT + eager, []) == []


def test_the_registry_module_loads_no_exception() -> None:
    """Importing the registry must stay free, or every shim pays for it."""
    assert blocked_imports([_extracted_errors.__name__]) == {}
