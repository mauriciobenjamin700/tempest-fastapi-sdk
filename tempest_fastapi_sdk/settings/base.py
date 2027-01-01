"""Base application settings driven by pydantic-settings."""

from __future__ import annotations

import io
import os
import re
import uuid
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, Self

from dotenv import dotenv_values
from pydantic import model_validator
from pydantic._internal._model_construction import ModelMetaclass
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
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

_SINGLE_QUOTED_BINDING: re.Pattern[str] = re.compile(
    r"\s*(?:export[^\S\r\n]+)?(?:'[^']+'|[^=#\s]+)[^\S\r\n]*=[^\S\r\n]*'"
)
"""Match the start of a ``.env`` binding whose value is single-quoted.

Mirrors python-dotenv's own grammar (``_export``, ``_single_quoted_key``,
``_unquoted_key``, ``_equal_sign``), unchanged from 0.21.0 through 1.2.3,
applied to ``Binding.original.string``.
"""

_INTERPOLATION_START: str = "${"
"""The token python-dotenv expands: ``${NAME}`` or ``${NAME:-default}``."""


def _read_dotenv_shell_quoted(
    path: Path, encoding: str | None
) -> dict[str, str | None] | None:
    """Read one ``.env`` file, leaving single-quoted values uninterpolated.

    python-dotenv expands ``${NAME}`` in every value, single-quoted ones
    included, so ``DB_PASSWORD='pa${ss}word'`` loads as ``paword``. In a
    shell single quotes disable expansion; this reader restores that rule.
    Each ``${`` inside a single-quoted binding is replaced by a random
    placeholder before python-dotenv reads the text, and put back in every
    key and value afterwards. Double-quoted and unquoted values are still
    expanded by python-dotenv, and a double-quoted ``"${DB_PASSWORD}"``
    receives the literal value, as in a shell.

    Args:
        path (Path): The ``.env`` file.
        encoding (str | None): The file encoding; ``None`` means UTF-8,
            as in pydantic-settings.

    Returns:
        dict[str, str | None] | None: The values as ``dotenv_values``
        returns them, or ``None`` when no single-quoted value contains
        ``${`` and python-dotenv's own result is already right.
    """
    from dotenv.parser import parse_stream

    text: str = path.read_text(encoding=encoding or "utf8")
    placeholder: str = f"\x00{uuid.uuid4().hex}\x00"
    pieces: list[str] = []
    protected: bool = False
    for binding in parse_stream(io.StringIO(text)):
        piece: str = binding.original.string
        if (
            binding.value is not None
            and _INTERPOLATION_START in binding.value
            and _SINGLE_QUOTED_BINDING.match(piece)
        ):
            piece = piece.replace(_INTERPOLATION_START, placeholder)
            protected = True
        pieces.append(piece)
    if not protected:
        return None
    values: dict[str, str | None] = dotenv_values(
        stream=io.StringIO("".join(pieces)), interpolate=True
    )
    return {
        key.replace(placeholder, _INTERPOLATION_START): (
            None if value is None else value.replace(placeholder, _INTERPOLATION_START)
        )
        for key, value in values.items()
    }


def _shell_quoted_dotenv_vars(
    source: DotEnvSettingsSource,
) -> Mapping[str, str | None] | None:
    """Re-read a dotenv source's files with shell single-quote semantics.

    pydantic-settings loads ``env_vars`` while constructing the source, so
    by the time :meth:`BaseAppSettings.settings_customise_sources` runs
    the files were already read with every ``${`` expanded. This walks
    the same ``env_file`` list the same way (later files override earlier
    ones, missing files are skipped) through
    :func:`_read_dotenv_shell_quoted`, and applies pydantic-settings' own
    key/``None`` normalisation.

    A FIFO among the files cannot be read twice, so the source is then left
    as pydantic-settings loaded it.

    Args:
        source (DotEnvSettingsSource): The ``.env`` source pydantic-settings
            built.

    The reader relies on two private helpers,
    ``dotenv.parser.parse_stream`` and
    ``pydantic_settings.sources.utils.parse_env_vars``, imported here and
    not at module level: a release of either library that moves them makes
    this re-read warn and step aside, leaving python-dotenv's expansion in
    place, instead of breaking ``import tempest_fastapi_sdk``.

    Returns:
        Mapping[str, str | None] | None: The corrected ``env_vars``, or
        ``None`` when nothing differs (no single-quoted ``${``), a FIFO
        prevents the re-read, or the private helpers are unavailable.
    """
    try:
        from dotenv.parser import parse_stream  # noqa: F401
        from pydantic_settings.sources.utils import parse_env_vars
    except ImportError as error:
        warnings.warn(
            "tempest_fastapi_sdk could not keep single-quoted ${...} literal "
            f"in .env files ({error}); values are expanded as python-dotenv "
            "does.",
            RuntimeWarning,
            stacklevel=2,
        )
        return None
    env_files = source.env_file
    if env_files is None:
        return None
    if isinstance(env_files, (str, os.PathLike)):
        env_files = [env_files]
    file_vars_by_path: list[tuple[Path, dict[str, str | None] | None]] = []
    for env_file in env_files:
        path: Path = Path(env_file).expanduser()
        if path.is_fifo():
            return None
        if path.is_file():
            file_vars_by_path.append(
                (path, _read_dotenv_shell_quoted(path, source.env_file_encoding))
            )
    if all(file_vars is None for _, file_vars in file_vars_by_path):
        return None
    merged: dict[str, str | None] = {}
    for path, file_vars in file_vars_by_path:
        raw: Mapping[str, str | None] = (
            file_vars
            if file_vars is not None
            else dotenv_values(path, encoding=source.env_file_encoding or "utf8")
        )
        merged.update(
            parse_env_vars(
                raw,
                source.case_sensitive,
                source.env_ignore_empty,
                source.env_parse_none_str,
            )
        )
    return merged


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


def env_is_production(settings: object) -> bool:
    """Tell whether an object's ``ENV`` says production.

    Args:
        settings (object): The settings.

    Returns:
        bool: ``True`` when it has an ``ENV`` equal to ``"production"``.
    """
    return getattr(settings, "ENV", None) == "production"


def in_production(settings: object) -> bool:
    """Ask a settings object whether production gates apply.

    Calls ``is_production()`` when it is callable. A service may have named a
    property or a field ``is_production`` before the SDK had the method, and
    calling its ``bool`` would stop the boot, so ``ENV`` answers then.

    Args:
        settings (object): The settings, of any class.

    Returns:
        bool: Whether the gates apply.
    """
    answer = getattr(settings, "is_production", None)
    return bool(answer()) if callable(answer) else env_is_production(settings)


def refuse_production_violations(settings: BaseAppSettings) -> None:
    """Refuse settings that hold development values in production.

    Args:
        settings (BaseAppSettings): The settings being built.

    Raises:
        ValueError: When :func:`in_production` is true and
            ``production_violations()`` returns entries. Pydantic wraps it in
            a ``ValidationError``.
    """
    if not in_production(settings):
        return
    violations = settings.production_violations()
    if violations:
        source = "ENV=production" if env_is_production(settings) else "production"
        raise ValueError(
            f"{source} refuses development values:\n- "
            + "\n- ".join(sorted(violations))
        )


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
      ``.env`` file when present. Interpolation follows the shell: a
      single-quoted value (``DB_PASSWORD='pa${ss}word'``) stays literal,
      while double-quoted and unquoted values still expand ``${NAME}``
      as python-dotenv does. Process environment variables are never
      expanded.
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

    Five extension points live here because every mixin and service needs them:

    * :meth:`is_production` — whether the production-only gates apply.
      Override it in a service that marks production with something other
      than ``ENV``.

    * :meth:`production_violations` — the cooperative hook
      :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings` calls
      in production. Each mixin overrides it, calls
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
    * :attr:`REMOVED_ENV_VARS` — old names the class no longer reads at
      all, mapped to their replacement. Setting one, in the process
      environment or ``.env``, refuses to build with a ``SettingsError``
      naming the rename (never the value): once an alias is dropped, a
      deploy still carrying only the old name would otherwise boot on the
      field's default without a word.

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
        REMOVED_ENV_VARS (ClassVar[Mapping[str, str]]): Environment
            variable name the class stopped reading, mapped to the name
            that replaced it. Declared per class and collected across the
            whole MRO.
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
    REMOVED_ENV_VARS: ClassVar[Mapping[str, str]] = {}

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

        The ``.env`` source is re-read so that single-quoted values are
        not interpolated (``'pa${ss}word'`` stays literal; python-dotenv
        alone loads it as ``paword``). Double-quoted and unquoted values
        keep python-dotenv's ``${NAME}`` expansion. A FIFO ``env_file``
        cannot be read twice and keeps python-dotenv's result.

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
            SettingsError: When a variable of :attr:`REMOVED_ENV_VARS` is
                set, when a deprecated environment variable or converter
                conflicts with its canonical replacement, or
                when ``ENV_ALIASES_STRICT`` is truthy and any deprecated
                variable or converter matched.
        """
        if isinstance(dotenv_settings, DotEnvSettingsSource):
            shell_quoted = _shell_quoted_dotenv_vars(dotenv_settings)
            if shell_quoted is not None:
                dotenv_settings.env_vars = shell_quoted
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

    def is_production(self) -> bool:
        """Tell whether the production-only gates apply to these settings.

        Every gate of the SDK's mixins asks it: the refusal of development
        values (:meth:`production_violations`), ``verify_storage_visibility()``
        and ``verify_backup_bucket()``. Override it once in a service that
        marks production its own way::

            class Settings(StorageSettings, BaseAppSettings):
                PRODUCTION: bool = False

                def is_production(self) -> bool:
                    return self.PRODUCTION

        The override needs no ``EnvironmentSettings``. It must be a method: a
        property or a field of this name, which a service may have had before
        this method existed, is not called, and ``ENV`` decides.

        Returns:
            bool: ``True`` when ``ENV`` is ``"production"``.
        """
        return env_is_production(self)

    @model_validator(mode="after")
    def _enforce_overridden_production(self) -> Self:
        """Run the production refusal for a class that overrides the answer.

        ``EnvironmentSettings`` runs it for the classes that compose it. This
        covers the others, and only when they override :meth:`is_production`:
        a class with an ``ENV`` field of its own was never refused.

        Returns:
            Self: The validated settings, unchanged.

        Raises:
            ValueError: When :meth:`production_violations` returns entries.
        """
        overridden = type(self).is_production is not BaseAppSettings.is_production
        if overridden and callable(self.is_production):
            refuse_production_violations(self)
        return self

    def production_violations(self) -> list[str]:
        """List the development-only values this settings object holds.

        :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings` calls
        this when :meth:`is_production` is true and refuses to build when
        the list is not empty. A class without it that overrides
        :meth:`is_production` is refused the same way.

        The base implementation contributes nothing; each SDK mixin overrides
        it **cooperatively** — call ``super()`` first, then append — so a
        composed ``Settings`` collects the checks of every mixin it lists. A
        service adds its own rule the same way, and can drop one it has
        deliberately accepted by filtering the list ``super()`` returns.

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
