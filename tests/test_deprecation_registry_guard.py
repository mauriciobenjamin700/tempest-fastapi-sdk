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
- **Removal in a major:** every ``removed_in`` is ``X.0.0``. After 1.0 a
  minor or patch release still never deletes a name; a deprecated name
  leaves in the next major. The major itself breaks directly, with no alias
  and no entry of its own (1.0.0 renamed the MinIO names to S3 that way),
  so nothing here requires a removed name to have been registered.
- **Resolvable:** the old and the new name both exist — for a module
  attribute (or a dotted method/attribute of a public class), the dotted
  path resolves (warning silenced); for a renamed parameter, the owner
  exists and has the new parameter.

- **Root surface (#1085):** since 1.0.0 the root resolves only the core.
  Accessing a core name never warns and returns the object of its
  subpackage path; every other public name of the subpackages the 0.x root
  re-exported (``tests/_root_names.py``) raises ``AttributeError`` pointing
  at the migration guide,
  so none of the ~890 names 1.0.0 removed resolves at the root again.
- **Ready for the release:** the registry and the SDK's env aliases pass
  the expiry checks against the version the branch is cut as
  (:data:`RELEASE_UNDER_PREPARATION`), not only against ``__version__``,
  which ``make release`` bumps last.

Each check is a pure function over a registry and a version, and the
``TestGuardFires`` classes feed it the shapes that must fail.

Blind spot: a deprecation that never got an entry. The helpers refuse an
unregistered name, but an SDK module can still call ``warnings.warn`` by
hand; that is a review item, not something this guard reads.
"""

from __future__ import annotations

import importlib
import inspect
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk._root_exports import (
    CORE_NAMES,
    LAZY_ATTRIBUTES,
    REMOVED_ROOT_NAME_HINT,
)
from tempest_fastapi_sdk.core.deprecation import (
    DEPRECATIONS,
    MIN_DEPRECATION_MINORS,
    SDK_ENV_ALIASES_REMOVED_IN,
    Deprecation,
    TempestDeprecationWarning,
)
from tempest_fastapi_sdk.settings import StorageSettings
from tempest_fastapi_sdk.settings.env_aliases import sdk_declared_env_aliases
from tests._root_names import former_root_names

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


def removed_outside_a_major(registry: tuple[Deprecation, ...]) -> list[str]:
    """List the entries whose ``removed_in`` is not a major release.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.

    Returns:
        list[str]: One message per entry removed in a minor or patch.
    """
    return [
        f"{label(entry)}: removed_in {entry.removed_in} is not a major (X.0.0); "
        "a deprecated name leaves only in the next major"
        for entry in registry
        if parse_version(entry.removed_in)[1:] != (0, 0)
    ]


def _has_path(path: str) -> bool:
    """Tell whether a dotted path names a module, attribute or declared field.

    Imports the longest prefix that is a module, then walks the rest with
    ``getattr``. A class counts as having an instance attribute it declares
    in ``__annotations__`` (``ArtifactRegistry.s3``), which ``getattr`` on
    the class cannot see. Warnings are silenced: resolving a deprecated
    name must not raise under the suite's ``error`` filter.

    Args:
        path (str): The dotted path, e.g.
            ``"tempest_fastapi_sdk.settings.StorageSettings.storage_kwargs"``.

    Returns:
        bool: Whether every part resolves.
    """
    parts = path.split(".")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for cut in range(len(parts), 0, -1):
            try:
                current: object = importlib.import_module(".".join(parts[:cut]))
            except ImportError:
                continue
            for part in parts[cut:]:
                if hasattr(current, part):
                    current = getattr(current, part)
                    continue
                if part in getattr(current, "__annotations__", {}):
                    return part == parts[-1]
                return False
            return True
    return False


def unresolvable(registry: tuple[Deprecation, ...]) -> list[str]:
    """List the entries whose old or new name does not exist.

    ``old`` may be dotted (``Class.method``, a method or attribute of a
    public class) and ``new_path`` may cross into another
    module or a class; both resolve through :func:`_has_path`.

    Args:
        registry (tuple[Deprecation, ...]): The entries to check.

    Returns:
        list[str]: One message per entry that does not resolve.
    """
    problems: list[str] = []
    for entry in registry:
        if entry.owner is None:
            if not _has_path(f"{entry.module}.{entry.old}"):
                problems.append(f"{label(entry)}: old name does not resolve")
            if not _has_path(entry.new_path):
                problems.append(f"{label(entry)}: {entry.new_path} does not exist")
            continue
        owner: object = importlib.import_module(entry.module)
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


def canonical_path_problems(lazy: Mapping[str, str]) -> list[str]:
    """List root names whose canonical path is not a public re-export.

    Args:
        lazy (Mapping[str, str]): Root name to the subpackage it comes from.

    Returns:
        list[str]: One message per name mapped to a private module, or to a
        module whose ``__all__`` does not hold it.
    """
    problems: list[str] = []
    for name, module_name in sorted(lazy.items()):
        if any(part.startswith("_") for part in module_name.split(".")):
            problems.append(f"{name}: {module_name} is private")
            continue
        exported = getattr(importlib.import_module(module_name), "__all__", ())
        if name not in exported:
            problems.append(f"{name}: not in {module_name}.__all__")
    return problems


def core_access_problems(
    hook: Callable[[str], object], lazy: Mapping[str, str]
) -> list[str]:
    """Call the root's ``__getattr__`` for every core name and check it.

    Args:
        hook (Callable[[str], object]): The root's module ``__getattr__``.
        lazy (Mapping[str, str]): Core name to the subpackage it comes from.

    Returns:
        list[str]: One message per core name that warns, and per name that
        resolves to another object than its canonical path.
    """
    problems: list[str] = []
    for name, module_name in sorted(lazy.items()):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            value = hook(name)
        messages = [
            str(w.message) for w in caught if issubclass(w.category, DeprecationWarning)
        ]
        if messages:
            problems.append(f"{name}: core name warned {messages}")
        canonical = getattr(importlib.import_module(module_name), name)
        if value is not canonical:
            problems.append(f"{name}: not the object at {module_name}.{name}")
    return problems


def leaked_root_names(
    hook: Callable[[str], object], names: Iterable[str], core: frozenset[str]
) -> list[str]:
    """List names outside the core that the root's ``__getattr__`` resolves.

    Args:
        hook (Callable[[str], object]): The root's module ``__getattr__``.
        names (Iterable[str]): Public names to look up at the root.
        core (frozenset[str]): The names the root is allowed to resolve.

    Returns:
        list[str]: One message per name outside ``core`` that resolves, or
        that raises without ``REMOVED_ROOT_NAME_HINT`` in the message.
    """
    problems: list[str] = []
    for name in sorted(set(names) - core):
        try:
            hook(name)
        except AttributeError as error:
            if REMOVED_ROOT_NAME_HINT not in str(error):
                problems.append(f"{name}: raised without the migration hint")
            continue
        problems.append(f"{name}: resolves at the root outside the core")
    return problems


RELEASE_UNDER_PREPARATION: str = "1.12.0"
"""The version this branch is cut as, checked before ``make release`` bumps.

``__version__`` moves only inside ``make release``, after the suite ran
against the old number; this constant lets the expiry checks see the
release while it is being prepared. Keep it at the release being prepared,
never below ``__version__``.
"""


@pytest.fixture
def restored_root() -> Iterator[None]:
    """Undo the names a test caches in the root's namespace.

    The root caches each name after the first lookup that does not raise,
    and a cached name is never looked up again, so it would stop warning
    for every later test in the worker.

    Yields:
        None: Control to the test.
    """
    before = set(vars(tempest_fastapi_sdk))
    yield
    for name in set(vars(tempest_fastapi_sdk)) - before:
        vars(tempest_fastapi_sdk).pop(name, None)


@pytest.mark.usefixtures("restored_root")
class TestRootSurface:
    def test_every_core_path_is_a_public_reexport(self) -> None:
        assert canonical_path_problems(LAZY_ATTRIBUTES) == []

    def test_the_core_is_silent_and_resolves_to_the_same_object(self) -> None:
        hook: Callable[[str], object] = getattr(tempest_fastapi_sdk, "__getattr__")  # noqa: B009
        assert core_access_problems(hook, LAZY_ATTRIBUTES) == []

    def test_no_other_public_name_resolves_at_the_root(self) -> None:
        hook: Callable[[str], object] = getattr(tempest_fastapi_sdk, "__getattr__")  # noqa: B009
        names = former_root_names()
        assert len(names) > 800
        assert leaked_root_names(hook, names, CORE_NAMES) == []


class TestReadyForTheRelease:
    def test_the_version_under_preparation_is_not_behind(self) -> None:
        assert parse_version(RELEASE_UNDER_PREPARATION) >= parse_version(
            tempest_fastapi_sdk.__version__
        )

    def test_no_entry_expires_in_it(self) -> None:
        assert expired(DEPRECATIONS, RELEASE_UNDER_PREPARATION) == []

    def test_no_sdk_env_alias_outlives_it(self) -> None:
        declared = sdk_declared_env_aliases(StorageSettings)
        assert expired_env_aliases(declared, RELEASE_UNDER_PREPARATION) == []


class TestRegistry:
    def test_no_entry_is_expired(self) -> None:
        assert expired(DEPRECATIONS, tempest_fastapi_sdk.__version__) == []

    def test_every_window_is_long_enough(self) -> None:
        assert short_windows(DEPRECATIONS) == []

    def test_no_entry_starts_in_the_future(self) -> None:
        """``since`` is measured against the release being prepared.

        An entry added on a release branch carries the ``since`` of the
        release it ships in while ``__version__`` is still the number
        ``make release`` bumps last; :data:`RELEASE_UNDER_PREPARATION` is
        never behind ``__version__`` (``TestReadyForTheRelease``), so this
        is the stricter ceiling of the two once the bump lands.
        """
        assert future_since(DEPRECATIONS, RELEASE_UNDER_PREPARATION) == []

    def test_no_sdk_env_alias_outlives_its_removal(self) -> None:
        declared = sdk_declared_env_aliases(StorageSettings)
        assert expired_env_aliases(declared, tempest_fastapi_sdk.__version__) == []

    def test_nothing_is_removed_in_zero_x(self) -> None:
        assert removed_in_zero_x(DEPRECATIONS, tempest_fastapi_sdk.__version__) == []

    def test_every_removal_is_a_major(self) -> None:
        assert removed_outside_a_major(DEPRECATIONS) == []

    @pytest.mark.usefixtures("restored_root")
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
        entry = _entry(since="1.0.0", removed_in="2.0.0")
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

    def test_missing_dotted_old_name_fails(self) -> None:
        entry = Deprecation(
            module="tempest_fastapi_sdk.settings",
            old="StorageSettings.never_existed",
            new="tempest_fastapi_sdk.settings.StorageSettings.storage_kwargs",
            since="1.1.0",
            removed_in="2.0.0",
        )
        assert unresolvable((entry,)) == [
            "tempest_fastapi_sdk.settings.StorageSettings.never_existed: "
            "old name does not resolve"
        ]

    def test_missing_dotted_new_path_fails(self) -> None:
        entry = Deprecation(
            module="tempest_fastapi_sdk.artifacts.registry",
            old="ArtifactRegistry.current",
            new="tempest_fastapi_sdk.artifacts.registry.ArtifactRegistry.nope",
            since="1.1.0",
            removed_in="2.0.0",
        )
        assert len(unresolvable((entry,))) == 1

    def test_declared_instance_attribute_resolves(self) -> None:
        entry = Deprecation(
            module="tempest_fastapi_sdk.artifacts.registry",
            old="ArtifactRegistry.current",
            new="tempest_fastapi_sdk.artifacts.registry.ArtifactRegistry.s3",
            since="1.1.0",
            removed_in="2.0.0",
        )
        assert unresolvable((entry,)) == []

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


LAZY_REAL: dict[str, str] = {
    "BaseModel": "tempest_fastapi_sdk.db",
    "PasswordUtils": "tempest_fastapi_sdk.utils",
}
"""Two real names, one core and one not, for the root firing tests."""


def _warning_hook(name: str) -> object:
    """Warn for a core name: what 0.392.0 did for the names outside it.

    Args:
        name (str): The attribute.

    Returns:
        object: The canonical object.
    """
    warnings.warn("x", TempestDeprecationWarning, stacklevel=1)
    return getattr(importlib.import_module(LAZY_REAL[name]), name)


def _stand_in_hook(name: str) -> object:
    """Return a fresh object instead of the canonical one.

    Args:
        name (str): The attribute.

    Returns:
        object: A new object, never the real one.
    """
    return object()


def _zero_x_hook(name: str) -> object:
    """Resolve every mapped name, the way the root did through 0.x.

    Args:
        name (str): The attribute.

    Returns:
        object: The canonical object.
    """
    return getattr(importlib.import_module(LAZY_REAL[name]), name)


def _bare_error_hook(name: str) -> object:
    """Raise the default message, without the migration hint.

    Args:
        name (str): The attribute.

    Raises:
        AttributeError: Always.
    """
    raise AttributeError(f"module 'tempest_fastapi_sdk' has no attribute {name!r}")


class TestRootSurfaceGuardFires:
    def test_a_private_or_unexported_path_fails(self) -> None:
        lazy = {
            "BaseModel": "tempest_fastapi_sdk.db._mixins",
            "NotThere": "tempest_fastapi_sdk.db",
        }
        assert canonical_path_problems(lazy) == [
            "BaseModel: tempest_fastapi_sdk.db._mixins is private",
            "NotThere: not in tempest_fastapi_sdk.db.__all__",
        ]

    def test_a_warning_core_name_fails(self) -> None:
        lazy = {"BaseModel": "tempest_fastapi_sdk.db"}
        assert core_access_problems(_warning_hook, lazy) == [
            "BaseModel: core name warned ['x']"
        ]

    def test_another_object_fails(self) -> None:
        lazy = {"BaseModel": "tempest_fastapi_sdk.db"}
        assert core_access_problems(_stand_in_hook, lazy) == [
            "BaseModel: not the object at tempest_fastapi_sdk.db.BaseModel"
        ]

    def test_the_zero_x_root_fails(self) -> None:
        problems = leaked_root_names(_zero_x_hook, LAZY_REAL, frozenset({"BaseModel"}))
        assert problems == ["PasswordUtils: resolves at the root outside the core"]

    def test_an_error_without_the_hint_fails(self) -> None:
        problems = leaked_root_names(
            _bare_error_hook, LAZY_REAL, frozenset({"BaseModel"})
        )
        assert problems == ["PasswordUtils: raised without the migration hint"]


class TestPostOneWindow:
    def test_a_short_window_after_one_point_zero_fails(self) -> None:
        assert short_windows((_entry(since="1.2.0", removed_in="1.5.0"),)) != []

    def test_ten_minors_after_one_point_zero_pass(self) -> None:
        assert short_windows((_entry(since="1.2.0", removed_in="1.12.0"),)) == []

    def test_a_removal_in_a_minor_after_one_point_zero_fails(self) -> None:
        assert removed_outside_a_major((_entry(since="1.2.0", removed_in="1.12.0"),))

    def test_a_removal_in_a_patch_fails(self) -> None:
        assert removed_outside_a_major((_entry(since="1.2.0", removed_in="2.0.1"),))

    def test_a_removal_in_the_next_major_passes(self) -> None:
        entry = _entry(since="1.2.0", removed_in="2.0.0")
        assert short_windows((entry,)) == []
        assert removed_outside_a_major((entry,)) == []

    def test_the_zero_x_removal_that_shipped_fails(self) -> None:
        assert removed_outside_a_major((_entry(removed_in="0.400.0"),))

    def test_the_release_under_preparation_catches_a_leftover(self) -> None:
        assert expired((_entry(removed_in="1.0.0"),), RELEASE_UNDER_PREPARATION)
        declared = frozenset({"MINIO_ENDPOINT"})
        assert expired_env_aliases(declared, RELEASE_UNDER_PREPARATION) != []
