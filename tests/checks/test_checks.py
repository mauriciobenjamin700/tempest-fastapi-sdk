"""Tests for the system-check framework and built-in checks."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from tempest_fastapi_sdk.checks import (
    CheckLevelEnum,
    CheckMessage,
    CheckRegistry,
    SystemCheckError,
    check_email_provider,
    check_env_example,
    check_sensitive_path_params,
    error,
    info,
    run_system_checks,
    warning,
)
from tempest_fastapi_sdk.checks.builtins import (
    MIN_SECRET_LENGTH,
    check_bind_host,
    check_cors,
    check_database,
    check_debug,
    check_secrets,
)
from tempest_fastapi_sdk.settings.mixins import (
    DatabaseSettings,
    JWTSettings,
    ServerSettings,
)


class Settings:
    """Attribute bag standing in for a settings object."""

    def __init__(self, **kwargs: Any) -> None:
        self.__dict__.update(kwargs)


class TestCheckMessage:
    def test_is_serious(self) -> None:
        assert error("x").is_serious() is True
        assert warning("x").is_serious() is False
        assert warning("x").is_serious(CheckLevelEnum.WARNING) is True

    def test_str_includes_hint_and_id(self) -> None:
        rendered = str(warning("bad", hint="fix it", id="X001"))
        assert "WARNING" in rendered
        assert "(X001)" in rendered
        assert "HINT: fix it" in rendered


class TestRegistry:
    def test_register_and_run(self) -> None:
        registry = CheckRegistry()

        @registry.check("security")
        def _c(_ctx: Any) -> list[CheckMessage]:
            return [warning("w")]

        assert len(registry.run()) == 1

    def test_tag_filter(self) -> None:
        registry = CheckRegistry()
        registry.register(lambda _c: [info("a")], "security")
        registry.register(lambda _c: [info("b")], "database")

        assert len(registry.run(tags=["security"])) == 1
        assert len(registry.run(tags=["security", "database"])) == 2
        assert len(registry.run(tags=["nope"])) == 0

    def test_context_is_passed(self) -> None:
        registry = CheckRegistry()
        seen: list[Any] = []
        registry.register(lambda ctx: seen.append(ctx) or [])
        sentinel = object()
        registry.run(sentinel)
        assert seen == [sentinel]

    def test_clear(self) -> None:
        registry = CheckRegistry()
        registry.register(lambda _c: [info("a")])
        registry.clear()
        assert registry.run() == []


class TestRunSystemChecks:
    def test_raises_on_error(self) -> None:
        registry = CheckRegistry()
        registry.register(lambda _c: [error("boom")])
        with pytest.raises(SystemCheckError) as exc:
            run_system_checks(registry=registry)
        assert len(exc.value.messages) == 1

    def test_passes_with_only_warnings(self) -> None:
        registry = CheckRegistry()
        registry.register(lambda _c: [warning("meh")])
        messages = run_system_checks(registry=registry)
        assert len(messages) == 1

    def test_custom_fail_level(self) -> None:
        registry = CheckRegistry()
        registry.register(lambda _c: [warning("meh")])
        with pytest.raises(SystemCheckError):
            run_system_checks(registry=registry, fail_level=CheckLevelEnum.WARNING)


class TestBuiltins:
    def test_secrets_empty_and_short_and_ok(self) -> None:
        assert check_secrets(Settings(TOKEN_SECRET="")) != []
        assert check_secrets(Settings(JWT_SECRET="short")) != []
        assert check_secrets(Settings(JWT_SECRET="x" * 40)) == []

    def test_secrets_absent_is_quiet(self) -> None:
        assert check_secrets(Settings()) == []
        assert check_secrets(None) == []

    def test_debug(self) -> None:
        assert check_debug(Settings(DEBUG=True)) != []
        assert check_debug(Settings(DEBUG=False)) == []

    def test_cors_wildcard_with_credentials(self) -> None:
        flagged = Settings(CORS_ORIGINS=["*"], CORS_ALLOW_CREDENTIALS=True)
        assert check_cors(flagged) != []
        # Wildcard without credentials is fine.
        assert check_cors(Settings(CORS_ORIGINS=["*"])) == []
        # Explicit origins with credentials is fine.
        ok = Settings(CORS_ORIGINS=["https://x.com"], CORS_ALLOW_CREDENTIALS=True)
        assert check_cors(ok) == []

    def test_database_sqlite_in_prod(self) -> None:
        prod = Settings(DATABASE_URL="sqlite+aiosqlite:///./db.sqlite3", DEBUG=False)
        assert check_database(prod) != []
        dev = Settings(DATABASE_URL="sqlite+aiosqlite:///./db.sqlite3", DEBUG=True)
        assert check_database(dev) == []
        pg = Settings(DATABASE_URL="postgresql+asyncpg://x", DEBUG=False)
        assert check_database(pg) == []

    def test_bind_host(self) -> None:
        assert check_bind_host(Settings(SERVER_HOST="0.0.0.0")) != []
        assert check_bind_host(Settings(SERVER_HOST="127.0.0.1")) == []


class TestBuiltinsAgainstTheSdkMixins:
    """The checks read the field names the SDK's own mixins declare.

    Every other test in this module feeds the checks a hand-rolled
    attribute bag, which is exactly how ``check_debug`` and
    ``check_database`` shipped broken until v0.272.0: the bag carried a
    ``DEBUG`` the mixins never define, so the suite exercised a shape no
    service composing ``ServerSettings`` ever produces. These tests
    compose the real mixins instead.
    """

    def _settings(self, **overrides: Any) -> Any:
        """Build a settings object out of the real SDK mixins.

        Args:
            **overrides (Any): Field values passed to the constructor,
                which outrank both the environment and the declared
                defaults.

        Returns:
            Any: The composed settings instance.
        """

        class _Settings(ServerSettings, DatabaseSettings, JWTSettings):
            """A service's settings, composed the way the docs prescribe."""

        return _Settings(_env_file=None, **overrides)

    def test_debug_fires_on_server_debug(self) -> None:
        messages = check_debug(self._settings(SERVER_DEBUG=True))

        assert [m.id for m in messages] == ["deployment.I001"]
        assert "SERVER_DEBUG" in messages[0].message

    def test_debug_is_quiet_when_off(self) -> None:
        assert check_debug(self._settings(SERVER_DEBUG=False)) == []

    def test_sqlite_under_debug_is_the_normal_dev_setup(self) -> None:
        """The warning used to fire precisely when debug was on.

        ``not getattr(context, "DEBUG", False)`` is always ``True`` when
        no ``DEBUG`` field exists, so the debug exemption never applied
        and the message contradicted itself.
        """
        settings = self._settings(
            SERVER_DEBUG=True, DATABASE_URL="sqlite+aiosqlite:///./x.db"
        )

        assert check_database(settings) == []

    def test_sqlite_outside_debug_is_flagged(self) -> None:
        settings = self._settings(
            SERVER_DEBUG=False, DATABASE_URL="sqlite+aiosqlite:///./x.db"
        )

        assert [m.id for m in check_database(settings)] == ["database.W001"]

    def test_a_hand_declared_debug_still_counts(self) -> None:
        """A project that declared a bare ``DEBUG`` keeps working."""
        assert check_debug(Settings(DEBUG=True)) != []
        assert check_database(Settings(DATABASE_URL="sqlite://", DEBUG=True)) == []

    def test_the_shipped_jwt_placeholder_is_flagged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The one value guaranteed to be wrong used to be the one that passed.

        ``JWTSettings.JWT_SECRET`` defaults to a 32-character string, so
        it cleared both the empty branch and the length branch.
        """
        monkeypatch.delenv("JWT_SECRET", raising=False)
        settings = self._settings()

        assert len(settings.JWT_SECRET.get_secret_value()) == MIN_SECRET_LENGTH
        assert [m.id for m in check_secrets(settings)] == ["security.W004"]

    def test_a_rotated_secret_is_quiet(self) -> None:
        assert check_secrets(self._settings(JWT_SECRET="x" * 40)) == []

    def test_the_comparison_follows_the_declared_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A changed placeholder stays covered.

        The check reads ``model_fields[name].default`` rather than a copy
        of the literal, so replacing the placeholder does not silently
        retire the warning.
        """
        monkeypatch.delenv("JWT_SECRET", raising=False)

        class _Rotated(JWTSettings):
            JWT_SECRET: str = "some-other-placeholder-of-32-char"

        settings = _Rotated(_env_file=None)

        assert JWTSettings.model_fields["JWT_SECRET"].default != settings.JWT_SECRET
        assert [m.id for m in check_secrets(settings)] == ["security.W004"]

    def test_an_empty_secret_is_still_reported_as_empty(self) -> None:
        """``TOKEN_SECRET`` defaults to ``""`` — W001 outranks W004 there."""
        assert [m.id for m in check_secrets(Settings(TOKEN_SECRET=""))] == [
            "security.W001"
        ]


class TestEmailProviderCheck:
    """``check_email_provider`` flags personal SMTP hosts outside debug mode."""

    def test_personal_smtp_in_production_warns(self) -> None:
        """Cenário: ``SERVER_DEBUG=False`` com ``SMTP_HOST=smtp.gmail.com``.
        Esperado: retorna ``email.W001`` recomendando provedor transacional.
        """
        messages = check_email_provider(
            Settings(SERVER_DEBUG=False, SMTP_HOST="smtp.gmail.com")
        )
        assert [m.id for m in messages] == ["email.W001"]

    def test_personal_smtp_in_debug_is_quiet(self) -> None:
        """Cenário: ``SERVER_DEBUG=True`` com ``SMTP_HOST=smtp.gmail.com``.
        Esperado: nenhum aviso em desenvolvimento.
        """
        assert (
            check_email_provider(
                Settings(SERVER_DEBUG=True, SMTP_HOST="smtp.gmail.com")
            )
            == []
        )

    def test_transactional_smtp_in_production_is_quiet(self) -> None:
        """Cenário: ``SERVER_DEBUG=False`` com host SMTP transacional.
        Esperado: nenhum aviso para provedor transacional.
        """
        assert (
            check_email_provider(
                Settings(
                    SERVER_DEBUG=False,
                    SMTP_HOST="email-smtp.us-east-1.amazonaws.com",
                )
            )
            == []
        )


class TestSensitivePathParamsCheck:
    """``check_sensitive_path_params`` flags secrets and mutating emails in paths."""

    def test_flags_sensitive_and_mutating_email_params(self) -> None:
        """Cenário: rotas com ``{password}``, ``{token}`` e ``PUT .../{email}``.
        Esperado: ambas geram ``security.W005``; ``GET /users/{user_id}`` fica limpa.
        """
        app = FastAPI()

        @app.delete("/user/{password}")
        async def delete_by_password(password: str) -> dict[str, str]:
            return {"p": password}

        @app.put("/user/recover-password/{email}")
        async def recover(email: str) -> dict[str, str]:
            return {"e": email}

        @app.get("/users/{user_id}")
        async def get_user(user_id: str) -> dict[str, str]:
            return {"id": user_id}

        messages = check_sensitive_path_params(app.routes)
        assert len(messages) == 2
        assert all(m.id == "security.W005" for m in messages)

    def test_honours_allowlist(self) -> None:
        """Cenário: rota legada com ``{email}`` listada em ``allowlist``.
        Esperado: nenhum aviso para a rota dispensada.
        """
        app = FastAPI()

        @app.put("/legacy/{email}")
        async def legacy(email: str) -> dict[str, str]:
            return {"e": email}

        assert (
            check_sensitive_path_params(
                app.routes, allowlist=[("PUT", "/legacy/{email}")]
            )
            == []
        )
        assert (
            check_sensitive_path_params(app.routes, allowlist=["/legacy/{email}"]) == []
        )


class TestEnvExampleCheck:
    """``check_env_example`` validates dotenv syntax and drift against Settings."""

    def test_flags_spaces_quotes_and_unknown_keys(self, tmp_path: Path) -> None:
        """Cenário: ``.env.example`` com espaço, aspas e chave desconhecida.
        Esperado: emite ``config.W001``, ``config.W002`` e ``config.W003``.
        """

        class _DemoSettings(BaseModel):
            SMTP_HOST: str = "localhost"
            PORT: int = 8000

        env_file = tmp_path / ".env.example"
        env_file.write_text(
            'SMTP_HOST = "smtp.gmail.com"\nTYPO_KEY=123\nPORT=8000\n',
            encoding="utf-8",
        )
        ids = [m.id for m in check_env_example(env_file, _DemoSettings)]
        assert ids == ["config.W001", "config.W002", "config.W003"]

    def test_clean_env_example_passes(self, tmp_path: Path) -> None:
        """Cenário: ``.env.example`` limpo casando com os campos de ``Settings``.
        Esperado: nenhum aviso.
        """

        class _DemoSettings(BaseModel):
            SMTP_HOST: str = "localhost"
            PORT: int = 8000

        env_file = tmp_path / ".env.example"
        env_file.write_text(
            "# comment\nSMTP_HOST=localhost\nPORT=8000\n",
            encoding="utf-8",
        )
        assert check_env_example(env_file, _DemoSettings) == []
