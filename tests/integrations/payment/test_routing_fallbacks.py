"""``PixProviderRouter(fallbacks=...)`` raises the SDK's exceptions (#1205).

The classification itself is tested in ``tempest-integrations``. What is
asserted here is what a service of the SDK sees: the class it catches, the
HTTP answer, that an ambiguous failure never reaches a second provider, and
that a router without ``fallbacks`` still raises what it always raised.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport
from tempest_integrations.errors import PixCreateUncertainError

from tempest_fastapi_sdk import AppException, register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    PixCreateException,
    PixCreateExhaustedException,
    PixCreateInvalidException,
    PixCreateRejectedException,
    PixCreateUnavailableException,
    PixCreateUncertainException,
)
from tempest_fastapi_sdk.integrations.payment import (
    PixCharge,
    PixChargeRequest,
    PixPayer,
    PixProviderRouter,
)
from tempest_fastapi_sdk.integrations.payment.adapters import MercadoPagoPixProvider
from tempest_fastapi_sdk.testing.fakes import FakePixProvider
from tempest_fastapi_sdk.utils import HTTPClient, RetryPolicy

REQUEST: PixChargeRequest = PixChargeRequest(
    amount_cents=1990,
    reference="order-1",
    payer=PixPayer(name="Ana Souza", email="ana@example.com", tax_id="52998224725"),
)

Handler = Callable[[httpx.Request], httpx.Response]


def _answers(status: int) -> Handler:
    """Build a handler that answers every request with ``status``.

    Args:
        status (int): The HTTP status.

    Returns:
        Handler: The handler.
    """
    return lambda request: httpx.Response(status, json={}, request=request)


def _raises(error: type[httpx.TransportError]) -> Handler:
    """Build a handler that fails every request.

    Args:
        error (type[httpx.TransportError]): What it raises.

    Returns:
        Handler: The handler.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise error("boom", request=request)

    return handler


def _mercado_pago(handler: Handler) -> MercadoPagoPixProvider:
    """Build the real adapter over a transport that never leaves the process.

    Args:
        handler (Handler): Answers the requests.

    Returns:
        MercadoPagoPixProvider: The adapter, one attempt per call.
    """
    return MercadoPagoPixProvider(
        HTTPClient(
            base_url="https://api.example.test",
            transport=httpx.MockTransport(handler),
            retry_policy=RetryPolicy(max_attempts=1),
        )
    )


def _router(handler: Handler) -> tuple[PixProviderRouter, FakePixProvider]:
    """Build a router whose primary is Mercado Pago and fallback a fake.

    Args:
        handler (Handler): Answers Mercado Pago's requests.

    Returns:
        tuple[PixProviderRouter, FakePixProvider]: The router and the
        fallback.
    """
    fallback = FakePixProvider(provider_name="openpix")
    router = PixProviderRouter(
        [_mercado_pago(handler), fallback],
        primary="mercado_pago",
        fallbacks=["openpix"],
    )
    return router, fallback


@pytest.mark.parametrize(
    "handler",
    [_answers(401), _answers(403), _raises(httpx.ConnectError)],
    ids=["401", "403", "connect-error"],
)
async def test_a_proven_failure_goes_to_the_next_provider(handler: Handler) -> None:
    router, fallback = _router(handler)

    charge = await router.create_pix_charge(REQUEST)

    assert charge.provider == "openpix"
    assert charge.maybe_open_at == []
    assert fallback.calls.count("create_pix_charge") == 1


@pytest.mark.parametrize(
    ("handler", "status"),
    [
        (_raises(httpx.ReadTimeout), None),
        (_raises(httpx.RemoteProtocolError), None),
        (_answers(500), 500),
        (_answers(409), 409),
    ],
    ids=["read-timeout", "cut", "500", "409"],
)
async def test_an_ambiguous_failure_is_not_retried_elsewhere(
    handler: Handler, status: int | None
) -> None:
    router, fallback = _router(handler)

    with pytest.raises(PixCreateUncertainException) as caught:
        await router.create_pix_charge(REQUEST)

    assert fallback.calls == []
    assert type(caught.value) is PixCreateUncertainException
    assert caught.value.provider == "mercado_pago"
    assert caught.value.reference == "order-1"
    assert caught.value.upstream_status == status
    assert isinstance(caught.value.__cause__, httpx.HTTPError)


async def test_repeating_at_the_same_provider_answers_the_open_charge() -> None:
    """The recovery the exception tells the caller to do."""
    primary = FakePixProvider(provider_name="mercado_pago")
    fallback = FakePixProvider(provider_name="openpix")
    router = PixProviderRouter(
        [primary, fallback], primary="mercado_pago", fallbacks=["openpix"]
    )
    primary.fail_after_next_create(TimeoutError())
    with pytest.raises(PixCreateUncertainException) as caught:
        await router.create_pix_charge(REQUEST)

    provider = router.provider_for(caught.value.provider)
    first = await provider.create_pix_charge(REQUEST)
    second = await provider.create_pix_charge(REQUEST)

    assert first.provider_charge_id == second.provider_charge_id
    assert fallback.calls == []


async def test_refused_data_is_not_sent_to_another_provider() -> None:
    router, fallback = _router(_answers(400))

    with pytest.raises(PixCreateInvalidException) as caught:
        await router.create_pix_charge(REQUEST)

    assert caught.value.status_code == 422
    assert fallback.calls == []


async def test_when_all_fail_the_error_keeps_each_cause() -> None:
    router, fallback = _router(_answers(401))
    refusal = PixCreateUnavailableException.build("openpix", "order-1")
    fallback.fail_next(refusal)

    with pytest.raises(PixCreateExhaustedException) as caught:
        await router.create_pix_charge(REQUEST)

    rejected, unavailable = caught.value.failures
    assert type(rejected) is PixCreateRejectedException
    assert isinstance(rejected.__cause__, httpx.HTTPStatusError)
    assert unavailable is refusal
    assert caught.value.details["providers"] == ["mercado_pago", "openpix"]
    assert isinstance(caught.value.__cause__, ExceptionGroup)
    assert caught.value.__cause__.exceptions == (rejected, unavailable)


async def test_going_on_after_an_ambiguous_failure_is_opt_in() -> None:
    fallback = FakePixProvider(provider_name="openpix")
    router = PixProviderRouter(
        [_mercado_pago(_answers(500)), fallback],
        primary="mercado_pago",
        fallbacks=["openpix"],
        fallback_on_uncertain=True,
    )

    charge = await router.create_pix_charge(REQUEST)

    assert charge.provider == "openpix"
    assert charge.maybe_open_at == ["mercado_pago"]


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (_answers(401), httpx.HTTPStatusError),
        (_answers(500), httpx.HTTPStatusError),
        (_raises(httpx.ReadTimeout), httpx.ReadTimeout),
        (_raises(httpx.ConnectError), httpx.ConnectError),
    ],
    ids=["401", "500", "read-timeout", "connect-error"],
)
async def test_without_fallbacks_the_old_except_still_catches(
    handler: Handler, expected: type[httpx.HTTPError]
) -> None:
    """The code written before ``fallbacks`` existed sees the same class."""
    router = PixProviderRouter([_mercado_pago(handler)], primary="mercado_pago")

    with pytest.raises(expected) as caught:
        await router.create_pix_charge(REQUEST)

    assert type(caught.value) is expected


@pytest.mark.parametrize(
    "sdk_class",
    [
        PixCreateExhaustedException,
        PixCreateInvalidException,
        PixCreateRejectedException,
        PixCreateUnavailableException,
        PixCreateUncertainException,
    ],
)
def test_one_except_covers_the_hierarchy(sdk_class: type[PixCreateException]) -> None:
    assert issubclass(sdk_class, PixCreateException)
    assert issubclass(sdk_class, AppException)
    assert type(sdk_class.build("p", "r")) is sdk_class


async def test_the_handler_answers_the_envelope() -> None:
    """Uncaught, it is a 502 with the SDK's body, not a bare 500."""
    router, _ = _router(_raises(httpx.ReadTimeout))
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/charges")
    async def create() -> PixCharge:
        return await router.create_pix_charge(REQUEST)

    async with httpx.AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/charges")

    assert response.status_code == 502
    assert response.json() == {
        "detail": PixCreateUncertainError.message,
        "code": "PIX_CREATE_UNCERTAIN",
        "details": {
            "provider": "mercado_pago",
            "reference": "order-1",
            "upstream_status": None,
        },
    }
