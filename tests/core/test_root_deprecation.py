"""What a consumer sees importing a root name outside the core (#1085).

In 1.0.0 ``tempest_fastapi_sdk`` keeps only
``tempest_fastapi_sdk._root_exports.CORE_NAMES``; until then every other
root name still imports, resolves to the same object as its subpackage
path and warns once with :class:`TempestDeprecationWarning` naming the
import to write instead. The registry guard
(``tests/test_deprecation_registry_guard.py``) checks every name; this
module checks the forms a consumer writes.

This file imports deprecated root names on purpose, so it is exempt from
``tests/test_root_import_guard.py``.
"""

from __future__ import annotations

import subprocess
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk.auth import UserAuthService as CanonicalUserAuthService
from tempest_fastapi_sdk.core import TempestDeprecationWarning

ROOT: Path = Path(__file__).resolve().parents[2]
"""Repository root."""

EXPECTED_MESSAGE: str = (
    "tempest_fastapi_sdk.UserAuthService is deprecated since 0.392.0 and is "
    "removed in 1.0.0; use tempest_fastapi_sdk.auth.UserAuthService instead. "
    "Import it with: from tempest_fastapi_sdk.auth import UserAuthService"
)
"""The warning a root import of ``UserAuthService`` emits."""


@pytest.fixture(autouse=True)
def _uncached_root() -> Iterator[None]:
    """Drop the root's cached names around each test.

    The root caches a name in its namespace after the first lookup that
    did not raise, so an earlier test in the same worker would make the
    import here silent.

    Yields:
        None: Control to the test.
    """
    before = set(vars(tempest_fastapi_sdk))
    vars(tempest_fastapi_sdk).pop("UserAuthService", None)
    yield
    for name in set(vars(tempest_fastapi_sdk)) - before:
        vars(tempest_fastapi_sdk).pop(name, None)


class TestOutsideTheCore:
    def test_from_import_warns_once_and_returns_the_same_object(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            from tempest_fastapi_sdk import UserAuthService

        assert UserAuthService is CanonicalUserAuthService
        assert [str(w.message) for w in caught] == [EXPECTED_MESSAGE]
        assert caught[0].category is TempestDeprecationWarning
        assert caught[0].filename == __file__

    def test_attribute_access_warns(self) -> None:
        with pytest.warns(TempestDeprecationWarning, match="tempest_fastapi_sdk.auth"):
            value = tempest_fastapi_sdk.UserAuthService
        assert value is CanonicalUserAuthService

    def test_an_error_filter_raises_on_every_access(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", TempestDeprecationWarning)
            for _ in range(2):
                with pytest.raises(TempestDeprecationWarning):
                    tempest_fastapi_sdk.UserAuthService  # noqa: B018


class TestCore:
    def test_the_core_imports_without_a_warning(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            from tempest_fastapi_sdk import (
                AppException,
                AsyncDatabaseManager,
                BaseController,
                BaseModel,
                BaseRepository,
                BaseResponseSchema,
                BaseSchema,
                BaseService,
                ConflictException,
                Controller,
                ForbiddenException,
                NotFoundException,
                TempestAPIRouter,
                UnauthorizedException,
                register_exception_handlers,
                run_server,
            )

        assert all(
            obj is not None
            for obj in (
                AppException,
                AsyncDatabaseManager,
                BaseController,
                BaseModel,
                BaseRepository,
                BaseResponseSchema,
                BaseSchema,
                BaseService,
                ConflictException,
                Controller,
                ForbiddenException,
                NotFoundException,
                TempestAPIRouter,
                UnauthorizedException,
                register_exception_handlers,
                run_server,
            )
        )

    def test_star_import_does_not_warn(self) -> None:
        """``__all__`` holds only the core, so ``import *`` stays silent."""
        completed = subprocess.run(
            [
                sys.executable,
                "-W",
                "error::DeprecationWarning",
                "-c",
                "from tempest_fastapi_sdk import *",
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=ROOT,
        )
        assert completed.returncode == 0, completed.stderr


class TestOldAliases:
    def test_a_0390_alias_keeps_its_own_message(self) -> None:
        """Run in a fresh interpreter: the alias warns once per process."""
        code = (
            "import warnings\n"
            "with warnings.catch_warnings(record=True) as caught:\n"
            "    warnings.simplefilter('always')\n"
            "    import tempest_fastapi_sdk\n"
            "    tempest_fastapi_sdk.CPF\n"
            "for w in caught:\n"
            "    print(w.category.__name__, w.message)\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            cwd=ROOT,
        )
        assert completed.stdout.splitlines() == [
            "TempestDeprecationWarning tempest_fastapi_sdk.utils.regex.CPF is "
            "deprecated since 0.390.0 and is removed in 1.0.0; use "
            "tempest_fastapi_sdk.utils.regex.CPFField instead."
        ]


CONSUMER: str = """
from tempest_fastapi_sdk import PasswordUtils, UserAuthService

reveal_type(PasswordUtils)
reveal_type(UserAuthService)
"""
"""A 0.x consumer still importing two names from the root."""


class TestTypeCheckers:
    def test_a_root_import_still_type_checks_on_0x(self, tmp_path: Path) -> None:
        """The ``TYPE_CHECKING`` block keeps every name until 1.0.0."""
        from mypy import api as mypy_api

        module = tmp_path / "consumer.py"
        module.write_text(CONSUMER, encoding="utf-8")
        stdout, _stderr, _status = mypy_api.run(
            [
                "--strict",
                "--no-error-summary",
                "--no-color-output",
                "--cache-dir",
                str(tmp_path / ".mypy_cache"),
                str(module),
            ]
        )
        assert "error" not in stdout, stdout
        revealed = [line for line in stdout.splitlines() if "Revealed type" in line]
        assert len(revealed) == 2
        assert all('"Any"' not in line for line in revealed)
