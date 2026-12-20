"""``orderable_columns`` and ``max_page_size`` on the pagination filters.

Issue #295: ``order_by`` was a free ``str`` and ``page_size`` had no ceiling,
so a public listing was a sort oracle and a single request could read the
whole table. These tests pin the schema half of the fix, at the model and
through FastAPI (both ``Depends()`` and ``Annotated[..., Query()]``), since
the ceiling only protects anything if it survives into the query parameter.
"""

from __future__ import annotations

from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, Query
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    OrderByNotAllowedException,
    ValidationException,
)
from tempest_fastapi_sdk.schemas import (
    BasePaginationFilterSchema,
    CursorPaginationFilterSchema,
)


class _ProducerFilter(BasePaginationFilterSchema):
    orderable_columns = frozenset({"created_at", "name"})
    max_page_size = 200


class _CursorFilter(CursorPaginationFilterSchema):
    orderable_columns = frozenset({"created_at", "score"})
    max_limit = 50


class TestOrderableColumns:
    def test_unlisted_column_is_refused(self) -> None:
        with pytest.raises(OrderByNotAllowedException) as exc:
            _ProducerFilter(order_by="wallet")
        assert isinstance(exc.value, ValidationException)
        assert exc.value.status_code == 422
        assert exc.value.code == "ORDER_BY_NOT_ALLOWED"
        assert exc.value.field == "order_by"
        assert exc.value.details == {
            "order_by": "wallet",
            "allowed": ["created_at", "name"],
        }

    @pytest.mark.parametrize(
        "column",
        ["hashed_password", "wallet", "cpf_cnpj", "email", "id", "Name"],
    )
    def test_refusal_never_lists_a_column_outside_the_set(self, column: str) -> None:
        with pytest.raises(OrderByNotAllowedException) as exc:
            _ProducerFilter(order_by=column)
        assert set(exc.value.details["allowed"]) <= _ProducerFilter.orderable_columns


class TestCursorFilter:
    def test_unlisted_order_by_is_refused(self) -> None:
        with pytest.raises(OrderByNotAllowedException) as exc:
            _CursorFilter(order_by="hashed_password")
        assert exc.value.details["allowed"] == ["created_at", "score"]


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/depends")
    def by_depends(f: _ProducerFilter = Depends()) -> dict[str, Any]:
        return f.get_pagination_conditions()

    @app.get("/query")
    def by_query(f: Annotated[_ProducerFilter, Query()]) -> dict[str, Any]:
        return f.get_pagination_conditions()

    return TestClient(app, raise_server_exceptions=False)


class TestThroughFastAPI:
    @pytest.mark.parametrize("path", ["/depends", "/query"])
    def test_unlisted_order_by_answers_422_with_only_the_set(
        self, client: TestClient, path: str
    ) -> None:
        response = client.get(path, params={"order_by": "hashed_password"})
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "ORDER_BY_NOT_ALLOWED"
        assert body["field"] == "order_by"
        assert body["details"] == {
            "order_by": "hashed_password",
            "allowed": ["created_at", "name"],
        }

    @pytest.mark.parametrize("path", ["/depends", "/query"])
    def test_page_size_above_the_ceiling_is_422(
        self, client: TestClient, path: str
    ) -> None:
        response = client.get(path, params={"page_size": 201})
        assert response.status_code == 422
        assert response.json()["detail"][0]["type"] == "less_than_equal"
        assert client.get(path, params={"page_size": 200}).status_code == 200

    @pytest.mark.parametrize("path", ["/depends", "/query"])
    def test_openapi_publishes_the_maximum(self, client: TestClient, path: str) -> None:
        parameters = client.app.openapi()["paths"][path]["get"]["parameters"]  # type: ignore[attr-defined]
        page_size = next(p for p in parameters if p["name"] == "page_size")
        assert page_size["schema"]["maximum"] == 200
