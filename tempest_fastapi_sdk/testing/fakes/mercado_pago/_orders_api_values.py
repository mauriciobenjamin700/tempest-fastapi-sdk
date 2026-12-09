"""Value helpers behind the fake Mercado Pago Orders API.

Split out of :mod:`tempest_fastapi_sdk.testing.fakes.mercado_pago.orders_api`,
which re-exports :data:`DEFAULT_PIX_EXPIRATION` and :class:`FakeOrdersSnapshot`;
import them from there. Holds the error the handler answers with, the
timestamp and ISO 8601 duration helpers and the frozen snapshot of the
fake's state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx

DEFAULT_PIX_EXPIRATION: Final[timedelta] = timedelta(hours=24)
"""How long a Pix order lives without ``expiration_time``.

Observed in the sandbox (``pix_get_paid.json``): ``date_of_expiration`` is
the creation plus 24 hours when the create sends no ``expiration_time``.
"""

_DURATION: Final[re.Pattern[str]] = re.compile(
    r"^PT(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?$"
)
"""ISO 8601 durations, as a Pix ``expiration_time`` was accepted (``PT60S``)."""


class _APIError(Exception):
    """An error answer the simulated API gives.

    Attributes:
        status (int): The HTTP status.
        code (str): ``errors[0].code``.
        message (str): ``errors[0].message``.
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        """Store the answer.

        Args:
            status (int): The HTTP status.
            code (str): The error code.
            message (str): The error message.
        """
        super().__init__(f"{status} {code}: {message}")
        self.status: int = status
        self.code: str = code
        self.message: str = message

    def response(self) -> httpx.Response:
        """Render the answer as Mercado Pago shapes errors.

        Returns:
            httpx.Response: ``{"errors": [{"code", "message"}]}`` with the
            status.
        """
        return httpx.Response(
            self.status,
            json={"errors": [{"code": self.code, "message": self.message}]},
        )


def _iso(moment: datetime) -> str:
    """Write a timestamp as the API writes one.

    Args:
        moment (datetime): An aware datetime.

    Returns:
        str: ISO 8601 with milliseconds and ``Z``.
    """
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _duration(value: object) -> timedelta:
    """Read a Pix ``expiration_time``.

    Args:
        value (object): The field as sent, or ``None``.

    Returns:
        timedelta: The duration; :data:`DEFAULT_PIX_EXPIRATION` when absent.

    Raises:
        _APIError: ``400`` when present and not a ``PT…`` duration (assumed
            answer; the sandbox was only sent valid ones).
    """
    if value is None:
        return DEFAULT_PIX_EXPIRATION
    found = _DURATION.match(value) if isinstance(value, str) else None
    if found is None or not any(found.groupdict().values()):
        raise _APIError(400, "invalid_expiration_time", f"{value!r}")
    parts = {name: int(amount or 0) for name, amount in found.groupdict().items()}
    return timedelta(hours=parts["h"], minutes=parts["m"], seconds=parts["s"])


@dataclass(frozen=True, slots=True)
class FakeOrdersSnapshot:
    """The durable part of a :class:`FakeMercadoPagoOrdersAPI`'s state.

    What :meth:`FakeMercadoPagoOrdersAPI.snapshot` reads and
    :meth:`FakeMercadoPagoOrdersAPI.restore` writes back: the orders, the
    idempotency replies and the id counter. The one-shot test switches
    (:meth:`~FakeMercadoPagoOrdersAPI.decline_next_card`,
    :meth:`~FakeMercadoPagoOrdersAPI.lose_next_answer`) and ``calls`` are
    left out: they steer a single test, not the orders a service is waiting
    on.

    Attributes:
        orders (dict[str, dict[str, Any]]): Every order by id, oldest first.
        replies (dict[str, tuple[str, bytes, int, Any]]): Per
            ``X-Idempotency-Key``: the route, the request body, the status
            and the JSON answer replayed for a retry.
        instance (str): The per-simulator part of minted ids.
        minted (int): How many ids were minted; restored, the next id
            continues the sequence instead of reusing one.
    """

    orders: dict[str, dict[str, Any]]
    replies: dict[str, tuple[str, bytes, int, Any]]
    instance: str
    minted: int
