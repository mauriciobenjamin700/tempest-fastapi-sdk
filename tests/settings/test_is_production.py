"""One overridable answer to "is this production" (#1339)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tempest_fastapi_sdk.db import BackupBucketError
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago_simulation import (
    ensure_simulation_allowed,
)
from tempest_fastapi_sdk.settings import (
    BackupSettings,
    BaseAppSettings,
    DatabaseSettings,
    EnvironmentSettings,
    MercadoPagoSettings,
    StorageSettings,
)
from tempest_fastapi_sdk.storage import StorageVisibilityError
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient
from tests.storage._anonymous_store import AnonymousStore, serve

GOOD_STORAGE: dict[str, Any] = {
    "STORAGE_ENDPOINT": "s3.example.com",
    "STORAGE_ACCESS_KEY": "key",
    "STORAGE_SECRET_KEY": "secret",
    "STORAGE_SECURE": True,
}


class Flagged(BackupSettings, StorageSettings, BaseAppSettings):
    """A service that marks production with a flag older than ``ENV``."""

    PRODUCTION: bool = False

    def is_production(self) -> bool:
        """Read the flag.

        Returns:
            bool: The flag.
        """
        return self.PRODUCTION


@pytest.fixture(autouse=True)
def no_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Run without ``ENV`` and away from any ``.env``.

    Args:
        monkeypatch (pytest.MonkeyPatch): Patcher.
        tmp_path (Path): Working directory.
    """
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.chdir(tmp_path)


class TestOverride:
    async def test_exposed_bucket_stops_the_startup(self) -> None:
        settings = Flagged(
            PRODUCTION=True,
            STORAGE_DEFAULT_BUCKET="documents",
            STORAGE_VERIFY_VISIBILITY=True,
            **GOOD_STORAGE,
        )
        with (
            serve(AnonymousStore(readable=["documents"])) as store,
            pytest.raises(StorageVisibilityError, match="documents"),
        ):
            await settings.verify_storage_visibility(store)

    @pytest.mark.parametrize("production", [True, False])
    async def test_unwritable_backup_bucket(
        self, production: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = Flagged(
            PRODUCTION=production,
            BACKUP_ENABLED=True,
            BACKUP_BUCKET="backups",
            **GOOD_STORAGE,
        )
        store = FakeObjectStorageClient()

        async def refuse(*_args: Any, **_options: Any) -> str:
            raise PermissionError("denied")

        monkeypatch.setattr(store, "put_object", refuse)
        if production:
            with pytest.raises(BackupBucketError):
                await settings.verify_backup_bucket(store)
        else:
            assert await settings.verify_backup_bucket(store) is False

    def test_development_values_are_refused(self) -> None:
        with pytest.raises(ValidationError, match="production refuses") as caught:
            Flagged(PRODUCTION=True)
        assert "STORAGE_ACCESS_KEY" in str(caught.value)
        assert "ENV=production" not in str(caught.value)
        assert Flagged().is_production() is False

    def test_it_also_wins_over_env(self) -> None:
        class Both(EnvironmentSettings, Flagged):
            """Composes ``ENV`` and keeps the flag."""

        with pytest.raises(ValidationError, match="production refuses"):
            Both(ENV="development", PRODUCTION=True)
        assert Both(ENV="production", PRODUCTION=False).is_production() is False


class TestDefaultIsUnchanged:
    def test_follows_env(self) -> None:
        class Plain(EnvironmentSettings, DatabaseSettings):
            """Only the SDK's mixins."""

        assert Plain(ENV="test").is_production() is False
        with pytest.raises(ValidationError, match="ENV=production refuses"):
            Plain(ENV="production", DATABASE_URL="sqlite+aiosqlite:///a.db")

    def test_an_env_field_of_its_own_is_still_not_refused(self) -> None:
        class OwnEnv(StorageSettings):
            """Declares ``ENV`` without ``EnvironmentSettings``."""

            ENV: str = "production"

        assert OwnEnv().is_production() is True

    async def test_a_property_of_the_same_name_does_not_break_the_boot(self) -> None:
        """Services had ``is_production`` as a property before the SDK did."""

        class WithProperty(StorageSettings):
            """``ENV`` of its own and a property with the method's name."""

            ENV: str = "production"

            @property
            def is_production(self) -> bool:  # type: ignore[override]
                """Read ``ENV``.

                Returns:
                    bool: Whether it is production.
                """
                return self.ENV == "production"

        settings = WithProperty(
            STORAGE_DEFAULT_BUCKET="documents", STORAGE_VERIFY_VISIBILITY=True
        )
        with (
            serve(AnonymousStore(readable=["documents"])) as store,
            pytest.raises(StorageVisibilityError),
        ):
            await settings.verify_storage_visibility(store)


def test_payment_simulation_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    class Payments(MercadoPagoSettings):
        """Says production while ``ENV`` says development."""

        def is_production(self) -> bool:
            """Answer yes.

            Returns:
                bool: ``True``.
            """
            return True

    monkeypatch.setenv("ENV", "development")
    ensure_simulation_allowed(None, "x")
    monkeypatch.setattr(Payments, "production_violations", lambda _self: [])
    with pytest.raises(RuntimeError, match="is_production"):
        ensure_simulation_allowed(Payments(), "x")
