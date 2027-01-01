"""Guards for the fakes: they have to match the seam they stand in for.

A fake whose signature drifts from its protocol is worse than no fake: the
service under test passes against it and fails against the real provider,
which is the exact failure the fake was adopted to prevent. So every fake is
compared to its seam by ``inspect.signature``, the same way
``tests/integrations/payment/test_contract.py`` compares the real adapters.

The first test is the one that keeps this file honest: a fake added to the
package without an entry in ``SEAMS`` fails here instead of shipping
unchecked.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from tempest_fastapi_sdk.genai.moderation import ModerationBackend
from tempest_fastapi_sdk.genai.ollama import OllamaGenerator
from tempest_fastapi_sdk.genai.rag.search import WebSearchBackend
from tempest_fastapi_sdk.genai.text import TextBackend
from tempest_fastapi_sdk.genai.tool_streaming import ToolStreamingBackend
from tempest_fastapi_sdk.geo.geocoding import GeocodingBackend
from tempest_fastapi_sdk.geo.places import OverpassPlacesBackend, PlacesBackend
from tempest_fastapi_sdk.geo.routing import RoutingBackend
from tempest_fastapi_sdk.integrations.messaging.whatsapp import WhatsAppProvider
from tempest_fastapi_sdk.integrations.messaging.zap import ZapClient
from tempest_fastapi_sdk.integrations.payment import (
    CardProvider,
    PayoutProvider,
    PixProvider,
    PixRefundProvider,
)
from tempest_fastapi_sdk.integrations.places.gmaps_scraper import GmapsScraperClient
from tempest_fastapi_sdk.integrations.scraping.apify import ApifyClient
from tempest_fastapi_sdk.integrations.social.instagram import InstagramClient
from tempest_fastapi_sdk.integrations.social.linkedin import LinkedInClient
from tempest_fastapi_sdk.integrations.subscriptions.revenuecat import RevenueCatClient
from tempest_fastapi_sdk.metrics.redis_latency import LatencyRedisClient
from tempest_fastapi_sdk.privacy import SubjectStorageClient
from tempest_fastapi_sdk.push.dispatcher import PushDispatcher
from tempest_fastapi_sdk.testing import fakes
from tempest_fastapi_sdk.testing.fakes import (
    FakeApifyClient,
    FakeCardProvider,
    FakeEmailUtils,
    FakeGeocodingBackend,
    FakeGmapsScraperClient,
    FakeInstagramClient,
    FakeLinkedInClient,
    FakeModerationBackend,
    FakeObjectStorageClient,
    FakePayoutProvider,
    FakePixProvider,
    FakePlacesBackend,
    FakeProductMetricsRedis,
    FakePushDispatcher,
    FakeRevenueCatClient,
    FakeRoutingBackend,
    FakeStructuredBackend,
    FakeTextBackend,
    FakeToolStreamingBackend,
    FakeWebSearchBackend,
    FakeWhatsAppProvider,
    FakeZapClient,
)
from tempest_fastapi_sdk.utils.email import EmailUtils

SEAMS: list[tuple[type[Any], type[Any]]] = [
    (FakePixProvider, PixProvider),
    (FakePixProvider, PixRefundProvider),
    (FakeCardProvider, CardProvider),
    (FakePayoutProvider, PayoutProvider),
    (FakeTextBackend, TextBackend),
    (FakeToolStreamingBackend, ToolStreamingBackend),
    (FakeModerationBackend, ModerationBackend),
    (FakePushDispatcher, PushDispatcher),
    (FakeGeocodingBackend, GeocodingBackend),
    (FakePlacesBackend, PlacesBackend),
    (FakeRoutingBackend, RoutingBackend),
    (FakeWebSearchBackend, WebSearchBackend),
    (FakeEmailUtils, EmailUtils),
    (FakeObjectStorageClient, SubjectStorageClient),
    (FakeRevenueCatClient, RevenueCatClient),
    (FakeGmapsScraperClient, GmapsScraperClient),
    (FakeApifyClient, ApifyClient),
    (FakeWhatsAppProvider, WhatsAppProvider),
    (FakeInstagramClient, InstagramClient),
    (FakeLinkedInClient, LinkedInClient),
    (FakeProductMetricsRedis, LatencyRedisClient),
]
"""Every fake, beside the seam it stands in for."""

HTTP_API_FAKES: dict[str, str] = {
    "FakeKeycloakServer": "tests/integrations/identity/test_keycloak.py",
    "FakeMercadoPagoOrdersAPI": (
        "tests/integrations/payment/adapters/test_mercado_pago_simulated_flow.py"
    ),
}
"""Fakes that stand in for an HTTP API rather than a Python seam.

There is no protocol to compare signatures against: what such a fake has to
match is the API the real adapter calls. Each one is covered instead by the
file named here, which runs the **real** adapter over it.
"""

FAKE_RECORDS: frozenset[str] = frozenset({"FakeSentMessage"})
"""What a fake records, named ``Fake*`` by the package: it stands in for nothing."""

METHOD_SEAMS: list[tuple[type[Any], type[Any], tuple[str, ...]]] = [
    (
        FakeStructuredBackend,
        OllamaGenerator,
        ("chat_structured", "generate_structured"),
    ),
    (
        FakePlacesBackend,
        OverpassPlacesBackend,
        ("search_bbox", "fetch_tags"),
    ),
    (
        FakeZapClient,
        ZapClient,
        ("send_text", "get_message_media"),
    ),
]
"""Fakes that stand in for some methods of a concrete class.

``StructuredTextBackend`` declares only ``chat_structured`` and leaves out
the ``think``/``truncate`` keywords a route passes to ``OllamaGenerator``.
The fake follows the generator, so it is compared method by method against
it, not against the narrower protocol.
"""


def _protocol_methods(seam: type[Any]) -> list[str]:
    """List the callables a seam requires.

    Args:
        seam (type[Any]): The protocol (or concrete class) being stood in
            for.

    Returns:
        list[str]: Public method names declared directly on the seam.
    """
    return [
        name
        for name, member in vars(seam).items()
        if not name.startswith("_") and callable(member)
    ]


def test_every_exported_fake_has_a_seam() -> None:
    """A fake added without an entry in ``SEAMS`` fails here.

    Without this, the file below silently stops covering the package the day
    someone adds the ninth fake.
    """
    exported = {
        name for name in fakes.__all__ if name.startswith("Fake")
    } - FAKE_RECORDS
    covered = (
        {fake.__name__ for fake, _ in SEAMS}
        | set(HTTP_API_FAKES)
        | {fake.__name__ for fake, _, _ in METHOD_SEAMS}
    )

    assert exported == covered, f"uncovered: {sorted(exported - covered)}"


def test_every_http_api_fake_has_its_coverage_file() -> None:
    """The file named for an HTTP API fake exists and uses the fake.

    Without this, ``HTTP_API_FAKES`` would be a way to exempt a fake from
    the check above by naming any path.
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for name, relative in HTTP_API_FAKES.items():
        source = (root / relative).read_text(encoding="utf-8")
        assert name in source, f"{relative} does not exercise {name}"


@pytest.mark.parametrize(
    "fake,seam",
    SEAMS,
    ids=lambda item: getattr(item, "__name__", ""),
)
def test_fake_implements_every_method_of_its_seam(
    fake: type[Any], seam: type[Any]
) -> None:
    """The fake declares every callable the seam declares."""
    missing = [name for name in _protocol_methods(seam) if not hasattr(fake, name)]

    assert not missing, f"{fake.__name__} is missing {missing}"


@pytest.mark.parametrize(
    "fake,seam",
    SEAMS,
    ids=lambda item: getattr(item, "__name__", ""),
)
def test_fake_signatures_match_their_seam(fake: type[Any], seam: type[Any]) -> None:
    """Parameter names and return annotations agree, method by method.

    Comparing names rather than the whole ``Signature`` is deliberate: the
    seams annotate with strings under ``from __future__ import annotations``,
    so equality on the objects would compare quoting, not shape.
    """
    for name in _protocol_methods(seam):
        expected = inspect.signature(getattr(seam, name))
        actual = inspect.signature(getattr(fake, name))

        assert list(actual.parameters) == list(expected.parameters), (
            f"{fake.__name__}.{name} takes {list(actual.parameters)}, "
            f"{seam.__name__} declares {list(expected.parameters)}"
        )
        assert str(actual.return_annotation) == str(expected.return_annotation), (
            f"{fake.__name__}.{name} returns {actual.return_annotation}, "
            f"{seam.__name__} declares {expected.return_annotation}"
        )


@pytest.mark.parametrize(
    "fake,seam",
    SEAMS,
    ids=lambda item: getattr(item, "__name__", ""),
)
def test_fake_is_async_exactly_where_the_seam_is(
    fake: type[Any], seam: type[Any]
) -> None:
    """A sync stand-in for an async call would block the event loop.

    It would also pass a name-only check, which is why this is separate from
    the signature comparison.
    """
    for name in _protocol_methods(seam):
        seam_is_async = inspect.iscoroutinefunction(getattr(seam, name))
        fake_is_async = inspect.iscoroutinefunction(getattr(fake, name))

        assert seam_is_async == fake_is_async, f"{fake.__name__}.{name}"


@pytest.mark.parametrize(
    "fake,seam,methods",
    METHOD_SEAMS,
    ids=lambda item: getattr(item, "__name__", ""),
)
def test_method_seam_fake_matches_each_method(
    fake: type[Any], seam: type[Any], methods: tuple[str, ...]
) -> None:
    """Parameters, kinds, defaults, return and async-ness agree per method.

    Stricter than the protocol comparison above: kinds and defaults are
    compared too, because the seam is a concrete class whose defaults a
    caller relies on.
    """
    for name in methods:
        expected = inspect.signature(getattr(seam, name))
        actual = inspect.signature(getattr(fake, name))

        assert [(p.name, p.kind, p.default) for p in actual.parameters.values()] == [
            (p.name, p.kind, p.default) for p in expected.parameters.values()
        ], f"{fake.__name__}.{name}{actual} != {seam.__name__}.{name}{expected}"
        assert str(actual.return_annotation) == str(expected.return_annotation)
        assert inspect.iscoroutinefunction(getattr(fake, name))
        assert inspect.iscoroutinefunction(getattr(seam, name))


def test_the_push_fake_declares_the_platforms_attribute() -> None:
    """``PushDispatcher`` requires an attribute, not only methods."""
    dispatcher = FakePushDispatcher()

    assert isinstance(dispatcher.platforms, frozenset)
    assert dispatcher.platforms


def test_the_pix_fake_declares_provider_name() -> None:
    """``PixProvider`` requires ``provider_name`` on the instance."""
    provider = FakePixProvider(provider_name="sandbox")

    assert provider.provider_name == "sandbox"


def test_importing_the_package_does_not_import_every_seam() -> None:
    """The lazy resolution the package docstring claims is real.

    Importing ``testing.fakes`` for a Pix fake must not drag genai, push and
    geo into the process.
    """
    import subprocess
    import sys

    code = (
        "import sys\n"
        "from tempest_fastapi_sdk.testing import fakes\n"
        "prefix = 'tempest_fastapi_sdk.genai'\n"
        "loaded = [m for m in sys.modules if m.startswith(prefix)]\n"
        "print(len(loaded))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "0", result.stdout
