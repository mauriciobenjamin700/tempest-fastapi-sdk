"""Guard: an integration client imports without FastAPI or SQLAlchemy (#1233).

Until 1.9.0, importing **any** client under ``tempest_fastapi_sdk.integrations``
loaded both: ``integrations/__init__`` imported ``payment``, which imported
``openpix``, whose ``__init__`` imported ``webhooks`` and its
``from fastapi import Request``. The clients also imported the exceptions
they raise at module level, and every SDK exception inherits from
``fastapi.HTTPException``.

The package ``__init__`` files are lazy now, and the clients read their
exceptions through ``integrations/_exceptions.py``. Every module of the tree
must import in an interpreter that refuses
:data:`~tests._framework_blocker.BLOCKED`, except the ones in
:data:`EDGE_MODULES`: a FastAPI dependency, a router or a SQLAlchemy table.
A new module needs no entry here -- it is checked as a client until someone
lists it as edge, with what it is. An edge entry that imports clean is stale
and fails.

Blind spot: an import inside a function runs only when the function does, so
a client method that loads FastAPI at call time passes here. That is how the
exceptions are loaded when a client raises one.
"""

from __future__ import annotations

import importlib
import warnings
from pathlib import Path

import pytest

import tempest_fastapi_sdk.exceptions as sdk_exceptions
from tempest_fastapi_sdk.integrations import _exceptions
from tests._framework_blocker import (
    ROOT,
    blocked_imports,
    loaded_frameworks,
    tree_modules,
)

PACKAGE: str = "tempest_fastapi_sdk.integrations"
"""The guarded tree."""

EDGE_MODULES: dict[str, str] = {
    f"{PACKAGE}.messaging.zap.inbox": "SQLAlchemy tables of the inbox",
    f"{PACKAGE}.messaging.zap.router": "FastAPI router",
    f"{PACKAGE}.messaging.zap.webhooks": "FastAPI webhook dependency",
    f"{PACKAGE}.payment.adapters._mercado_pago_delivery": (
        "FastAPI webhook dependency that re-reads the order"
    ),
    f"{PACKAGE}.payment.adapters.mercado_pago_router": "FastAPI router",
    f"{PACKAGE}.payment.adapters.mercado_pago_simulator": (
        "FastAPI router of the development simulator"
    ),
    f"{PACKAGE}.payment.mercado_pago.webhooks": "FastAPI webhook dependency",
    f"{PACKAGE}.payment.openpix.webhooks": "FastAPI webhook dependency",
    f"{PACKAGE}.payment.stripe.webhooks": "FastAPI webhook dependency",
    f"{PACKAGE}.storage.google_drive.oauth": "FastAPI connect router",
    f"{PACKAGE}.subscriptions.revenuecat.webhooks": (
        "FastAPI webhook dependency and router"
    ),
}
"""Modules that need a framework by design → what they are."""


def _client_modules() -> list[str]:
    """List the modules that must import without a framework.

    Returns:
        list[str]: Every module of the tree outside :data:`EDGE_MODULES`,
        sorted.
    """
    return sorted(tree_modules("integrations") - set(EDGE_MODULES))


def _packages() -> list[str]:
    """List the packages of the tree.

    Returns:
        list[str]: Dotted names of the modules that are an ``__init__``.
    """
    return sorted(
        module
        for module in tree_modules("integrations")
        if (ROOT / module.replace(".", "/")).is_dir()
    )


class TestClients:
    """One subprocess per question, whatever the number of modules."""

    def test_every_client_imports_without_the_frameworks(self) -> None:
        assert blocked_imports(_client_modules()) == {}

    def test_the_frameworks_stay_unloaded(self) -> None:
        """No client loads a framework behind a ``try``."""
        assert loaded_frameworks(_client_modules()) == []

    def test_the_scan_sees_the_clients_the_issue_measured(self) -> None:
        """An empty scan would pass every check above."""
        assert {
            f"{PACKAGE}.payment.openpix.client",
            f"{PACKAGE}.payment.mercado_pago.client",
            f"{PACKAGE}.payment.stripe.client",
            f"{PACKAGE}.payment.adapters.openpix",
            f"{PACKAGE}.payment.adapters.mercado_pago",
            f"{PACKAGE}.payment.base",
            f"{PACKAGE}.messaging.zap.client",
            f"{PACKAGE}.messaging.zap_ws.stream",
            f"{PACKAGE}.places.google_places.client",
            f"{PACKAGE}.places.gmaps_scraper.client",
            f"{PACKAGE}.scraping.apify.client",
            f"{PACKAGE}.social.linkedin.client",
            f"{PACKAGE}.storage.google_drive.client",
            f"{PACKAGE}.subscriptions.revenuecat.client",
        } <= set(_client_modules())

    def test_every_edge_module_exists_and_needs_a_framework(self) -> None:
        """An edge module that imports clean is a client and leaves the list."""
        errors = blocked_imports(list(EDGE_MODULES))
        assert sorted(errors) == sorted(EDGE_MODULES)
        assert all("blocked:" in error for error in errors.values())


@pytest.mark.parametrize("package", _packages())
def test_every_exported_name_still_resolves(package: str) -> None:
    """Lazy or not, ``from package import name`` works and does not warn."""
    module = importlib.import_module(package)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        unresolved = [name for name in module.__all__ if not hasattr(module, name)]
    assert unresolved == []


class TestLazyExceptions:
    """``integrations/_exceptions.py`` hands out the SDK classes themselves."""

    def test_each_class_is_the_one_the_sdk_exports(self) -> None:
        drifted = [
            name
            for name in _exceptions.__all__
            if getattr(_exceptions, name) is not getattr(sdk_exceptions, name)
        ]
        assert drifted == []

    def test_the_map_and_all_agree(self) -> None:
        assert set(_exceptions._LAZY_ATTRIBUTES) == set(_exceptions.__all__)

    def test_an_unknown_name_raises(self) -> None:
        with pytest.raises(AttributeError, match="no attribute 'NotAnException'"):
            _exceptions.NotAnException  # type: ignore[attr-defined]  # noqa: B018


class TestGuardFires:
    """The probe catches the forms that shipped until 1.9.0."""

    def _errors(self, tmp_path: Path, source: str) -> dict[str, str]:
        """Import a one-module fixture package with the frameworks refused.

        Args:
            tmp_path (Path): Where the package is written.
            source (str): The body of its ``__init__``.

        Returns:
            dict[str, str]: What :func:`blocked_imports` reported.
        """
        package = tmp_path / "fixture_integration"
        package.mkdir()
        (package / "__init__.py").write_text(source, encoding="utf-8")
        return blocked_imports(["fixture_integration"], tmp_path)

    def test_the_eager_openpix_init_is_caught(self, tmp_path: Path) -> None:
        errors = self._errors(
            tmp_path,
            f"from {PACKAGE}.payment.openpix.webhooks import (\n"
            "    OPENPIX_WEBHOOK_PUBLIC_KEY as OPENPIX_WEBHOOK_PUBLIC_KEY,\n"
            ")\n",
        )
        assert "blocked: fastapi" in errors["fixture_integration"]

    def test_an_exception_imported_at_module_level_is_caught(
        self, tmp_path: Path
    ) -> None:
        errors = self._errors(
            tmp_path,
            "from tempest_fastapi_sdk.exceptions.integration import (\n"
            "    GooglePlacesException,\n"
            ")\n",
        )
        assert "blocked: fastapi" in errors["fixture_integration"]

    def test_a_class_read_from_the_lazy_module_at_import_is_caught(
        self, tmp_path: Path
    ) -> None:
        errors = self._errors(
            tmp_path,
            f"from {PACKAGE}._exceptions import GooglePlacesException\n",
        )
        assert "blocked: fastapi" in errors["fixture_integration"]
