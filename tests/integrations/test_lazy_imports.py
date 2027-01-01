"""Regression tests ensuring integration clients avoid eager heavy imports."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT: Path = Path(__file__).resolve().parents[2]

LIGHTWEIGHT_CLIENT_MODULES: tuple[str, ...] = (
    "tempest_fastapi_sdk.integrations.identity.keycloak",
    "tempest_fastapi_sdk.integrations.scraping.apify.client",
    "tempest_fastapi_sdk.integrations.subscriptions.revenuecat.client",
    "tempest_fastapi_sdk.integrations.places.google_places.client",
    "tempest_fastapi_sdk.integrations.places.gmaps_scraper.client",
    "tempest_fastapi_sdk.integrations.social.instagram.client",
    "tempest_fastapi_sdk.integrations.social.linkedin.client",
    "tempest_fastapi_sdk.integrations.storage.google_drive.client",
    "tempest_fastapi_sdk.integrations.payment.stripe.client",
    "tempest_fastapi_sdk.integrations.payment.openpix.client",
    "tempest_fastapi_sdk.integrations.payment.mercado_pago.client",
    "tempest_fastapi_sdk.integrations.payment.base",
    "tempest_fastapi_sdk.integrations.messaging.zap.client",
    "tempest_fastapi_sdk.integrations.messaging.zap_ws.stream",
)


@pytest.mark.parametrize("module_name", LIGHTWEIGHT_CLIENT_MODULES)
def test_client_import_does_not_load_fastapi_or_sqlalchemy(module_name: str) -> None:
    """Importing a client must leave fastapi and sqlalchemy out of sys.modules."""
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(REPO_ROOT)!r}); "
        f"import {module_name}; "
        "assert 'fastapi' not in sys.modules, 'fastapi loaded eagerly'; "
        "assert 'sqlalchemy' not in sys.modules, 'sqlalchemy loaded eagerly'"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"Importing {module_name} failed or loaded heavy deps:\n"
        f"STDOUT: {result.stdout}\nSTDERR: {result.stderr}"
    )


def test_integrations_lazy_subpackages_resolve() -> None:
    """Lazy subpackages on integrations and payment resolve on attribute access."""
    import tempest_fastapi_sdk.integrations as integrations
    import tempest_fastapi_sdk.integrations.payment as payment

    assert integrations.payment is payment
    assert hasattr(payment, "openpix")
    assert hasattr(payment, "stripe")
    assert hasattr(payment, "adapters")


def test_provider_lazy_webhook_and_oauth_exports_resolve() -> None:
    """Lazy webhook and OAuth exports remain accessible on provider packages."""
    from tempest_fastapi_sdk.integrations.payment import mercado_pago, openpix, stripe
    from tempest_fastapi_sdk.integrations.storage import google_drive
    from tempest_fastapi_sdk.integrations.subscriptions import revenuecat

    assert hasattr(openpix, "make_openpix_webhook_dependency")
    assert hasattr(mercado_pago, "make_mercado_pago_webhook_dependency")
    assert hasattr(stripe, "make_stripe_webhook_dependency")
    assert hasattr(revenuecat, "make_revenuecat_webhook_router")
    assert hasattr(google_drive, "make_google_drive_connect_router")
