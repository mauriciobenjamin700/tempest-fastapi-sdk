"""What a consumer sees importing from the 1.0 root (#1085).

Since 1.0.0 ``tempest_fastapi_sdk`` resolves only the core
(``tempest_fastapi_sdk._root_exports.CORE_NAMES``); the ~890 other names it
resolved through 0.x, with a ``TempestDeprecationWarning`` since 0.392.0,
are imported from the subpackage of their domain. The registry guard
(``tests/test_deprecation_registry_guard.py``) checks every name; this
module checks the forms a consumer writes, at runtime and under
``mypy --strict``.

This file imports removed root names on purpose, so it is exempt from
``tests/test_root_import_guard.py``.
"""

from __future__ import annotations

import subprocess
import sys
import warnings
from pathlib import Path

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk._root_exports import MIGRATION_GUIDE_URL
from tests._mypy_cache import mypy_cache

ROOT: Path = Path(__file__).resolve().parents[2]
"""Repository root."""


class TestOutsideTheCore:
    def test_from_import_raises_import_error(self) -> None:
        with pytest.raises(ImportError, match="cannot import name 'UserAuthService'"):
            from tempest_fastapi_sdk import UserAuthService  # noqa: F401

    def test_attribute_access_points_at_the_guide(self) -> None:
        with pytest.raises(AttributeError) as caught:
            tempest_fastapi_sdk.UserAuthService  # noqa: B018
        assert "'UserAuthService'" in str(caught.value)
        assert "tempest_fastapi_sdk.<domain>" in str(caught.value)
        assert MIGRATION_GUIDE_URL in str(caught.value)

    def test_hasattr_answers_false(self) -> None:
        assert not hasattr(tempest_fastapi_sdk, "UserAuthService")

    def test_a_private_name_keeps_the_plain_message(self) -> None:
        with pytest.raises(AttributeError) as caught:
            tempest_fastapi_sdk._not_there  # noqa: B018
        assert str(caught.value) == (
            "module 'tempest_fastapi_sdk' has no attribute '_not_there'"
        )

    def test_the_subpackage_import_works(self) -> None:
        from tempest_fastapi_sdk.auth import UserAuthService

        assert UserAuthService.__name__ == "UserAuthService"

    def test_a_submodule_is_still_an_attribute(self) -> None:
        assert tempest_fastapi_sdk.db.BaseModel is tempest_fastapi_sdk.BaseModel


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


REMOVED_CONSUMER: str = """
from tempest_fastapi_sdk import PasswordUtils, UserAuthService
"""
"""A 0.x consumer still importing two names from the root."""

MIGRATED_CONSUMER: str = """
from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.utils import PasswordUtils

reveal_type(BaseModel)
reveal_type(PasswordUtils)
reveal_type(UserAuthService)
"""
"""The same consumer after the migration, plus one core name."""


@pytest.fixture(scope="module")
def mypy_output(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[str]]:
    """Run ``mypy --strict`` once over both consumer modules.

    One run instead of one per test: a cold mypy over the SDK takes about a
    minute.

    Args:
        tmp_path_factory (pytest.TempPathFactory): Where to write the
            modules and the cache.

    Returns:
        dict[str, list[str]]: mypy's output lines, by module stem
        (``removed``, ``migrated``).
    """
    from mypy import api as mypy_api

    directory = tmp_path_factory.mktemp("consumers")
    (directory / "removed.py").write_text(REMOVED_CONSUMER, encoding="utf-8")
    (directory / "migrated.py").write_text(MIGRATED_CONSUMER, encoding="utf-8")
    stdout, _stderr, _status = mypy_api.run(
        [
            "--strict",
            "--no-error-summary",
            "--no-color-output",
            "--cache-dir",
            str(mypy_cache("root-surface")),
            str(directory / "removed.py"),
            str(directory / "migrated.py"),
        ]
    )
    lines: dict[str, list[str]] = {"removed": [], "migrated": []}
    for line in stdout.splitlines():
        stem = Path(line.partition(":")[0]).stem
        if stem in lines:
            lines[stem].append(line)
    return lines


class TestTypeCheckers:
    def test_a_removed_root_import_is_an_error(
        self, mypy_output: dict[str, list[str]]
    ) -> None:
        stdout = "\n".join(mypy_output["removed"])
        for name in ("PasswordUtils", "UserAuthService"):
            assert f'Module "tempest_fastapi_sdk" has no attribute "{name}"' in stdout

    def test_the_migrated_imports_are_typed(
        self, mypy_output: dict[str, list[str]]
    ) -> None:
        lines = mypy_output["migrated"]
        assert not any("error" in line for line in lines), lines
        revealed = [line for line in lines if "Revealed type" in line]
        assert len(revealed) == 3
        assert all('"Any"' not in line for line in revealed)
