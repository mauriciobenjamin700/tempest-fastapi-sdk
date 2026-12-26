"""``IMP002`` / ``TST004`` compare origins, and ``LAY005`` (#1295, #1296)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.layer_lint import RULES, lint_layers
from tests.cli._layer_lint_support import _write


def _found(root: Path, code: str) -> list[tuple[str, int, str | None]]:
    """Return ``(file, line, subject)`` for each finding of one rule."""
    return [
        (item.path.name, item.line, item.subject)
        for item in lint_layers(root, rules={code})
    ]


class TestReexportOrigin:
    def test_a_homonymous_package_is_not_the_module(self, tmp_path: Path) -> None:
        _write(tmp_path, "app/api/docs/__init__.py", "from . import admin, legal\n")
        _write(tmp_path, "app/api/docs/admin/__init__.py", "")
        _write(tmp_path, "app/api/docs/admin/legal.py", "TITLE: str = 'x'\n")
        _write(tmp_path, "app/api/docs/legal/__init__.py", "")
        _write(
            tmp_path,
            "app/api/routers/legal.py",
            "from app.api.docs.admin import legal as docs\n",
        )

        assert _found(tmp_path, "IMP002") == []

    def test_a_class_of_another_module_is_not_a_reexport(self, tmp_path: Path) -> None:
        _write(tmp_path, "src/services/__init__.py", "from .a import Page as Page\n")
        _write(tmp_path, "src/services/a.py", "class Page: ...\n")
        _write(tmp_path, "src/services/b.py", "class Page: ...\n")
        _write(tmp_path, "src/main.py", "from src.services.b import Page\n")

        assert _found(tmp_path, "IMP002") == []

    @pytest.mark.parametrize(
        "package",
        [
            "from .orders import Order as Order\n",
            "from .orders import *\n",
            "from src.services.orders.order import Order\n",
        ],
    )
    def test_the_same_object_is_still_reported(
        self, tmp_path: Path, package: str
    ) -> None:
        _write(tmp_path, "src/services/__init__.py", package)
        _write(
            tmp_path,
            "src/services/orders/__init__.py",
            "from .order import Order as Order\n",
        )
        _write(tmp_path, "src/services/orders/order.py", "class Order: ...\n")
        _write(tmp_path, "src/main.py", "from src.services.orders.order import Order\n")

        assert _found(tmp_path, "IMP002") == [("main.py", 1, "Order")]

    def test_a_reexported_module_is_still_reported(self, tmp_path: Path) -> None:
        _write(tmp_path, "src/docs/__init__.py", "from .admin import legal\n")
        _write(tmp_path, "src/docs/admin/__init__.py", "from . import legal\n")
        _write(tmp_path, "src/docs/admin/legal.py", "")
        _write(tmp_path, "src/main.py", "from src.docs.admin import legal\n")

        assert _found(tmp_path, "IMP002") == [("main.py", 1, "legal")]


class TestRandomOrigin:
    @pytest.mark.parametrize(
        ("imports", "value"),
        [
            ("from datetime import time", "time(hour=1)"),
            ("import datetime", "datetime.time(1)"),
            ("from tests.support import token_hex", "token_hex()"),
            ("from tests.support import randint, uniform", "uniform(randint(1), 2)"),
        ],
    )
    def test_a_homonym_passes(self, tmp_path: Path, imports: str, value: str) -> None:
        self._suite(tmp_path, imports, value)

        assert _found(tmp_path, "TST004") == []

    @pytest.mark.parametrize(
        ("imports", "value", "subject"),
        [
            ("from time import time", "time()", "time"),
            ("from time import time as now", "now()", "time"),
            ("import time", "time.time()", "time"),
            ("import random as r", "r.uniform(1, 2)", "uniform"),
            ("from random import randint", "randint(1, 2)", "randint"),
            ("import secrets", "secrets.token_hex()", "token_hex"),
            ("import os", "os.urandom(4)", "urandom"),
            ("import numpy as np", "np.random.uniform()", "uniform"),
        ],
    )
    def test_the_random_one_is_reported(
        self, tmp_path: Path, imports: str, value: str, subject: str
    ) -> None:
        self._suite(tmp_path, imports, value)

        assert _found(tmp_path, "TST004") == [("test_x.py", 4, subject)]

    @staticmethod
    def _suite(root: Path, imports: str, value: str) -> None:
        """Write a project whose suite parametrizes over ``value``."""
        _write(root, "src/__init__.py", "")
        _write(
            root,
            "tests/test_x.py",
            f"{imports}\nimport pytest\n\n"
            f"@pytest.mark.parametrize('value', [5400, {value}])\n"
            "def test_x(value: object) -> None:\n    assert value\n",
        )


class TestLayerConstant:
    @pytest.mark.parametrize(
        "layer", ["services", "controllers", "repositories", "models"]
    )
    def test_every_layer_is_read(self, tmp_path: Path, layer: str) -> None:
        _write(
            tmp_path,
            f"src/{layer}/billing/invoice.py",
            """
            INVOICE_LIMIT: int = 3
            FIRST, SECOND = 1, 2
            type Money = int


            class Invoice: ...
            """,
        )

        assert _found(tmp_path, "LAY005") == [
            ("invoice.py", 1, "INVOICE_LIMIT"),
            ("invoice.py", 2, "FIRST"),
            ("invoice.py", 2, "SECOND"),
            ("invoice.py", 3, "Money"),
        ]

    def test_what_belongs_to_the_module_passes(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            "src/services/billing/invoice.py",
            '''
            """Invoices."""
            import logging
            from typing import TypeVar

            T = TypeVar("T")
            logger: logging.Logger = logging.getLogger(__name__)
            __all__: list[str] = ["InvoiceService"]


            class InvoiceService:
                LIMIT: int = 3
            ''',
        )
        _write(
            tmp_path,
            "src/db/models/users/role.py",
            "import sqlalchemy as sa\n"
            "user_roles = sa.Table('user_roles', metadata)\n"
            "class RoleModel: ...\n",
        )
        _write(tmp_path, "src/services/billing/__init__.py", "LIMIT = 3\n")
        _write(tmp_path, "src/core/constants/billing.py", "LIMIT = 3\n")

        assert _found(tmp_path, "LAY005") == []

    def test_an_exception_is_declared(self, tmp_path: Path) -> None:
        _write(tmp_path, "src/services/billing/invoice.py", "LIMIT = 3\n")
        _write(
            tmp_path,
            "tests/architecture_exceptions.py",
            "ARCHITECTURE_EXCEPTIONS = {\n"
            "    'LAY005 src/services/billing/invoice.py::LIMIT': 'fixed by law',\n"
            "}\n",
        )

        assert _found(tmp_path, "LAY005") == []

    def test_it_enters_as_a_warning(self) -> None:
        assert RULES["LAY005"].severity == "warning"
