"""Base application settings driven by pydantic-settings."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic._internal._model_construction import ModelMetaclass
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from tempest_fastapi_sdk.settings.env_aliases import (
    ENV_ALIASES_STRICT_VAR as ENV_ALIASES_STRICT_VAR,
)
from tempest_fastapi_sdk.settings.env_aliases import (
    DeprecatedEnvAliasesSettingsSource as DeprecatedEnvAliasesSettingsSource,
)
from tempest_fastapi_sdk.settings.env_aliases import (
    EnvAliasConverter as EnvAliasConverter,
)
from tempest_fastapi_sdk.settings.env_aliases import (
    reject_conflicting_env_aliases as reject_conflicting_env_aliases,
)


class AppSettingsMeta(ModelMetaclass):
    """Metaclass that validates the position of settings bases.

    Every settings mixin the SDK ships subclasses
    :class:`BaseAppSettings`, so C3 linearization forbids
    ``BaseAppSettings`` from preceding a mixin in the base list. Python
    already rejects that, but the message it emits
    (``Cannot create a consistent method resolution order (MRO) for
    bases BaseAppSettings, RedisSettings``) never names the fix, and
    under the pydantic mypy plugin the same line also reports a
    misleading ``[metaclass]`` error. This metaclass pre-checks the base
    ordering and raises an instruction instead.
    """

    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        **kwargs: Any,
    ) -> type:
        """Reject a base that any later base already subclasses.

        Args:
            mcs (type[AppSettingsMeta]): The metaclass itself.
            name (str): Name of the class being created.
            bases (tuple[type, ...]): The declared base classes, in
                declaration order.
            namespace (dict[str, Any]): The class body namespace.
            **kwargs (Any): Extra class-creation keyword arguments,
                forwarded to pydantic's ``ModelMetaclass``.

        Returns:
            type: The created class.

        Raises:
            TypeError: When a base is listed before one of its own
                subclasses. The message names both classes and states
                that the general base must move to the end of the list.
                It keeps the phrase ``method resolution order (MRO)`` so
                code (and searches) keyed on Python's own wording still
                match.
        """
        for index, base in enumerate(bases):
            subclass = next(
                (
                    other
                    for other in bases[index + 1 :]
                    if isinstance(other, type)
                    and other is not base
                    and issubclass(other, base)
                ),
                None,
            )
            if subclass is not None:
                raise TypeError(
                    f"{name}: {base.__name__} must be the LAST base — "
                    f"{subclass.__name__} already subclasses it, so listing "
                    f"{base.__name__} before it is an invalid method "
                    f"resolution order (MRO). Move {base.__name__} to the end "
                    f"of the base list: "
                    f"class {name}({subclass.__name__}, {base.__name__})."
                )
        return super().__new__(mcs, name, bases, namespace, **kwargs)


class BaseAppSettings(BaseSettings, metaclass=AppSettingsMeta):
    """Shared configuration for ``Settings`` classes across projects.

    Provides the canonical pydantic-settings config block; concrete
    projects subclass this and add their domain-specific fields
    (database URLs, secrets, third-party keys, etc.).

    Every SDK settings mixin (``DatabaseSettings``, ``RedisSettings``,
    …) subclasses this class, so a composed ``Settings`` must list
    ``BaseAppSettings`` **last**::

        class Settings(DatabaseSettings, RedisSettings, BaseAppSettings):
            ...

    Listing it earlier is an invalid MRO and fails at class creation
    with the actionable message raised by :class:`AppSettingsMeta`.

    The defaults:

    * ``env_file=".env"`` — load environment variables from a local
      ``.env`` file when present.
    * ``extra="ignore"`` — silently drop unexpected env vars instead
      of raising at startup.
    * ``case_sensitive=True`` — env var names are matched exactly.
    * ``frozen=True`` — settings are immutable after construction.
    * ``str_strip_whitespace=True`` — trim accidental whitespace
      around env values.
    * ``from_attributes=True`` — allow building from objects with
      attribute access (rarely needed for settings, but harmless).
    * ``hide_input_in_errors=True`` — a validation error never echoes
      the input. On a ``BaseSettings`` the input of a model-level error
      is the whole merged environment: without this flag a missing
      required field prints ``input_value={'JWT_SECRET': ...}`` into
      the boot traceback and the container log, and a malformed value
      (a URL carrying a password) is echoed as is. Override it in your
      own ``model_config`` to get the input back.

    Four extension points live here because every mixin and service needs them:

    * :meth:`production_violations` — the cooperative hook
      :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings` calls
      when ``ENV=production``. Each mixin overrides it, calls
      ``super()`` and appends the development values it owns.
    * :meth:`disabled_integrations` — the same cooperative shape, for
      the integrations a ``<NAME>_ENABLED`` flag switched off.
    * :attr:`DEPRECATED_ENV_ALIASES` — 1:1 old-to-new environment
      variable renames collected across the MRO.
      :class:`DeprecatedEnvAliasesSettingsSource` reads the old name
      from both the process environment and ``.env`` without requiring
      ``AliasChoices`` on each field, refuses clashes when old and new
      differ, and emits a ``DeprecationWarning`` plus a structured boot
      log when the old name populates the field.
    * :attr:`DEPRECATED_ENV_CONVERTERS` — canonical name to converter
      function ``(Mapping[str, str]) -> str | None`` for non-1:1
      migrations (unit changes such as days to seconds, or splitting /
      composing variables such as ``REDIS_HOST``/``REDIS_PORT`` into
      ``REDIS_URL``). Collected across the MRO with the same conflict
      check, warning, boot log and ``ENV_ALIASES_STRICT`` enforcement.

    Attributes:
        model_config (SettingsConfigDict): The pydantic-settings
            configuration.
        DEPRECATED_ENV_ALIASES (ClassVar[Mapping[str, str]]): Old
            environment variable name mapped to the canonical name that
            replaced it. Declared per class and collected across the
            whole MRO, so a subclass adds entries without repeating the
            parent's.
        DEPRECATED_ENV_CONVERTERS (ClassVar[Mapping[str, EnvAliasConverter]]):
            Canonical environment variable name mapped to a converter
            function receiving the merged raw environment mapping and
            returning the converted string value or ``None``. Declared
            per class and collected across the whole MRO.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=True,
        frozen=True,
        str_strip_whitespace=True,
        from_attributes=True,
        hide_input_in_errors=True,
    )

    DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {}
    DEPRECATED_ENV_CONVERTERS: ClassVar[Mapping[str, EnvAliasConverter]] = {}

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Keep pydantic-settings' default sources plus deprecated env resolution.

        The source order is pydantic-settings' own (init kwargs, process
        environment, ``.env`` file), followed by
        :class:`DeprecatedEnvAliasesSettingsSource` (which validates
        conflicts, enforces ``ENV_ALIASES_STRICT``, and supplies any
        canonical field not already set from ``DEPRECATED_ENV_ALIASES``
        or ``DEPRECATED_ENV_CONVERTERS``), followed by the secrets
        directory.

        A ``Settings`` class that overrides this hook itself replaces
        the resolution; include
        ``DeprecatedEnvAliasesSettingsSource(settings_cls, (env_settings,
        dotenv_settings))`` in the returned tuple (or call
        ``super().settings_customise_sources(...)``) to keep it.

        Args:
            settings_cls (type[BaseSettings]): The class being built.
            init_settings (PydanticBaseSettingsSource): Keyword
                arguments passed to the constructor.
            env_settings (PydanticBaseSettingsSource): The process
                environment.
            dotenv_settings (PydanticBaseSettingsSource): The ``.env``
                file.
            file_secret_settings (PydanticBaseSettingsSource): The
                secrets directory.

        Returns:
            tuple[PydanticBaseSettingsSource, ...]: The sources in
            priority order, including deprecated alias resolution.

        Raises:
            SettingsError: When a deprecated environment variable or
                converter conflicts with its canonical replacement, or
                when ``ENV_ALIASES_STRICT`` is truthy and any deprecated
                variable or converter matched.
        """
        deprecated_aliases = DeprecatedEnvAliasesSettingsSource(
            settings_cls,
            (env_settings, dotenv_settings),
        )
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            deprecated_aliases,
            file_secret_settings,
        )

    def production_violations(self) -> list[str]:
        """List the development-only values this settings object holds.

        :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings` calls
        this when ``ENV=production`` and refuses to build when the list
        is not empty. The base implementation contributes nothing; each
        SDK mixin overrides it **cooperatively** — call ``super()`` first,
        then append — so a composed ``Settings`` collects the checks of
        every mixin it lists. A service adds its own rule the same way,
        and can drop one it has deliberately accepted by filtering the
        list ``super()`` returns.

        Every entry names the field and the reason, never the value: the
        list ends up in a boot error, and the value is often a secret.

        Returns:
            list[str]: One ``"FIELD: reason"`` entry per violation.
        """
        return []

    def disabled_integrations(self) -> list[str]:
        """List the integrations this settings object switched off.

        The companion of :meth:`production_violations` for deployments
        that ship in phases. A mixin modelling a third-party integration
        (``StorageSettings``, ``EmailSettings``, ``FirebaseSettings``,
        ``RevenueCatSettings``, ``ZapSettings``) declares a ``<NAME>_ENABLED``
        flag; with it off, the mixin's production checks are skipped and its
        name is appended here, so the switch is never invisible: log the list
        at boot, or show it in a readiness detail.

        Composed the same way as :meth:`production_violations` — each
        mixin overrides it **cooperatively**, calls ``super()`` first and
        appends its own name. The base contributes nothing.

        Returns:
            list[str]: Integration names (``"storage"``, ``"email"``,
            ``"firebase"``, ``"revenuecat"``, ``"zap"``), one per switched-off
            mixin.
            The order follows the cooperative ``super()`` chain and is not
            part of the contract — compare as a set. These are the same
            strings an
            :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`
            carries in ``details["integration"]``.
        """
        return []


__all__: list[str] = [
    "ENV_ALIASES_STRICT_VAR",
    "AppSettingsMeta",
    "BaseAppSettings",
    "DeprecatedEnvAliasesSettingsSource",
    "EnvAliasConverter",
    "reject_conflicting_env_aliases",
]
