"""Guard: no deprecated name outlives the release that promised to remove it.

Every deprecated public name is one entry of
``tempest_fastapi_sdk.core.deprecation.DEPRECATIONS`` carrying ``since`` and
``removed_in``. Before this registry the SDK had no removal date anywhere:
``test_database``, ``test_session`` and ``MinIOSettings`` were deprecated in
0.309.0 and still shipped 80 releases later, and the 0.343.0 enum rename and
the 0.389.0 ``S3Error`` change broke callers with no transition at all
(#1065).

The checks, all against ``tempest_fastapi_sdk.__version__``:

- **Expired:** the current version reached ``removed_in``. The release that
  removes the name must delete the old name and its entry together.
- **Window:** ``removed_in`` is at least ``MIN_DEPRECATION_MINORS`` minor
  releases after ``since`` (a major bump also counts).
- **Since:** ``since`` is not past the next minor, so an entry cannot
  claim a deprecation that has not started.
- **No removal in 0.x:** while the SDK is on a 0.x version every
  ``removed_in`` is 1.0.0 or later. A minor release never deletes a name a
  consumer imports; removals wait for the major. The first registry put
  the three 0.309.0 entries at ``removed_in="0.400.0"``, which would have
  turned a routine 0.400.0 release into a breaking one.
- **Resolvable:** the old and the new name both exist — for a module
  attribute, ``getattr`` on the module (warning silenced); for a renamed
  parameter, the owner exists and has the new parameter.

Each check is a pure function over a registry and a version, and the
``TestGuardFires`` class feeds it the shapes that must fail.

Blind spot: a deprecation that never got an entry. The helpers refuse an
unregistered name, but an SDK module can still call ``warnings.warn`` by
hand; that is a review item, not something this guard reads.
"""

from __future__ import annotations

import importlib
import inspect
import warnings
from collections.abc import Callable

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk.core.deprecation import (
    DEPRECATIONS,
    MIN_DEPRECATION_MINORS,
    SDK_ENV_ALIASES_REMOVED_IN,
    Deprecation,
)
from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.settings.env_aliases import sdk_declared_env_aliases

Version = tuple[int, int, int]
"""A parsed ``X.Y.Z`` release number."""


def parse_version(text: str) -> Version:
    """Parse an ``X.Y.Z`` release number.

    Args:
        text (str): The version string.

    Returns:
        Version: The three integers.

    Raises:
        ValueError: When ``text`` is not three dot-separated integers.
    """
    parts = text.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"not an X.Y.Z version: {text!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def label(entry: Deprecation) -> str:
    """Name an entry the way a failure message should.

    Args:
        entry (Deprecation): The entry.

    Returns:
        str: ``module.old`` or ``module.owner(old=...)``.
    """
    if entry.owner is None:
        return f"{entry.module}.{entry.old}"
    return f"{entry.module}.{entry.owner}({entry.old}=...)"


def expired(registry: tuple[Deprecation, ...], current: str) -> list[str]:
    """List the entries whose removal version the current one reached.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.
        current (str): The SDK version being released.

    Returns:
        list[str]: One message per expired entry.
    """
    now = parse_version(current)
    return [
        f"{label(entry)}: removed_in {entry.removed_in} <= {current}; delete the "
        f"old name and its DEPRECATIONS entry in this release"
        for entry in registry
        if parse_version(entry.removed_in) <= now
    ]


def minors_between(start: Version, end: Version) -> int:
    """Count minor releases from ``start`` to ``end``.

    A major bump counts as at least the full window, since it is the
    release that is allowed to break.

    Args:
        start (Version): The earlier version.
        end (Version): The later version.

    Returns:
        int: The minor distance.
    """
    if end[0] > start[0]:
        return max(MIN_DEPRECATION_MINORS, end[1] + 1)
    return end[1] - start[1] if end[0] == start[0] else -1


def short_windows(registry: tuple[Deprecation, ...]) -> list[str]:
    """List the entries removed fewer than the minimum minors after ``since``.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.

    Returns:
        list[str]: One message per entry with a short window.
    """
    return [
        f"{label(entry)}: {entry.since} -> {entry.removed_in} is shorter than "
        f"{MIN_DEPRECATION_MINORS} minor releases"
        for entry in registry
        if minors_between(parse_version(entry.since), parse_version(entry.removed_in))
        < MIN_DEPRECATION_MINORS
    ]


def future_since(registry: tuple[Deprecation, ...], current: str) -> list[str]:
    """List the entries whose ``since`` is past the next minor release.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.
        current (str): The SDK version being released.

    Returns:
        list[str]: One message per entry deprecated in the future.
    """
    major, minor, _ = parse_version(current)
    ceiling: Version = (major, minor + 1, 0)
    return [
        f"{label(entry)}: since {entry.since} is past the next minor {ceiling}"
        for entry in registry
        if parse_version(entry.since) > ceiling
    ]


def removed_in_zero_x(registry: tuple[Deprecation, ...], current: str) -> list[str]:
    """List the entries a 0.x release would remove.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.
        current (str): The SDK version being released.

    Returns:
        list[str]: One message per entry whose ``removed_in`` is still
        0.x while ``current`` is 0.x; empty once the SDK is past 1.0.
    """
    if parse_version(current)[0] > 0:
        return []
    return [
        f"{label(entry)}: removed_in {entry.removed_in} is a 0.x release; "
        "nothing is removed before 1.0.0"
        for entry in registry
        if parse_version(entry.removed_in)[0] == 0
    ]


def unresolvable(registry: tuple[Deprecation, ...]) -> list[str]:
    """List the entries whose old or new name does not exist.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.

    Returns:
        list[str]: One message per entry that does not resolve.
    """
    problems: list[str] = []
    for entry in registry:
        module = importlib.import_module(entry.module)
        if entry.owner is None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                if not hasattr(module, entry.old):
                    problems.append(f"{label(entry)}: old name does not resolve")
            target_module, _, target_name = entry.new_path.rpartition(".")
            if not hasattr(importlib.import_module(target_module), target_name):
                problems.append(f"{label(entry)}: {entry.new_path} does not exist")
            continue
        owner: object = module
        for part in entry.owner.split("."):
            owner = getattr(owner, part, None)
        if not callable(owner):
            problems.append(f"{label(entry)}: owner is not a callable")
            continue
        function: Callable[..., object] = owner
        if entry.new not in inspect.signature(function).parameters:
            problems.append(f"{label(entry)}: owner has no parameter {entry.new!r}")
    return problems


def expired_env_aliases(declared: frozenset[str], current: str) -> list[str]:
    """List the SDK env aliases still declared once their removal is due.

    Args:
        declared (frozenset[str]): The deprecated env names the SDK declares.
        current (str): The SDK version being released.

    Returns:
        list[str]: One message per alias that outlived
        ``SDK_ENV_ALIASES_REMOVED_IN``.
    """
    if parse_version(current) < parse_version(SDK_ENV_ALIASES_REMOVED_IN):
        return []
    return [
        f"env alias {old}: removal was due in {SDK_ENV_ALIASES_REMOVED_IN}"
        for old in sorted(declared)
    ]


class TestRegistry:
    def test_no_entry_is_expired(self) -> None:
        assert expired(DEPRECATIONS, tempest_fastapi_sdk.__version__) == []

    def test_every_window_is_long_enough(self) -> None:
        assert short_windows(DEPRECATIONS) == []

    def test_no_entry_starts_in_the_future(self) -> None:
        assert future_since(DEPRECATIONS, tempest_fastapi_sdk.__version__) == []

    def test_no_sdk_env_alias_outlives_its_removal(self) -> None:
        declared = sdk_declared_env_aliases(StorageSettings)
        assert expired_env_aliases(declared, tempest_fastapi_sdk.__version__) == []

    def test_nothing_is_removed_in_zero_x(self) -> None:
        assert removed_in_zero_x(DEPRECATIONS, tempest_fastapi_sdk.__version__) == []

    def test_every_name_resolves(self) -> None:
        assert unresolvable(DEPRECATIONS) == []

    def test_entries_are_unique(self) -> None:
        keys = [(e.module, e.owner, e.old) for e in DEPRECATIONS]
        assert len(keys) == len(set(keys))


def _entry(since: str = "0.390.0", removed_in: str = "0.400.0") -> Deprecation:
    """Build a registrable entry for the firing tests.

    Args:
        since (str): The deprecation release.
        removed_in (str): The removal release.

    Returns:
        Deprecation: ``tempest_fastapi_sdk.testing.test_database`` with the
        given versions.
    """
    return Deprecation(
        module="tempest_fastapi_sdk.testing",
        old="test_database",
        new="make_test_database",
        since=since,
        removed_in=removed_in,
    )


class TestGuardFires:
    def test_release_that_reaches_removed_in_fails(self) -> None:
        assert expired((_entry(),), "0.400.0")

    def test_release_past_removed_in_fails(self) -> None:
        assert expired((_entry(),), "0.401.2")

    def test_release_before_removed_in_passes(self) -> None:
        assert expired((_entry(),), "0.399.9") == []

    def test_short_window_fails(self) -> None:
        assert short_windows((_entry(removed_in="0.395.0"),))

    def test_major_bump_counts_as_a_full_window(self) -> None:
        assert short_windows((_entry(since="0.398.0", removed_in="1.0.0"),)) == []

    def test_future_since_fails(self) -> None:
        assert future_since((_entry(since="0.392.0"),), "0.390.0")

    def test_env_alias_at_its_removal_fails(self) -> None:
        declared = frozenset({"MINIO_ENDPOINT"})
        assert expired_env_aliases(declared, SDK_ENV_ALIASES_REMOVED_IN) != []

    def test_env_alias_before_its_removal_passes(self) -> None:
        assert expired_env_aliases(frozenset({"MINIO_ENDPOINT"}), "0.390.0") == []

    def test_zero_x_removal_fails_on_a_zero_x_release(self) -> None:
        assert removed_in_zero_x((_entry(removed_in="0.400.0"),), "0.390.0") != []

    def test_major_removal_passes_on_a_zero_x_release(self) -> None:
        assert removed_in_zero_x((_entry(removed_in="1.0.0"),), "0.390.0") == []

    def test_rule_lifts_after_one_point_zero(self) -> None:
        entry = _entry(since="1.0.0", removed_in="1.10.0")
        assert removed_in_zero_x((entry,), "1.2.0") == []

    def test_next_minor_since_passes(self) -> None:
        assert future_since((_entry(since="0.390.0"),), "0.389.0") == []

    def test_missing_old_name_fails(self) -> None:
        entry = Deprecation(
            module="tempest_fastapi_sdk.testing",
            old="never_existed",
            new="make_test_database",
            since="0.390.0",
            removed_in="0.400.0",
        )
        assert unresolvable((entry,)) == [
            "tempest_fastapi_sdk.testing.never_existed: old name does not resolve"
        ]

    def test_missing_new_parameter_fails(self) -> None:
        entry = Deprecation(
            module="tempest_fastapi_sdk.testing",
            old="url",
            new="no_such_parameter",
            since="0.390.0",
            removed_in="0.400.0",
            owner="make_test_database",
        )
        assert unresolvable((entry,))

    @pytest.mark.parametrize("text", ["0.390", "v0.390.0", "0.390.0rc1"])
    def test_malformed_version_is_refused(self, text: str) -> None:
        with pytest.raises(ValueError, match=r"X\.Y\.Z"):
            parse_version(text)
