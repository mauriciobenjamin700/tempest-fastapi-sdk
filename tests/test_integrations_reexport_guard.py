"""Guard: the SDK re-exports ``tempest-integrations``, it does not copy it.

The clients, the adapters, the webhook checks and the provider fakes live in
``tempest-integrations``. ``tempest_fastapi_sdk.integrations.<path>`` and
``tempest_fastapi_sdk.testing.fakes.<path>`` keep their import paths as thin
modules. What keeps that honest:

* every name a module exports **is** the package's object (``is``, not
  ``==``), except the ones listed in :data:`EDGE_NAMES`. An ``except`` or an
  ``isinstance`` written against one path has to match what the other raises
  or returns;
* no module drops a name its twin exports, except the LinkedIn and Instagram errors the
  SDK exports under their ``*Exception`` name (:data:`RENAMED`);
* no module defines a class or a function under a name its twin exports, so a
  divergent copy cannot come back next to the re-export;
* every module is classified: it has a twin, or it is listed in
  :data:`EDGE_MODULES` as SDK edge (FastAPI, SQLAlchemy) with none.

Blind spot: a private helper the SDK re-exports outside ``__all__`` is not
compared. Behaviour of the objects is the ``tempest-integrations`` suite's job.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
from pathlib import Path
from types import ModuleType

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent
"""Repository root."""

INTEGRATIONS: str = "tempest_fastapi_sdk.integrations"
"""The SDK's integrations tree."""

FAKES: str = "tempest_fastapi_sdk.testing.fakes"
"""The SDK's fakes tree."""

TREES: dict[str, str] = {
    INTEGRATIONS: "tempest_integrations",
    FAKES: "tempest_integrations.testing",
}
"""SDK tree → the package tree its modules mirror."""

EDGE_MODULES: dict[str, str] = {
    f"{INTEGRATIONS}.messaging.zap.inbox": "SQLAlchemy tables of the inbox",
    f"{INTEGRATIONS}.messaging.zap.router": "FastAPI router",
    f"{INTEGRATIONS}.payment.adapters._mercado_pago_delivery": "FastAPI dependency",
    f"{INTEGRATIONS}.payment.adapters.mercado_pago_router": "FastAPI router",
    f"{INTEGRATIONS}.payment.adapters.mercado_pago_simulation": (
        "simulation built from the SDK's settings"
    ),
    f"{INTEGRATIONS}.payment.adapters.mercado_pago_simulator": "FastAPI router",
    f"{INTEGRATIONS}.storage.google_drive.oauth": "FastAPI connect router",
    f"{INTEGRATIONS}.storage.google_drive.storage": "SDK upload backend",
    f"{FAKES}.email": "fake of the SDK's e-mail client",
    f"{FAKES}.genai": "fakes of tempest-agents",
    f"{FAKES}.geo": "fakes of tempest-geo",
    f"{FAKES}.mercado_pago.server": "FastAPI app that serves the fake",
    f"{FAKES}.product_metrics": "fake of Redis for ProductMetrics",
    f"{FAKES}.push": "fake of the SDK's push dispatcher",
    f"{FAKES}.search": "fake of the web search backend",
    f"{FAKES}.storage": "fake of the SDK's object storage",
}
"""SDK modules with no twin in the package → what they are."""

REVENUECAT_EDGE: frozenset[str] = frozenset(
    {
        "REVENUECAT_PROVIDER",
        "RevenueCatWebhookAck",
        "RevenueCatWebhookDelivery",
        "SecretSource",
        "make_revenuecat_webhook_dependency",
        "make_revenuecat_webhook_router",
    }
)
"""The FastAPI half of the RevenueCat webhook."""

EDGE_NAMES: dict[str, frozenset[str]] = {
    f"{INTEGRATIONS}.messaging.zap.webhooks": frozenset(
        {"make_zap_webhook_dependency", "webhook_verifier"}
    ),
    f"{INTEGRATIONS}.payment.adapters.mercado_pago": frozenset(
        {"make_mercado_pago_webhook_delivery_dependency"}
    ),
    f"{INTEGRATIONS}.payment.mercado_pago.webhooks": frozenset(
        {"make_mercado_pago_webhook_dependency"}
    ),
    f"{INTEGRATIONS}.payment.openpix.webhooks": frozenset(
        {"make_openpix_webhook_dependency", "webhook_verifier"}
    ),
    f"{INTEGRATIONS}.payment.stripe.webhooks": frozenset(
        {"make_stripe_webhook_dependency"}
    ),
    f"{INTEGRATIONS}.subscriptions.revenuecat.webhooks": REVENUECAT_EDGE,
}
"""Module with a twin → the names of its ``__all__`` that stay SDK edge.

``webhook_verifier`` returns the package's verifier with the SDK's
``dependency()`` on it, so it is a different function on purpose.
"""

RENAMED: dict[str, dict[str, str]] = {
    f"{INTEGRATIONS}.social.instagram": {
        "InstagramApiError": "InstagramApiException",
        "InstagramForbiddenError": "InstagramForbiddenException",
        "InstagramMediaProcessingError": "InstagramMediaProcessingException",
        "InstagramRateLimitError": "InstagramRateLimitException",
        "InstagramUnauthorizedError": "InstagramUnauthorizedException",
    },
    f"{INTEGRATIONS}.social.linkedin": {
        "LinkedInApiError": "LinkedInApiException",
        "LinkedInForbiddenError": "LinkedInForbiddenException",
        "LinkedInRateLimitError": "LinkedInRateLimitException",
        "LinkedInUnauthorizedError": "LinkedInUnauthorizedException",
    },
}
"""Module → the package's error → the SDK class exported in its place."""

ROOT_ONLY: frozenset[str] = frozenset({"__version__", "errors", "testing"})
"""Names of the package root with another home here: its version, the errors
(``tempest_fastapi_sdk.exceptions``) and the fakes (``testing.fakes``)."""


def _modules() -> dict[str, Path]:
    """List every module of the two trees.

    Returns:
        dict[str, Path]: Dotted name → source file, packages included.
    """
    found: dict[str, Path] = {}
    for tree in TREES:
        for path in sorted((ROOT / tree.replace(".", "/")).rglob("*.py")):
            parts = list(path.relative_to(ROOT).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            found[".".join(parts)] = path
    return found


MODULES: dict[str, Path] = _modules()
"""Every module of the two trees."""


def _twin_name(module: str) -> str:
    """Return the package path an SDK module mirrors.

    Args:
        module (str): Dotted name of a module of :data:`TREES`.

    Returns:
        str: The dotted name under ``tempest_integrations``.
    """
    tree = next(tree for tree in TREES if module.startswith(tree))
    return TREES[tree] + module.removeprefix(tree)


def _exists(module: str) -> bool:
    """Tell whether a module can be found, without importing it.

    Args:
        module (str): Dotted module name.

    Returns:
        bool: ``False`` when it, or a package above it, does not exist.
    """
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        return False


MIRRORS: tuple[str, ...] = tuple(sorted(set(MODULES) - set(EDGE_MODULES)))
"""Modules that must have a twin."""


def _edge_names(module: str) -> set[str]:
    """List the exported names that are not the package's, by design.

    A package ``__init__`` serves the names of the modules under it, so it
    inherits their edge names, the names of the edge modules, and its own
    subpackages.

    Args:
        module (str): Dotted name of a mirror module.

    Returns:
        set[str]: The names :func:`divergent` skips.
    """
    names = set(EDGE_NAMES.get(module, frozenset()))
    names |= set(RENAMED.get(module, {}).values())
    if MODULES[module].name != "__init__.py":
        return names
    prefix = f"{module}."
    names |= {item.removeprefix(prefix) for item in MODULES if item.startswith(prefix)}
    for child, edge in EDGE_NAMES.items():
        if child.startswith(prefix):
            names |= edge
    for child in EDGE_MODULES:
        if child.startswith(prefix):
            edge_module = importlib.import_module(child)
            names |= set(getattr(edge_module, "__all__", vars(edge_module)))
    return names


def divergent(sdk: ModuleType, twin: ModuleType, edge: set[str]) -> list[str]:
    """List the exported names of ``sdk`` that are not the package's object.

    Args:
        sdk (ModuleType): The SDK module.
        twin (ModuleType): The package module it mirrors.
        edge (set[str]): Names allowed to differ.

    Returns:
        list[str]: ``name: reason``, sorted; empty when all match.
    """
    problems: list[str] = []
    for name in sorted(set(getattr(sdk, "__all__", ())) - edge):
        if not hasattr(twin, name):
            problems.append(f"{name}: missing from {twin.__name__}")
        elif getattr(sdk, name) is not getattr(twin, name):
            problems.append(f"{name}: not the {twin.__name__} object")
    return problems


def dropped(sdk: ModuleType, twin: ModuleType) -> list[str]:
    """List the names the twin exports and the SDK module does not serve.

    Args:
        sdk (ModuleType): The SDK module.
        twin (ModuleType): The package module it mirrors.

    Returns:
        list[str]: The names, sorted.
    """
    exported = getattr(sdk, "__all__", None)
    served = set(vars(sdk)) if exported is None else set(exported)
    return sorted(set(getattr(twin, "__all__", ())) - served)


def local_definitions(source: str, names: set[str]) -> list[str]:
    """List the top-level classes and functions of ``source`` in ``names``.

    Args:
        source (str): Python source of an SDK module.
        names (set[str]): Names the twin exports.

    Returns:
        list[str]: What ``source`` defines itself instead of importing.
    """
    return [
        node.name
        for node in ast.parse(source).body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in names
    ]


def test_every_module_is_classified() -> None:
    """A twin for every mirror, none for the edge, no stale entry."""
    assert [name for name in MIRRORS if not _exists(_twin_name(name))] == []
    assert [name for name in EDGE_MODULES if _exists(_twin_name(name))] == []
    assert set(EDGE_MODULES) | set(EDGE_NAMES) | set(RENAMED) <= set(MODULES)


@pytest.mark.parametrize("module", MIRRORS)
def test_every_exported_name_is_the_package_object(module: str) -> None:
    sdk = importlib.import_module(module)
    twin = importlib.import_module(_twin_name(module))
    assert divergent(sdk, twin, _edge_names(module)) == []


@pytest.mark.parametrize("module", MIRRORS)
def test_no_module_drops_a_name_the_package_exports(module: str) -> None:
    sdk = importlib.import_module(module)
    twin = importlib.import_module(_twin_name(module))
    allowed = set(RENAMED.get(module, {}))
    if module == INTEGRATIONS:
        allowed |= ROOT_ONLY
    assert set(dropped(sdk, twin)) <= allowed


@pytest.mark.parametrize("module", MIRRORS)
def test_no_module_keeps_a_copy(module: str) -> None:
    sdk = importlib.import_module(module)
    twin = importlib.import_module(_twin_name(module))
    names = set(getattr(twin, "__all__", ())) - EDGE_NAMES.get(module, frozenset())
    assert local_definitions(inspect.getsource(sdk), names) == []


@pytest.mark.parametrize("module", sorted(EDGE_NAMES))
def test_every_edge_name_is_still_different(module: str) -> None:
    """An edge name that became the package's object leaves the list."""
    sdk = importlib.import_module(module)
    twin = importlib.import_module(_twin_name(module))
    missing = object()
    same = [
        name
        for name in EDGE_NAMES[module]
        if getattr(sdk, name) is getattr(twin, name, missing)
    ]
    assert same == []


@pytest.mark.parametrize("module", sorted(RENAMED))
def test_the_renamed_errors_inherit_from_the_package_ones(module: str) -> None:
    sdk = importlib.import_module(module)
    twin = importlib.import_module(_twin_name(module))
    for error, exception in RENAMED[module].items():
        assert issubclass(getattr(sdk, exception), getattr(twin, error))


class TestGuardFires:
    """The three checks report the forms they exist for."""

    def _module(self, name: str, **names: object) -> ModuleType:
        """Build a module that exports ``names``.

        Args:
            name (str): The module name.
            **names (object): What it binds and lists in ``__all__``.

        Returns:
            ModuleType: The module.
        """
        module = ModuleType(name)
        vars(module).update(names)
        vars(module)["__all__"] = list(names)
        return module

    def test_a_copy_and_an_unknown_name_are_reported(self) -> None:
        twin = self._module("twin", Client=object(), Kept=1)
        sdk = self._module("sdk", Client=object(), Kept=1, Extra=2)
        assert divergent(sdk, twin, set()) == [
            "Client: not the twin object",
            "Extra: missing from twin",
        ]
        assert divergent(sdk, twin, {"Client", "Extra"}) == []

    def test_a_dropped_name_is_reported(self) -> None:
        twin = self._module("twin", Client=1, New=2)
        assert dropped(self._module("sdk", Client=1), twin) == ["New"]

    def test_a_local_definition_is_reported(self) -> None:
        source = "class Client:\n    pass\n\n\ndef helper() -> None:\n    pass\n"
        assert local_definitions(source, {"Client"}) == ["Client"]
