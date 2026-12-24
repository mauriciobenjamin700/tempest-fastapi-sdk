"""Lazy package ``__init__`` files stay lazy, complete and invisible to checkers (#611).

The root package, ``tempest_fastapi_sdk.utils`` and, since #1099, ``schemas``,
``genai``, ``genai.audio``, ``agents`` and ``chat`` load their re-exports on
first access (PEP 562), and so do the hand-written ``integrations`` packages
since #1233. Three things can silently undo that:

* a module-level import creeping back into the CLI's path, which makes every
  ``tempest`` command pay for SQLAlchemy and FastAPI again;
* the name map, the ``TYPE_CHECKING`` imports and ``__all__`` drifting apart,
  so a name is typed but not importable, or importable but untyped;
* ``__getattr__`` becoming visible to type checkers, which then type every
  unknown attribute as ``Any`` — a consumer's typo stops being an error.
"""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from tempest_fastapi_sdk.core.deprecation import (
    DEPRECATIONS,
    TempestDeprecationWarning,
)

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

LAZY_INITS: tuple[str, ...] = (
    "tempest_fastapi_sdk/__init__.py",
    "tempest_fastapi_sdk/agents/__init__.py",
    "tempest_fastapi_sdk/chat/__init__.py",
    "tempest_fastapi_sdk/genai/__init__.py",
    "tempest_fastapi_sdk/genai/audio/__init__.py",
    "tempest_fastapi_sdk/integrations/__init__.py",
    "tempest_fastapi_sdk/integrations/messaging/__init__.py",
    "tempest_fastapi_sdk/integrations/payment/__init__.py",
    "tempest_fastapi_sdk/integrations/payment/stripe/__init__.py",
    "tempest_fastapi_sdk/integrations/places/__init__.py",
    "tempest_fastapi_sdk/integrations/places/gmaps_scraper/__init__.py",
    "tempest_fastapi_sdk/integrations/places/google_places/__init__.py",
    "tempest_fastapi_sdk/integrations/scraping/__init__.py",
    "tempest_fastapi_sdk/integrations/scraping/apify/__init__.py",
    "tempest_fastapi_sdk/integrations/social/__init__.py",
    "tempest_fastapi_sdk/integrations/social/linkedin/__init__.py",
    "tempest_fastapi_sdk/integrations/storage/__init__.py",
    "tempest_fastapi_sdk/integrations/storage/google_drive/__init__.py",
    "tempest_fastapi_sdk/integrations/subscriptions/__init__.py",
    "tempest_fastapi_sdk/integrations/subscriptions/revenuecat/__init__.py",
    "tempest_fastapi_sdk/schemas/__init__.py",
    "tempest_fastapi_sdk/utils/__init__.py",
)
"""Package ``__init__`` files that re-export lazily.

The generated integration packages (``openpix``, ``mercado_pago``, ``zap``,
``adapters``) resolve their names with their own ``__getattr__`` and are
covered by ``tests/test_integrations_framework_free_guard.py``.
"""

ROOT_INIT: str = "tempest_fastapi_sdk/__init__.py"
"""The root package ``__init__``, whose name map lives in another module."""

ROOT_MAP: str = "tempest_fastapi_sdk/_root_exports.py"
"""Where the root keeps ``LAZY_ATTRIBUTES``, read only by its ``__getattr__``."""

MAP_FILES: dict[str, str] = {ROOT_INIT: ROOT_MAP}
"""Lazy ``__init__`` whose name map sits outside it → the file holding it."""

HEAVY_MODULES: tuple[str, ...] = (
    "sqlalchemy",
    "fastapi",
    "alembic",
    "jinja2",
    "bcrypt",
)
"""Dependencies the CLI must not load just to start."""


def _probe(statement: str) -> list[str]:
    """Run ``statement`` in a fresh interpreter and list what it loaded.

    Args:
        statement (str): Python to run first, typically an import.

    Returns:
        list[str]: The :data:`HEAVY_MODULES` present afterwards, then the
        count of ``tempest_fastapi_sdk`` modules as the last item.
    """
    code = (
        f"import sys\n{statement}\n"
        f"print(','.join(m for m in {HEAVY_MODULES!r} if m in sys.modules))\n"
        "print(sum(1 for m in sys.modules if m.startswith('tempest_fastapi_sdk')))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    heavy, count = completed.stdout.rstrip("\n").split("\n")
    return [*filter(None, heavy.split(",")), count]


class TestStartup:
    """Measured in a subprocess: one interpreter, nothing imported before."""

    def test_the_cli_starts_without_the_heavy_dependencies(self) -> None:
        *heavy, _count = _probe("import tempest_fastapi_sdk.cli.main")
        assert heavy == []

    def test_the_root_package_loads_only_itself(self) -> None:
        *heavy, count = _probe("import tempest_fastapi_sdk")
        assert heavy == []
        assert count == "1"

    def test_a_name_still_imports_on_first_access(self) -> None:
        *heavy, _count = _probe("from tempest_fastapi_sdk import BaseRepository")
        assert "sqlalchemy" in heavy


_MAP_NAMES: frozenset[str] = frozenset({"_LAZY_ATTRIBUTES", "LAZY_ATTRIBUTES"})
"""Names a lazy ``__init__`` (or the module holding its map) gives the map."""


def _dotted(path: str) -> str:
    """Return the dotted package name of an ``__init__`` path.

    Args:
        path (str): Repository-relative path of the ``__init__``.

    Returns:
        str: The package's import name.
    """
    return path.removesuffix("/__init__.py").replace("/", ".")


def _read(path: str) -> str:
    """Return the source of a lazy ``__init__`` plus its out-of-file map.

    Args:
        path (str): Repository-relative path of the ``__init__``.

    Returns:
        str: The ``__init__`` source, followed by the source of the module
        in :data:`MAP_FILES` that holds its name map, when there is one.
    """
    source = (ROOT / path).read_text(encoding="utf-8")
    if path in MAP_FILES:
        source += "\n" + (ROOT / MAP_FILES[path]).read_text(encoding="utf-8")
    return source


def _subpackages(source: str, package: str) -> set[str]:
    """Return the exported subpackages, which the name map does not list.

    ``from pkg import sub`` under ``TYPE_CHECKING`` re-exports a module, and
    the loader resolves a module by its name, so it has no entry in the map.

    Args:
        source (str): The module source.
        package (str): The dotted name of the package it initializes.

    Returns:
        set[str]: Names imported from ``package`` itself under
        ``TYPE_CHECKING``.
    """
    typed = _typed_modules(source)
    return {name for name, module in typed.items() if module == package}


def _shape(source: str) -> tuple[set[str], set[str], set[str], bool]:
    """Read the three name lists of a lazy ``__init__`` and where its hook is.

    Args:
        source (str): The module source.

    Returns:
        tuple[set[str], set[str], set[str], bool]: Names imported under
        ``TYPE_CHECKING``, keys of the name map (``_LAZY_ATTRIBUTES`` or
        ``LAZY_ATTRIBUTES``), ``__all__`` minus
        names defined in the module itself, and whether a ``__getattr__``
        sits at module level where a type checker sees it.
    """
    tree = ast.parse(source)
    typed: set[str] = set()
    lazy: set[str] = set()
    exported: set[str] = set()
    local: set[str] = set()
    visible_hook = False
    for node in tree.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
            for inner in node.body:
                if isinstance(inner, ast.ImportFrom):
                    typed |= {alias.name for alias in inner.names}
        elif isinstance(node, ast.FunctionDef) and node.name == "__getattr__":
            visible_hook = True
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            local.add(name)
            if name in _MAP_NAMES and isinstance(node.value, ast.Dict):
                lazy = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
            elif name == "__all__" and isinstance(node.value, ast.List):
                exported = {
                    e.value for e in node.value.elts if isinstance(e, ast.Constant)
                }
    return typed, lazy, exported - local, visible_hook


@pytest.mark.parametrize("path", LAZY_INITS)
class TestShape:
    def test_typed_lazy_and_exported_names_agree(self, path: str) -> None:
        """Typed and lazy names match; only a deprecation may skip ``__all__``.

        A registered deprecated name that warns on attribute access stays
        importable by name (typed and lazy) but leaves ``__all__``, so
        ``import *`` neither brings it nor warns: a consumer under
        ``-W error`` who never used the old name keeps importing the
        package.
        """
        source = _read(path)
        typed, lazy, exported, _hook = _shape(source)
        subpackages = _subpackages(source, _dotted(path))
        assert subpackages <= exported
        typed -= subpackages
        exported -= subpackages
        deprecated = {entry.old for entry in DEPRECATIONS if entry.owner is None}
        assert typed == lazy
        assert exported <= lazy
        assert lazy - exported <= deprecated

    def test_the_hook_is_hidden_from_type_checkers(self, path: str) -> None:
        *_names, visible_hook = _shape(_read(path))
        assert not visible_hook

    def test_every_exported_name_resolves(self, path: str) -> None:
        module = importlib.import_module(_dotted(path))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", TempestDeprecationWarning)
            unresolved = [
                name
                for name in module.__all__
                if name != "__version__" and not hasattr(module, name)
            ]
        assert unresolved == []


class TestSubmoduleAttributes:
    """What a bare ``import`` used to make reachable stays reachable."""

    def test_a_subpackage_is_an_attribute_of_the_root(self) -> None:
        *_heavy, _count = _probe(
            "import tempest_fastapi_sdk as t\n"
            "assert t.db.BaseModel.__name__ == 'BaseModel'"
        )

    def test_a_submodule_is_an_attribute_of_utils(self) -> None:
        *_heavy, _count = _probe(
            "import tempest_fastapi_sdk as t\n"
            "assert t.utils.retry.__name__.endswith('retry')"
        )

    def test_an_unknown_name_still_raises(self) -> None:
        import tempest_fastapi_sdk

        with pytest.raises(AttributeError, match="no attribute 'not_a_module'"):
            tempest_fastapi_sdk.not_a_module  # noqa: B018


CONSUMER: str = """
import tempest_fastapi_sdk as sdk
from tempest_fastapi_sdk.utils import PasswordUtils

reveal_type(sdk.BaseRepository)
reveal_type(PasswordUtils)
missing = sdk.NotARealName
"""
"""What a consumer's checker reads through the lazy packages."""


def _mypy_strict(source: str, workdir: Path) -> str:
    """Run ``mypy --strict`` over ``source`` and return its output.

    Args:
        source (str): The consumer module.
        workdir (Path): Where to write it and keep the cache.

    Returns:
        str: mypy's stdout.
    """
    from mypy import api as mypy_api

    module = workdir / "consumer.py"
    module.write_text(source, encoding="utf-8")
    stdout, _stderr, _status = mypy_api.run(
        [
            "--strict",
            "--no-error-summary",
            "--no-color-output",
            "--cache-dir",
            str(workdir / ".mypy_cache"),
            str(module),
        ]
    )
    return stdout


class TestTypeCheckers:
    """The lazy packages type the same as the eager ones did.

    The shape checks above read the file; this runs a checker the way a
    consumer does, because a visible ``__getattr__`` was measured to make
    ``sdk.NotARealName`` pass and real names resolve to ``Any``.
    """

    def test_an_unknown_name_is_an_error_and_real_names_are_typed(
        self, tmp_path: Path
    ) -> None:
        output = _mypy_strict(CONSUMER, tmp_path)
        assert 'has no attribute "NotARealName"' in output
        revealed = [line for line in output.splitlines() if "Revealed type" in line]
        assert len(revealed) == 2
        assert all('"Any"' not in line for line in revealed)


class TestGuardFires:
    """The shape checks catch the forms that would ship broken."""

    LAZY: str = """
from typing import TYPE_CHECKING, Any
if TYPE_CHECKING:
    from pkg.a import A as A
    from pkg.b import B as B
_LAZY_ATTRIBUTES: dict[str, str] = {"A": "pkg.a", "B": "pkg.b"}
if not TYPE_CHECKING:
    def __getattr__(name: str) -> Any: ...
__all__: list[str] = ["A", "B"]
"""

    def test_a_correct_module_passes(self) -> None:
        typed, lazy, exported, hook = _shape(self.LAZY)
        assert typed == lazy == exported == {"A", "B"}
        assert not hook

    def test_a_visible_hook_is_caught(self) -> None:
        """The form that turned every unknown attribute into ``Any``."""
        source = self.LAZY.replace(
            "if not TYPE_CHECKING:\n    def __getattr__", "def __getattr__"
        )
        assert _shape(source)[3]

    def test_a_subpackage_is_told_apart_from_a_name(self) -> None:
        source = self.LAZY.replace(
            "    from pkg.b import B as B\n",
            "    from pkg.b import B as B\n    from pkg import sub as sub\n",
        )
        assert _subpackages(source, "pkg") == {"sub"}
        assert _subpackages(source, "pkg.b") == {"B"}

    def test_a_name_missing_from_the_map_is_caught(self) -> None:
        source = self.LAZY.replace(', "B": "pkg.b"', "")
        typed, lazy, exported, _hook = _shape(source)
        assert not typed == lazy == exported


def _typed_modules(source: str) -> dict[str, str]:
    """Map each name imported under ``TYPE_CHECKING`` to its source module.

    Args:
        source (str): The module source.

    Returns:
        dict[str, str]: Imported name → module of its ``from x import``.
    """
    typed: dict[str, str] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
            for inner in node.body:
                if isinstance(inner, ast.ImportFrom) and inner.module:
                    typed |= {alias.name: inner.module for alias in inner.names}
    return typed


ROOT_ISORT: tuple[str, ...] = (
    "check",
    "--select",
    "I001",
    "--config",
    "lint.isort.combine-as-imports = true",
    "--config",
    "lint.per-file-ignores = {}",
)
"""Ruff's import check with as-imports combined, for the root ``__init__`` only.

``pyproject.toml`` exempts the root ``__init__`` from ``I001``: the
project-wide isort keeps one ``Y as Y`` per statement, which tripled the
``TYPE_CHECKING`` block (#1085), and turning ``combine-as-imports`` on for
the whole project rewrites about 200 files. This runs the same check with
it on, so the root block stays sorted and combined.
"""


def _ruff_isort(source: str) -> subprocess.CompletedProcess[str]:
    """Run :data:`ROOT_ISORT` over ``source`` as if it were the root ``__init__``.

    Args:
        source (str): The module source.

    Returns:
        subprocess.CompletedProcess[str]: Ruff's result; ``returncode`` 0
        when the imports are sorted and combined.
    """
    return subprocess.run(
        [sys.executable, "-m", "ruff", *ROOT_ISORT, "--stdin-filename", ROOT_INIT, "-"],
        input=source,
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )


class TestRootLayout:
    """The root ``__init__`` stays short without changing what it exports (#1085).

    Its names were written three times in the file: one ``from x import
    (Y as Y)`` statement each under ``TYPE_CHECKING``, the name map and
    ``__all__``. The imports are now combined per submodule and the map sits
    in :data:`ROOT_MAP`, which only the runtime ``__getattr__`` reads.
    """

    def test_the_map_points_each_name_at_the_module_it_is_typed_from(self) -> None:
        from tempest_fastapi_sdk._root_exports import LAZY_ATTRIBUTES

        typed = _typed_modules((ROOT / ROOT_INIT).read_text(encoding="utf-8"))
        assert typed == LAZY_ATTRIBUTES

    def test_the_root_imports_are_sorted_and_combined(self) -> None:
        completed = _ruff_isort((ROOT / ROOT_INIT).read_text(encoding="utf-8"))
        assert completed.returncode == 0, completed.stdout

    def test_split_imports_are_caught(self) -> None:
        """The one-statement-per-name form the file shipped with until #1085."""
        source = (
            "from tempest_fastapi_sdk.admin import (\n"
            "    AdminModel as AdminModel,\n"
            ")\n"
            "from tempest_fastapi_sdk.admin import (\n"
            "    AdminSite as AdminSite,\n"
            ")\n"
        )
        assert _ruff_isort(source).returncode == 1

    def test_a_map_pointing_at_another_module_is_caught(self) -> None:
        """Same keys, different module: the key-only shape check misses it."""
        source = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
        source += "    from pkg.a import A as A\n"
        drifted = {"A": "pkg.b"}
        assert _typed_modules(source).keys() == drifted.keys()
        assert _typed_modules(source) != drifted
