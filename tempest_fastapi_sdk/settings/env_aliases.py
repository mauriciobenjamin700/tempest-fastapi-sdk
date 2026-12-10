"""Deprecated and removed environment variables, converters and strict mode."""

from __future__ import annotations

import logging
import warnings
from collections.abc import Callable, ItemsView, Iterator, Mapping, Sequence, ValuesView
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, TypeAlias

from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsError,
)
from pydantic_settings.sources.types import EnvNoneType

from tempest_fastapi_sdk.core.deprecation import (
    SDK_ENV_ALIASES_REMOVED_IN,
    TempestDeprecationWarning,
)

ENV_ALIASES_STRICT_VAR: str = "ENV_ALIASES_STRICT"
"""Environment variable that turns any deprecated env alias or converter match
into a startup ``SettingsError``."""

EnvAliasConverter: TypeAlias = Callable[[Mapping[str, str]], str | None]
"""Converter producing one canonical env string from the merged raw environment.

Receives a read-only ``Mapping[str, str]`` containing the process environment
merged over ``.env`` (process values win) and returns either the string value
for the canonical field or ``None`` when no legacy variable matched.
"""

_TRUTHY_ENV_VALUES: frozenset[str] = frozenset({"1", "true", "t", "yes", "y", "on"})
"""Case-insensitive string values accepted as truthy for ``ENV_ALIASES_STRICT``."""

_ALIAS_WARNING_STACKLEVEL: int = 5
"""``stacklevel`` pointing alias deprecation warnings at the ``Settings()`` call."""

_settings_logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.settings")
"""Logger used for deprecated environment variable notices at boot."""


class _CaseInsensitiveEnvMapping(Mapping[str, str]):
    """Read-only case-insensitive view over merged environment variables.

    Used when a settings source runs with ``case_sensitive=False`` so
    converters calling ``env.get("REDIS_HOST")`` match the lowercased keys
    held by ``EnvSettingsSource``.
    """

    def __init__(self, data: Mapping[str, str]) -> None:
        """Index ``data`` by lowercased key.

        Args:
            data (Mapping[str, str]): The raw environment mapping.
        """
        self._data: dict[str, str] = {key.lower(): value for key, value in data.items()}

    def __getitem__(self, key: str) -> str:
        """Return the value for ``key``, matched case-insensitively.

        Args:
            key (str): Environment variable name.

        Returns:
            str: The stored string value.

        Raises:
            KeyError: When no matching variable is present.
        """
        return self._data[key.lower()]

    def __contains__(self, key: object) -> bool:
        """Check whether ``key`` is present, case-insensitively.

        Args:
            key (object): Candidate environment variable name.

        Returns:
            bool: ``True`` when a matching variable is present.
        """
        return isinstance(key, str) and key.lower() in self._data

    def __iter__(self) -> Iterator[str]:
        """Iterate over the stored lowercased keys.

        Returns:
            Iterator[str]: Key iterator.
        """
        return iter(self._data)

    def __len__(self) -> int:
        """Return the number of variables in the mapping.

        Returns:
            int: Number of keys.
        """
        return len(self._data)


class _TrackingEnvMapping(Mapping[str, str]):
    """Read-only env view that records which keys a converter matched.

    Explicit lookups via ``__getitem__``, ``get`` and ``in`` record the key
    whenever it is present in the underlying mapping (excluding the canonical
    target name), so warnings, boot logs and strict-mode migration tables name
    the exact deprecated variables a converter read. ``items()`` and
    ``values()`` delegate directly to the underlying mapping so iterating over
    the full environment does not pollute the recorded list.
    """

    def __init__(
        self,
        data: Mapping[str, str],
        *,
        canonical: str,
        case_sensitive: bool,
    ) -> None:
        """Wrap ``data`` for a single converter evaluation.

        Args:
            data (Mapping[str, str]): Merged environment mapping.
            canonical (str): Canonical target env name, excluded from tracking.
            case_sensitive (bool): Whether lookups preserve key case.
        """
        self._data: Mapping[str, str] = data
        self._canonical_folded: str = canonical if case_sensitive else canonical.lower()
        self._case_sensitive: bool = case_sensitive
        self._matched: list[str] = []
        self._seen_folded: set[str] = set()

    def _record(self, key: str) -> None:
        """Record a matched legacy key once, preserving read order.

        Args:
            key (str): The matched environment variable name.
        """
        folded: str = key if self._case_sensitive else key.lower()
        if folded == self._canonical_folded or folded in self._seen_folded:
            return
        self._seen_folded.add(folded)
        self._matched.append(key)

    @property
    def matched_keys(self) -> tuple[str, ...]:
        """Return the deduplicated keys matched during lookups, in read order.

        Returns:
            tuple[str, ...]: Legacy environment variable names read by the
            converter.
        """
        return tuple(self._matched)

    def __getitem__(self, key: str) -> str:
        """Return the value for ``key`` and record it when present.

        Args:
            key (str): Environment variable name.

        Returns:
            str: The stored value.

        Raises:
            KeyError: When ``key`` is absent.
        """
        value: str = self._data[key]
        self._record(key)
        return value

    def __contains__(self, key: object) -> bool:
        """Check whether ``key`` is present and record it when found.

        Args:
            key (object): Candidate environment variable name.

        Returns:
            bool: ``True`` when present.
        """
        if isinstance(key, str) and key in self._data:
            self._record(key)
            return True
        return False

    def __iter__(self) -> Iterator[str]:
        """Iterate over the underlying mapping's keys.

        Returns:
            Iterator[str]: Key iterator.
        """
        return iter(self._data)

    def __len__(self) -> int:
        """Return the number of entries in the underlying mapping.

        Returns:
            int: Number of keys.
        """
        return len(self._data)

    def items(self) -> ItemsView[str, str]:
        """Return the underlying mapping's items without recording lookups.

        Returns:
            ItemsView[str, str]: Underlying key/value view.
        """
        return self._data.items()

    def values(self) -> ValuesView[str]:
        """Return the underlying mapping's values without recording lookups.

        Returns:
            ValuesView[str]: Underlying values view.
        """
        return self._data.values()


@dataclass(frozen=True)
class _ResolvedDeprecatedEnv:
    """One canonical env value derived from a deprecated alias or converter."""

    canonical: str
    value: str
    source_kind: Literal["alias", "converter"]
    deprecated_names: tuple[str, ...]
    converter_name: str | None = None


@dataclass(frozen=True)
class _ResolutionResult:
    """Outcome of resolving deprecated aliases and converters across sources."""

    resolved: dict[str, _ResolvedDeprecatedEnv]
    detected_migrations: tuple[str, ...]
    clashes: tuple[str, ...]


def _deprecated_env_aliases(settings_cls: type[BaseSettings]) -> dict[str, str]:
    """Collect ``DEPRECATED_ENV_ALIASES`` from every class in the MRO.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built.

    Returns:
        dict[str, str]: Old name mapped to its replacement, merged with
        the most derived declaration winning.
    """
    merged: dict[str, str] = {}
    for klass in reversed(settings_cls.__mro__):
        declared: object = klass.__dict__.get("DEPRECATED_ENV_ALIASES")
        if isinstance(declared, Mapping):
            merged.update(declared)
    return merged


def sdk_declared_env_aliases(settings_cls: type[BaseSettings]) -> frozenset[str]:
    """Return the deprecated env names the SDK itself declares for a class.

    An alias counts as the SDK's when the most derived class that declares
    it lives in a ``tempest_fastapi_sdk`` module. A consumer subclass that
    redeclares the same old name takes it over, and its warning stays a
    plain ``DeprecationWarning``.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built.

    Returns:
        frozenset[str]: The old names whose warning is a
        :class:`~tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning`.
    """
    owner: dict[str, str] = {}
    for klass in reversed(settings_cls.__mro__):
        declared: object = klass.__dict__.get("DEPRECATED_ENV_ALIASES")
        if isinstance(declared, Mapping):
            for old in declared:
                owner[str(old)] = klass.__module__
    return frozenset(
        old
        for old, module in owner.items()
        if module == "tempest_fastapi_sdk" or module.startswith("tempest_fastapi_sdk.")
    )


def _deprecated_env_converters(
    settings_cls: type[BaseSettings],
) -> dict[str, EnvAliasConverter]:
    """Collect ``DEPRECATED_ENV_CONVERTERS`` from every class in the MRO.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built.

    Returns:
        dict[str, EnvAliasConverter]: Canonical name mapped to its
        converter callable, merged with the most derived declaration
        winning.
    """
    merged: dict[str, EnvAliasConverter] = {}
    for klass in reversed(settings_cls.__mro__):
        declared: object = klass.__dict__.get("DEPRECATED_ENV_CONVERTERS")
        if isinstance(declared, Mapping):
            merged.update(declared)
    return merged


def _env_sources_of(
    sources: tuple[PydanticBaseSettingsSource, ...],
) -> tuple[EnvSettingsSource, ...]:
    """Filter ``sources`` down to environment-backed settings sources.

    Args:
        sources (tuple[PydanticBaseSettingsSource, ...]): Candidate sources.

    Returns:
        tuple[EnvSettingsSource, ...]: Only ``EnvSettingsSource`` instances
        (including ``DotEnvSettingsSource``), in original priority order.
    """
    return tuple(source for source in sources if isinstance(source, EnvSettingsSource))


def _lookup_env_var(
    sources: tuple[EnvSettingsSource, ...],
    name: str,
) -> str | None:
    """Read ``name`` from the highest-priority env source that defines it.

    Args:
        sources (tuple[EnvSettingsSource, ...]): Environment sources in
            priority order.
        name (str): Environment variable name to look up.

    Returns:
        str | None: The first non-``None`` raw string value, or ``None``
        when absent from every source.
    """
    for source in sources:
        key: str = name.lower() if not source.case_sensitive else name
        value: str | None = source.env_vars.get(key)
        if value is not None:
            return value
    return None


def _build_merged_raw_env(
    sources: tuple[EnvSettingsSource, ...],
) -> tuple[Mapping[str, str], bool]:
    """Merge env sources into a single read-only mapping for converters.

    Lower-priority sources (such as ``.env``) are applied first so
    higher-priority sources (such as ``os.environ``) win on duplicate keys.

    Args:
        sources (tuple[EnvSettingsSource, ...]): Environment sources in
            priority order.

    Returns:
        tuple[Mapping[str, str], bool]: ``(mapping, case_sensitive)`` where
        ``mapping`` is read-only and ``case_sensitive`` is ``False`` if any
        source folds variable names.
    """
    merged: dict[str, str] = {}
    case_sensitive: bool = all(source.case_sensitive for source in sources)
    for source in reversed(sources):
        for key, value in source.env_vars.items():
            if value is not None:
                merged[key] = value
    if not case_sensitive:
        return _CaseInsensitiveEnvMapping(merged), False
    return MappingProxyType(merged), True


def _converter_label(converter: EnvAliasConverter) -> str:
    """Return a readable name for ``converter`` without leaking values.

    Args:
        converter (EnvAliasConverter): The converter callable.

    Returns:
        str: Function ``__name__`` when meaningful, or ``"<converter>"``.
    """
    name: object = getattr(converter, "__name__", None)
    if isinstance(name, str) and name and name != "<lambda>":
        return name
    return "<converter>"


def _is_strict_mode_enabled(sources: tuple[EnvSettingsSource, ...]) -> bool:
    """Tell whether ``ENV_ALIASES_STRICT`` is set to a truthy value.

    Args:
        sources (tuple[EnvSettingsSource, ...]): Environment sources in
            priority order.

    Returns:
        bool: ``True`` when the highest-priority value of
        ``ENV_ALIASES_STRICT`` is a recognised truthy string.
    """
    raw: str | None = _lookup_env_var(sources, ENV_ALIASES_STRICT_VAR)
    if raw is None:
        return False
    return raw.strip().lower() in _TRUTHY_ENV_VALUES


def _resolve_deprecated_env(
    settings_cls: type[BaseSettings],
    sources: tuple[PydanticBaseSettingsSource, ...],
) -> _ResolutionResult:
    """Resolve 1:1 aliases and converters across ``sources`` in a single pass.

    Checks conflicts between canonical variables, 1:1 aliases and converters,
    collects every matched migration entry for strict mode, and builds the
    values ready to populate fields not already set by higher-priority sources.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built.
        sources (tuple[PydanticBaseSettingsSource, ...]): Sources to inspect.

    Returns:
        _ResolutionResult: Resolved fallback values, strict-mode migration
        entries and conflict descriptions (never containing raw values).

    Raises:
        SettingsError: When a converter raises an unexpected exception or
            returns a value other than ``str | None``.
    """
    aliases: dict[str, str] = _deprecated_env_aliases(settings_cls)
    converters: dict[str, EnvAliasConverter] = _deprecated_env_converters(settings_cls)
    if not aliases and not converters:
        return _ResolutionResult(resolved={}, detected_migrations=(), clashes=())

    env_sources: tuple[EnvSettingsSource, ...] = _env_sources_of(sources)
    if not env_sources:
        return _ResolutionResult(resolved={}, detected_migrations=(), clashes=())

    clashes: list[str] = []
    detected_migrations: list[str] = []
    resolved: dict[str, _ResolvedDeprecatedEnv] = {}
    alias_matches_by_canonical: dict[str, list[tuple[str, str]]] = {}

    for old, new in aliases.items():
        old_value: str | None = _lookup_env_var(env_sources, old)
        if old_value is None:
            continue
        detected_migrations.append(f"{old} -> {new}")
        alias_matches_by_canonical.setdefault(new, []).append((old, old_value))
        new_value: str | None = _lookup_env_var(env_sources, new)
        if new_value is not None and old_value != new_value:
            clashes.append(f"{new} and {old}")

    for canonical, matches in alias_matches_by_canonical.items():
        first_old, first_val = matches[0]
        for other_old, other_val in matches[1:]:
            if other_val != first_val:
                clashes.append(f"{first_old} and {other_old} (both map to {canonical})")
        resolved[canonical] = _ResolvedDeprecatedEnv(
            canonical=canonical,
            value=first_val,
            source_kind="alias",
            deprecated_names=tuple(old for old, _ in matches),
        )

    if converters:
        raw_env, case_sensitive = _build_merged_raw_env(env_sources)
        for canonical, converter in converters.items():
            tracked = _TrackingEnvMapping(
                raw_env,
                canonical=canonical,
                case_sensitive=case_sensitive,
            )
            try:
                converted: str | None = converter(tracked)
            except SettingsError:
                raise
            except Exception as exc:
                raise SettingsError(
                    f"Failed to convert deprecated environment variable(s) for "
                    f"{canonical} ({type(exc).__name__})."
                ) from exc
            if converted is None:
                continue
            if not isinstance(converted, str):
                raise SettingsError(
                    f"Deprecated environment converter for {canonical} must "
                    f"return str or None, got {type(converted).__name__}."
                )
            label: str = _converter_label(converter)
            matched_keys: tuple[str, ...] = tracked.matched_keys
            source_label: str = ", ".join(matched_keys) if matched_keys else label
            detected_migrations.append(f"{source_label} -> {canonical}")

            canonical_value: str | None = _lookup_env_var(env_sources, canonical)
            if canonical_value is not None and converted != canonical_value:
                clashes.append(f"{canonical} and {source_label}")
            for old, old_val in alias_matches_by_canonical.get(canonical, ()):
                if converted != old_val:
                    clashes.append(
                        f"{old} and {source_label} (both map to {canonical})"
                    )
            if canonical not in resolved:
                resolved[canonical] = _ResolvedDeprecatedEnv(
                    canonical=canonical,
                    value=converted,
                    source_kind="converter",
                    deprecated_names=matched_keys,
                    converter_name=label,
                )

    return _ResolutionResult(
        resolved=resolved,
        detected_migrations=tuple(sorted(dict.fromkeys(detected_migrations))),
        clashes=tuple(clashes),
    )


def _removed_env_vars(settings_cls: type[BaseSettings]) -> dict[str, str]:
    """Collect ``REMOVED_ENV_VARS`` from every class in the MRO.

    A name some class of the MRO lists in ``DEPRECATED_ENV_ALIASES`` is
    left out: that class reads it again, as a fallback.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built.

    Returns:
        dict[str, str]: Removed name mapped to the variable that replaced
        it, merged with the most derived declaration winning.
    """
    merged: dict[str, str] = {}
    for klass in reversed(settings_cls.__mro__):
        declared: object = klass.__dict__.get("REMOVED_ENV_VARS")
        if isinstance(declared, Mapping):
            merged.update({str(old): str(new) for old, new in declared.items()})
    read_again = _deprecated_env_aliases(settings_cls)
    return {old: new for old, new in merged.items() if old not in read_again}


def _format_removed_error(found: Sequence[str]) -> str:
    """Format the ``SettingsError`` for removed variables still set.

    Args:
        found (Sequence[str]): Sorted ``"OLD -> NEW"`` entries.

    Returns:
        str: Actionable startup error naming each variable, never a value.
    """
    table: str = "\n".join(f"  - {entry}" for entry in found)
    return (
        "Environment variables that are no longer read are set:\n"
        f"{table}\n"
        "Each one used to fill the setting on its right, which now falls back "
        "to its default. Rename it in the environment and the .env file."
    )


def _format_clash_error(clashes: Sequence[str]) -> str:
    """Format the conflict ``SettingsError`` message without any values.

    Args:
        clashes (Sequence[str]): Clashing pair descriptions.

    Returns:
        str: Actionable startup error message.
    """
    return (
        "Conflicting environment variables: "
        + "; ".join(clashes)
        + ". Each pair is one setting under its current and its "
        "deprecated name, set to different values. Remove the "
        "deprecated name (the second of each pair) from the "
        "environment and the .env file."
    )


def _format_strict_error(migrations: Sequence[str]) -> str:
    """Format the strict-mode ``SettingsError`` migration table.

    Args:
        migrations (Sequence[str]): Sorted ``"OLD -> NEW"`` entries.

    Returns:
        str: Actionable startup error listing every migration to perform.
    """
    table: str = "\n".join(f"  - {entry}" for entry in migrations)
    return (
        f"Deprecated environment variables are disallowed "
        f"({ENV_ALIASES_STRICT_VAR} is enabled):\n"
        f"{table}\n"
        "Migrate each variable to its canonical name and remove the deprecated one."
    )


class DeprecatedEnvAliasesSettingsSource(PydanticBaseSettingsSource):
    """Settings source resolving ``DEPRECATED_ENV_ALIASES`` and converters.

    Placed after ``env_settings`` and ``dotenv_settings`` by
    :meth:`~tempest_fastapi_sdk.settings.BaseAppSettings.settings_customise_sources`.
    During construction it validates that no deprecated alias or converter
    conflicts with its canonical name (raising ``SettingsError`` without
    leaking values) and enforces ``ENV_ALIASES_STRICT`` when enabled. When
    called by pydantic-settings, any canonical field not already supplied by a
    higher-priority source is populated from the resolved deprecated value,
    prepared with the underlying ``EnvSettingsSource`` (so JSON lists, dicts,
    enums and booleans parse identically), and reported via both a
    ``DeprecationWarning`` and a structured boot log on the
    ``tempest_fastapi_sdk.settings`` logger.
    """

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        sources: tuple[PydanticBaseSettingsSource, ...],
        *,
        enforce_strict: bool = True,
    ) -> None:
        """Inspect ``sources``, check conflicts and strict mode, and cache values.

        Args:
            settings_cls (type[BaseSettings]): The settings class being built.
            sources (tuple[PydanticBaseSettingsSource, ...]): Environment
                sources in priority order (typically ``(env_settings,
                dotenv_settings)``).
            enforce_strict (bool): When ``True`` (default), a truthy
                ``ENV_ALIASES_STRICT`` fails construction if any deprecated
                alias or converter matched.

        Raises:
            SettingsError: When a variable of ``REMOVED_ENV_VARS`` is set,
                when a deprecated alias or converter conflicts with its
                canonical variable or fails to convert, or when one is
                matched while ``ENV_ALIASES_STRICT`` is enabled.
        """
        init_state = sources[0]._init_state if sources else None
        super().__init__(settings_cls, _init_state=init_state)
        env_sources: tuple[EnvSettingsSource, ...] = _env_sources_of(sources)
        self._env_source: EnvSettingsSource | None = (
            env_sources[0] if env_sources else None
        )
        removed: list[str] = sorted(
            f"{old} -> {new}"
            for old, new in _removed_env_vars(settings_cls).items()
            if _lookup_env_var(env_sources, old) is not None
        )
        if removed:
            raise SettingsError(_format_removed_error(removed))
        result: _ResolutionResult = _resolve_deprecated_env(settings_cls, sources)
        if result.clashes:
            raise SettingsError(_format_clash_error(result.clashes))
        if (
            enforce_strict
            and env_sources
            and _is_strict_mode_enabled(env_sources)
            and result.detected_migrations
        ):
            raise SettingsError(_format_strict_error(result.detected_migrations))
        self._resolved: dict[str, _ResolvedDeprecatedEnv] = result.resolved
        self._field_map: dict[str, tuple[str, FieldInfo, str, bool]] = (
            self._build_field_map()
        )

    def _build_field_map(self) -> dict[str, tuple[str, FieldInfo, str, bool]]:
        """Map canonical env variable names to their pydantic field metadata.

        Returns:
            dict[str, tuple[str, FieldInfo, str, bool]]: Env name (folded
            when case-insensitive) to ``(field_name, field_info, field_key,
            value_is_complex)``.
        """
        if self._env_source is None or not self._resolved:
            return {}
        mapping: dict[str, tuple[str, FieldInfo, str, bool]] = {}
        for field_name, field in self.settings_cls.model_fields.items():
            for (
                field_key,
                env_name,
                value_is_complex,
            ) in self._env_source._extract_field_info(field, field_name):
                mapping.setdefault(
                    env_name,
                    (field_name, field, field_key, value_is_complex),
                )
        return mapping

    def _lookup_resolved(self, canonical: str) -> _ResolvedDeprecatedEnv | None:
        """Return the resolved deprecated entry for ``canonical`` if present.

        Args:
            canonical (str): Canonical environment variable name.

        Returns:
            _ResolvedDeprecatedEnv | None: The resolved entry, or ``None``.
        """
        if canonical in self._resolved:
            return self._resolved[canonical]
        if self._env_source is not None and not self._env_source.case_sensitive:
            folded: str = canonical.lower()
            for key, entry in self._resolved.items():
                if key.lower() == folded:
                    return entry
        return None

    def get_field_value(
        self,
        field: FieldInfo,
        field_name: str,
    ) -> tuple[object, str, bool]:
        """Return the deprecated-alias raw value for ``field_name`` if matched.

        Args:
            field (FieldInfo): The pydantic field metadata.
            field_name (str): The attribute name on ``settings_cls``.

        Returns:
            tuple[object, str, bool]: ``(raw_value, field_key,
            value_is_complex)`` when a deprecated alias or converter supplied
            this field, or ``(None, field_name, False)`` otherwise.
        """
        if self._env_source is None or not self._resolved:
            return None, field_name, False
        for (
            field_key,
            env_name,
            value_is_complex,
        ) in self._env_source._extract_field_info(field, field_name):
            entry: _ResolvedDeprecatedEnv | None = self._lookup_resolved(env_name)
            if entry is not None:
                return entry.value, field_key, value_is_complex
        return None, field_name, False

    def _emit_deprecation_notice(self, entry: _ResolvedDeprecatedEnv) -> None:
        """Emit both ``DeprecationWarning`` and a structured boot log.

        An alias the SDK declares (see :func:`sdk_declared_env_aliases`)
        warns with ``TempestDeprecationWarning`` and names the release that
        removes it; a consumer's own alias keeps the plain category. Never
        includes the environment variable value in either output.

        Args:
            entry (_ResolvedDeprecatedEnv): The resolved entry that populated
                a canonical field.
        """
        if entry.source_kind == "alias":
            sdk_owned: frozenset[str] = sdk_declared_env_aliases(self.settings_cls)
            for old in entry.deprecated_names:
                if old in sdk_owned:
                    warnings.warn(
                        f"Environment variable {old!r} is deprecated and is "
                        f"removed in {SDK_ENV_ALIASES_REMOVED_IN}; "
                        f"migrate to {entry.canonical!r}.",
                        TempestDeprecationWarning,
                        stacklevel=_ALIAS_WARNING_STACKLEVEL,
                    )
                else:
                    warnings.warn(
                        f"Environment variable {old!r} is deprecated; "
                        f"migrate to {entry.canonical!r}.",
                        DeprecationWarning,
                        stacklevel=_ALIAS_WARNING_STACKLEVEL,
                    )
                _settings_logger.warning(
                    "Deprecated environment variable %s used; migrate to %s",
                    old,
                    entry.canonical,
                    extra={
                        "event": "deprecated_env_alias",
                        "deprecated_env": old,
                        "canonical_env": entry.canonical,
                    },
                )
            return

        source_label: str = (
            ", ".join(entry.deprecated_names)
            if entry.deprecated_names
            else (entry.converter_name or "<converter>")
        )
        warnings.warn(
            f"Deprecated environment variable(s) {source_label!r} converted to "
            f"{entry.canonical!r}; migrate to {entry.canonical!r}.",
            DeprecationWarning,
            stacklevel=_ALIAS_WARNING_STACKLEVEL,
        )
        _settings_logger.warning(
            "Deprecated environment variable(s) %s converted to %s; migrate to %s",
            source_label,
            entry.canonical,
            entry.canonical,
            extra={
                "event": "deprecated_env_converter",
                "deprecated_env": source_label,
                "deprecated_envs": entry.deprecated_names,
                "canonical_env": entry.canonical,
                "converter": entry.converter_name,
            },
        )

    def __call__(self) -> dict[str, object]:
        """Return prepared values for canonical fields populated via deprecation.

        Fields already present in ``self.current_state`` (set by init kwargs,
        the process environment or ``.env`` under their canonical name) are
        left untouched and do not emit a deprecation notice.

        Returns:
            dict[str, object]: Mapping of field key to prepared value.

        Raises:
            SettingsError: When a complex value fails JSON decoding.
        """
        if self._env_source is None or not self._resolved:
            return {}
        data: dict[str, object] = {}
        case_sensitive: bool = self._env_source.case_sensitive
        for canonical, entry in self._resolved.items():
            lookup_key: str = canonical if case_sensitive else canonical.lower()
            field_spec: tuple[str, FieldInfo, str, bool] | None = self._field_map.get(
                lookup_key
            )
            if field_spec is None:
                continue
            field_name, field, field_key, value_is_complex = field_spec
            if field_key in self.current_state or field_name in self.current_state:
                continue
            try:
                prepared: object = self._env_source.prepare_field_value(
                    field_name,
                    field,
                    entry.value,
                    value_is_complex,
                )
            except ValueError as exc:
                raise SettingsError(
                    f'error parsing value for field "{field_name}" '
                    f'from source "{type(self).__name__}"'
                ) from exc
            if isinstance(prepared, EnvNoneType):
                prepared = None
            self._emit_deprecation_notice(entry)
            data[field_key] = prepared
        return data


def reject_conflicting_env_aliases(
    settings_cls: type[BaseSettings],
    sources: tuple[PydanticBaseSettingsSource, ...],
) -> None:
    """Refuse a deprecated env var or converter set next to its replacement.

    Left alone, a new name set by a deploy script and a stale deprecated
    name in ``.env`` (``STORAGE_SECRET_KEY`` and ``MINIO_SECRET_KEY``, while
    the SDK still declared that pair) would both look configured while only one
    of them reaches the client. Setting both names (or the canonical name and
    a converter's output) to the **same** value is accepted, so a deploy can
    carry both during a migration window.

    Values are compared as the raw strings the sources read, across the
    environment and the ``.env`` file together: the old name in one and the
    new name in the other still counts as a clash.

    Args:
        settings_cls (type[BaseSettings]): The settings class being built; its
            MRO supplies ``DEPRECATED_ENV_ALIASES`` and
            ``DEPRECATED_ENV_CONVERTERS``.
        sources (tuple[PydanticBaseSettingsSource, ...]): The sources to
            inspect. Only environment-backed ones (``EnvSettingsSource`` and
            its ``.env`` subclass) are read.

    Raises:
        SettingsError: When at least one deprecated alias or converter clashes
            with its canonical replacement (or another deprecated source for
            the same field). The message names every clashing pair and never
            includes a value.
    """
    result: _ResolutionResult = _resolve_deprecated_env(settings_cls, sources)
    if result.clashes:
        raise SettingsError(_format_clash_error(result.clashes))


__all__: list[str] = [
    "ENV_ALIASES_STRICT_VAR",
    "DeprecatedEnvAliasesSettingsSource",
    "EnvAliasConverter",
    "reject_conflicting_env_aliases",
]
