"""``StatusTransitions`` inside the SDK: the refusal is an HTTP exception.

The table itself is tested in ``tempest-common``; here is what the SDK adds.
"""

import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tempest_common.status import InvalidStatusTransitionError

from tempest_fastapi_sdk import ConflictException, register_exception_handlers
from tempest_fastapi_sdk.core import BaseStrEnum, StatusTransitions
from tempest_fastapi_sdk.exceptions import (
    InvalidStatusTransitionException,
    default_message_catalog,
)


class OrderStatusEnum(BaseStrEnum):
    """Statuses of the order used in these tests."""

    PENDING = "pending"
    PAID = "paid"


class OrderStatusException(ConflictException):
    """The refusal of the project's own domain."""

    message: str = "The order cannot change to this status"
    code: str = "ORDER_STATUS"


TABLE: dict[OrderStatusEnum, set[OrderStatusEnum]] = {
    OrderStatusEnum.PENDING: {OrderStatusEnum.PAID}
}


def test_default_refusal_is_the_sdk_exception() -> None:
    """Caught by the SDK's name and by the framework-free one."""
    flow = StatusTransitions(TABLE)

    with pytest.raises(InvalidStatusTransitionException) as caught:
        flow.ensure("paid", "pending")

    assert isinstance(caught.value, InvalidStatusTransitionError)
    assert isinstance(caught.value, ConflictException)
    assert caught.value.details == {
        "current": "paid",
        "target": "pending",
        "allowed": [],
    }


def test_exception_of_the_domain_is_raised_as_is() -> None:
    """``exception=`` takes an ``AppException`` subclass."""
    flow = StatusTransitions(TABLE, exception=OrderStatusException)

    with pytest.raises(OrderStatusException) as caught:
        flow.ensure("paid", "pending")

    assert caught.value.code == "ORDER_STATUS"


@pytest.mark.parametrize(
    ("language", "message"),
    [
        ("pt-BR", "Esta mudança de status não é permitida"),
        ("en-US", "This status change is not allowed"),
    ],
)
def test_route_answers_409_in_the_request_language(language: str, message: str) -> None:
    """The refusal leaves a route as ``409`` with the catalog's message."""
    app = FastAPI()
    register_exception_handlers(app, catalog=default_message_catalog())
    flow = StatusTransitions(TABLE)

    @app.post("/orders/reopen")
    async def reopen() -> None:
        """Try a change the table does not have."""
        flow.ensure(OrderStatusEnum.PAID, OrderStatusEnum.PENDING)

    response = TestClient(app).post(
        "/orders/reopen", headers={"Accept-Language": language}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "INVALID_STATUS_TRANSITION"
    assert response.json()["detail"] == message


def test_refusal_is_the_sdk_exception_before_exceptions_is_imported() -> None:
    """``core.status`` alone registers the class, without loading FastAPI."""
    script = (
        "import enum, sys\n"
        "from tempest_fastapi_sdk.core.status import StatusTransitions\n"
        "assert 'fastapi' not in sys.modules\n"
        "E = enum.Enum('E', {'A': 'a', 'B': 'b'})\n"
        "try:\n"
        "    StatusTransitions({E.A: {E.B}}).ensure('b', 'a')\n"
        "except Exception as error:\n"
        "    print(type(error).__name__, error.status_code)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )

    assert done.stdout.strip() == "InvalidStatusTransitionException 409"
