"""Guard: the SDK re-exports ``tempestweb.ssr_kit``, it does not copy it.

Since 1.12.0 (tempestweb#249) the server-rendered UI layer lives in
``tempestweb.ssr_kit``, and ``tempest_fastapi_sdk.ui`` keeps its import paths
as thin modules. What keeps that honest:

* every name a converted module exports **is** the ``ssr_kit`` object (``is``,
  not ``==``): ``html_response`` reads ``title`` and ``stylesheets`` only from
  an instance of *the* ``Page``, whichever path the consumer subclassed;
* a converted module has the ``__all__`` of its twin and defines nothing under
  a name the twin has;
* every module of ``ui/`` is classified: a re-export, a package ``__init__``,
  or the HTTP edge (:data:`EDGE`), which takes ``Request`` or returns
  ``Response``;
* each package serves the objects of its twin, plus only the edge names;
* the names the edge imports from the twin's private side still exist;
* ``import tempest_fastapi_sdk.ssr`` and the admin do not load ``tempestweb``;
* the rules other guards apply by walking ``tempest_fastapi_sdk/`` (``Any`` in
  a public signature, enum suffix, ``Field(alias=...)``, private calls in a
  docstring example...) still read the UI code, in the package it moved to.

Blind spot: the HTML and the CSS the objects render are the ``tempestweb``
suite's job, and ``tests/ui`` and ``tests/ssr`` run the same scenarios through
these paths.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
import tempestweb.ssr_kit

from tests.test_alias_guard import _field_aliases
from tests.test_constraint_shape_guard import _mismatches
from tests.test_docstring_example_guard import _private_calls_in_examples
from tests.test_enum_suffix_guard import find_unsuffixed_enums
from tests.test_geo_reexport_guard import local_definitions, not_shared
from tests.test_kwargs_guard import _findings
from tests.test_public_any_param_guard import find_public_any_params
from tests.test_public_any_return_guard import find_public_any_returns
from tests.test_public_nested_any_return_guard import find_nested_any_returns

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

SDK: str = "tempest_fastapi_sdk.ui"
"""Import name of the SDK package whose modules have a twin."""

KIT: str = "tempestweb.ssr_kit"
"""Import name of the package the layer moved to."""

KIT_ROOT: Path = Path(tempestweb.ssr_kit.__file__).resolve().parent
"""The installed ``tempestweb.ssr_kit``."""

EDGE: dict[str, frozenset[str]] = {
    "css.router": frozenset({"css_response", "make_css_router"}),
    "forms.parse": frozenset(
        {"FormRequestLike", "FormResult", "form_dependency", "parse_form"}
    ),
}
"""Modules that stay SDK code -> the public names they define."""

PRIVATE_IMPORTS: tuple[tuple[str, str], ...] = (
    ("css.rules", "_VERSION_PARAM"),
    ("forms.introspect", "_ui_overrides"),
    ("forms.introspect", "_upload_annotation"),
)
"""Private ``ssr_kit`` names the edge imports; ``tempestweb`` has to keep them."""


def ui_modules() -> tuple[set[str], set[str]]:
    """List the modules and the packages of ``tempest_fastapi_sdk/ui/``.

    Returns:
        tuple[set[str], set[str]]: Dotted names relative to ``ui``, such as
        ``css.rules``, then the packages, such as ``css`` and ``""``.
    """
    folder = ROOT / "tempest_fastapi_sdk" / "ui"
    modules: set[str] = set()
    packages: set[str] = set()
    for path in folder.rglob("*.py"):
        parts = path.relative_to(folder).with_suffix("").parts
        if parts[-1] == "__init__":
            packages.add(".".join(parts[:-1]))
        else:
            modules.add(".".join(parts))
    return modules, packages


MODULES, PACKAGES = ui_modules()

REEXPORTS: tuple[tuple[str, str], ...] = (
    *((f"{SDK}.{name}", f"{KIT}.{name}") for name in sorted(MODULES - set(EDGE))),
    ("tempest_fastapi_sdk.ssr.attributes", f"{KIT}.attributes"),
)
"""SDK module that is nothing but a re-export -> its ``ssr_kit`` twin."""


def _dotted(prefix: str, name: str) -> str:
    """Join a package and a relative dotted name.

    Args:
        prefix (str): The package.
        name (str): The relative name, empty for the package itself.

    Returns:
        str: The absolute dotted name.
    """
    return f"{prefix}.{name}" if name else prefix


@pytest.mark.parametrize(("name", "twin"), REEXPORTS)
class TestReexports:
    """A converted module holds the twin's objects and nothing else."""

    def test_it_serves_the_objects_of_its_twin(self, name: str, twin: str) -> None:
        sdk, kit = importlib.import_module(name), importlib.import_module(twin)

        assert sdk.__all__ == kit.__all__
        assert not_shared(sdk, kit, sdk.__all__) == []

    def test_it_has_no_local_copy(self, name: str, twin: str) -> None:
        sdk, kit = importlib.import_module(name), importlib.import_module(twin)
        names = {item for item in vars(kit) if not item.startswith("__")}

        assert local_definitions(inspect.getsource(sdk), names) == []


def test_every_module_is_classified() -> None:
    """A module is a re-export of an existing twin or a listed edge."""
    without_twin = {
        name
        for name in MODULES - set(EDGE)
        if importlib.util.find_spec(f"{KIT}.{name}") is None
    }

    assert without_twin == set()
    assert set(EDGE) <= MODULES


@pytest.mark.parametrize("name", sorted(PACKAGES))
def test_a_package_serves_the_kit_objects(name: str) -> None:
    sdk = importlib.import_module(_dotted(SDK, name))
    kit = importlib.import_module(_dotted(KIT, name))
    edge = {item for names in EDGE.values() for item in names} & set(sdk.__all__)

    assert set(sdk.__all__) - edge == set(kit.__all__) - edge
    assert not_shared(sdk, kit, sorted(set(sdk.__all__) - edge)) == []


@pytest.mark.parametrize("name", sorted(EDGE))
def test_the_edge_defines_only_its_own_names(name: str) -> None:
    """The rest of an edge module comes from the twin, as the same object."""
    sdk = importlib.import_module(f"{SDK}.{name}")
    shared = sorted(set(sdk.__all__) - EDGE[name])

    assert {
        item for item in sdk.__all__ if getattr(sdk, item).__module__ == f"{SDK}.{name}"
    } == EDGE[name]
    if shared:
        assert not_shared(sdk, importlib.import_module(f"{KIT}.{name}"), shared) == []


def test_ssr_serves_the_kit_page() -> None:
    from tempest_fastapi_sdk.ssr import Page
    from tempest_fastapi_sdk.ui.pages import Page as UiPage

    assert Page is UiPage is importlib.import_module(f"{KIT}.pages").Page


@pytest.mark.parametrize(("module", "name"), PRIVATE_IMPORTS)
def test_the_private_names_the_edge_reads_exist(module: str, name: str) -> None:
    assert hasattr(importlib.import_module(f"{KIT}.{module}"), name)


@pytest.mark.parametrize(
    "statement",
    [
        "import tempest_fastapi_sdk",
        "import tempest_fastapi_sdk.ssr",
        "from tempest_fastapi_sdk.ssr import make_htmx_router",
        "from tempest_fastapi_sdk.admin import make_admin_router",
    ],
)
def test_who_renders_no_widget_does_not_load_tempestweb(statement: str) -> None:
    """Measured in a fresh interpreter, where nothing was imported before."""
    code = (
        f"import sys\n{statement}\n"
        "print(sorted(m for m in sys.modules if m.startswith('tempestweb')))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )

    assert completed.stdout.strip() == "[]"


KIT_FILES: tuple[Path, ...] = tuple(sorted(KIT_ROOT.rglob("*.py")))
"""Every module of the installed ``tempestweb.ssr_kit``."""

SOURCE_RULES: tuple[Callable[[dict[str, str]], list[str]], ...] = (
    find_unsuffixed_enums,
    find_public_any_params,
    find_public_any_returns,
    find_nested_any_returns,
)
"""Checks of other guards that read a path -> source mapping."""

FILE_RULES: tuple[Callable[[Path], list[str]], ...] = (
    _field_aliases,
    _findings,
    _mismatches,
    _private_calls_in_examples,
)
"""Checks of other guards that read one file."""


class TestTreeRulesFollowTheCode:
    """What the guards read in ``ui/`` until 1.11.0 is read where it lives now."""

    def test_the_walk_finds_the_kit(self) -> None:
        names = {path.relative_to(KIT_ROOT).as_posix() for path in KIT_FILES}

        assert {"css/rules.py", "forms/render.py", "components/table.py"} <= names

    @pytest.mark.parametrize("rule", SOURCE_RULES)
    def test_no_module_breaks_a_source_rule(
        self, rule: Callable[[dict[str, str]], list[str]]
    ) -> None:
        sources = {
            path.relative_to(KIT_ROOT).as_posix(): path.read_text(encoding="utf-8")
            for path in KIT_FILES
        }

        assert rule(sources) == []

    @pytest.mark.parametrize("rule", FILE_RULES)
    def test_no_module_breaks_a_file_rule(
        self, rule: Callable[[Path], list[str]]
    ) -> None:
        assert [problem for path in KIT_FILES for problem in rule(path)] == []


class TestGuardFires:
    """Each check catches the form a broken re-export would ship."""

    def test_a_local_copy_is_caught(self) -> None:
        source = (
            "from tempestweb.ssr_kit.pages.page import Page as Page\n"
            "class ErrorPage(Page):\n"
            "    pass\n"
        )

        assert local_definitions(source, {"Page", "ErrorPage"}) == ["ErrorPage"]

    def test_a_copied_object_is_caught(self) -> None:
        sdk, kit = ModuleType("fake_sdk"), ModuleType("fake_kit")
        sdk.Page = type("Page", (), {})  # type: ignore[attr-defined]
        kit.Page = type("Page", (), {})  # type: ignore[attr-defined]

        assert not_shared(sdk, kit, ["Page", "Gone"]) == [
            "Page: not the fake_kit object",
            "Gone: missing from fake_kit",
        ]
