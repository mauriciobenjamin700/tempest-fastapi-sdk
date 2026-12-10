"""Deprecation policy: the SDK's warning category, the registry and the helpers.

A public name the SDK renames or removes keeps working for at least
:data:`MIN_DEPRECATION_MINORS` minor releases, emitting
:class:`TempestDeprecationWarning` with the replacement and the version
that removes it. Every such name is one :class:`Deprecation` entry in
:data:`DEPRECATIONS`; the helpers look their entry up there and refuse a
name that is not registered, so a deprecation cannot ship without the
removal version that ``tests/test_deprecation_registry_guard.py`` checks
against ``__version__``.

Only :class:`TempestDeprecationWarning` is public surface. The registry
and the helpers are for the SDK's own modules.
"""

from __future__ import annotations

import functools
import importlib
import inspect
import warnings
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from typing import Final, ParamSpec, TypeVar

_P = ParamSpec("_P")
_R = TypeVar("_R")

MIN_DEPRECATION_MINORS: Final[int] = 10
"""Minimum number of minor releases between ``since`` and ``removed_in``."""


class TempestDeprecationWarning(DeprecationWarning):
    """Warning emitted when code uses a deprecated name of the SDK.

    Subclasses :class:`DeprecationWarning`, so every filter that already
    matches deprecations (``-W error::DeprecationWarning``, pytest's
    summary) keeps matching, and a consumer can target the SDK's
    deprecations alone with
    ``error::tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning``.
    The message always names the replacement and the version that removes
    the old name.
    """


@dataclass(frozen=True, slots=True)
class Deprecation:
    """One deprecated public name, as registered in :data:`DEPRECATIONS`.

    Attributes:
        module (str): The public module the old name is imported from,
            e.g. ``"tempest_fastapi_sdk.testing"``.
        old (str): The deprecated name: a module attribute, or a parameter
            of ``owner`` when ``owner`` is set.
        new (str): The replacement. For a module attribute, a name in
            ``module`` or a dotted path into another module; for a
            parameter, the new parameter name.
        since (str): The release that deprecated ``old`` (``X.Y.Z``).
        removed_in (str): The release that deletes ``old`` (``X.Y.Z``).
        owner (str | None): Qualified name, inside ``module``, of the
            callable whose parameter was renamed. ``None`` for a module
            attribute.
    """

    module: str
    old: str
    new: str
    since: str
    removed_in: str
    owner: str | None = None

    @property
    def new_path(self) -> str:
        """Return the replacement's dotted path, for a module attribute.

        Returns:
            str: ``new`` when it already holds a dot, otherwise
            ``f"{module}.{new}"``.
        """
        return self.new if "." in self.new else f"{self.module}.{self.new}"

    @property
    def message(self) -> str:
        """Return the warning text, naming the replacement and the removal.

        Returns:
            str: The message :func:`warn_deprecated` emits.
        """
        if self.owner is None:
            return (
                f"{self.module}.{self.old} is deprecated since {self.since} and "
                f"is removed in {self.removed_in}; use {self.new_path} instead."
            )
        return (
            f"parameter {self.old!r} of {self.module}.{self.owner}() is "
            f"deprecated since {self.since} and is removed in "
            f"{self.removed_in}; pass {self.new!r} instead."
        )


S3_RENAME_SINCE: Final[str] = "1.0.0"
"""The release that renamed the object-storage surface from MinIO to S3."""

S3_RENAME_REMOVED_IN: Final[str] = "1.10.0"
"""The release that drops the MinIO-era names, :data:`MIN_DEPRECATION_MINORS` later."""

_STORAGE: Final[str] = "tempest_fastapi_sdk.storage"
_S3_CLIENT: Final[str] = "tempest_fastapi_sdk.storage.s3_client"


def _s3_rename(
    module: str, old: str, new: str, owner: str | None = None
) -> Deprecation:
    """Build one entry of the 1.0.0 MinIO → S3 rename.

    Args:
        module (str): The public module of the old name.
        old (str): The MinIO-era name.
        new (str): The S3 name (a dotted path when it lives elsewhere).
        owner (str | None): The callable's qualified name, for a renamed
            parameter.

    Returns:
        Deprecation: The entry, deprecated in :data:`S3_RENAME_SINCE` and
        removed in :data:`S3_RENAME_REMOVED_IN`.
    """
    return Deprecation(
        module=module,
        old=old,
        new=new,
        since=S3_RENAME_SINCE,
        removed_in=S3_RENAME_REMOVED_IN,
        owner=owner,
    )


DEPRECATIONS: Final[tuple[Deprecation, ...]] = (
    _s3_rename(_STORAGE, "AsyncMinIOClient", "AsyncS3Client"),
    _s3_rename(_STORAGE, "BucketRoutedMinIOClient", "BucketRoutedS3Client"),
    _s3_rename(_STORAGE, "minio_client", _S3_CLIENT),
    _s3_rename(
        "tempest_fastapi_sdk.storage.bucket_router",
        "BucketRoutedMinIOClient",
        "BucketRoutedS3Client",
    ),
    _s3_rename("tempest_fastapi_sdk.utils", "MinIOUploadStorage", "S3UploadStorage"),
    _s3_rename(
        "tempest_fastapi_sdk.utils.storage_backends",
        "MinIOUploadStorage",
        "S3UploadStorage",
    ),
    _s3_rename(
        "tempest_fastapi_sdk.settings",
        "StorageSettings.minio_kwargs",
        "tempest_fastapi_sdk.settings.StorageSettings.storage_kwargs",
    ),
    _s3_rename(
        "tempest_fastapi_sdk.artifacts.registry",
        "ArtifactRegistry.minio",
        "tempest_fastapi_sdk.artifacts.registry.ArtifactRegistry.s3",
    ),
    _s3_rename(
        "tempest_fastapi_sdk.artifacts.registry",
        "minio",
        "s3",
        owner="ArtifactRegistry.__init__",
    ),
)
"""Every deprecated public name the SDK still ships.

1.0.0 removed every name the 0.x line deprecated (the 0.309.0 renames, the
pre-0.76 aliases registered in 0.390.0, the root names outside the core
deprecated in 0.392.0) together with its entry, and renamed the
object-storage surface from MinIO to S3: the MinIO-era names keep working,
warning, until :data:`S3_RENAME_REMOVED_IN`. A name deprecated from 1.0.0
on keeps working for at least :data:`MIN_DEPRECATION_MINORS` minor
releases before its ``removed_in``. ``old`` may be dotted
(``StorageSettings.minio_kwargs``) for a method or attribute of a public
class; ``new`` then names the full dotted path of the replacement.
"""


SDK_ENV_ALIASES_REMOVED_IN: Final[str] = "1.0.0"
"""The release that drops every environment-variable alias the SDK declares.

The aliases are the ``DEPRECATED_ENV_ALIASES`` of the SDK's own settings
mixins. They are not module attributes, so they live outside
:data:`DEPRECATIONS`; reading one warns with
:class:`TempestDeprecationWarning` naming this version, and the registry
guard fails once the SDK reaches it with an alias still declared. 1.0.0
removed the ``MINIO_*`` names of :class:`StorageSettings`, the only ones
the SDK declared; a mixin that renames a variable after 1.0.0 moves this
to the release that drops the new alias, at least
:data:`MIN_DEPRECATION_MINORS` minors ahead.
"""


def find_deprecation(
    module: str,
    old: str,
    *,
    owner: str | None = None,
    registry: tuple[Deprecation, ...] = DEPRECATIONS,
) -> Deprecation:
    """Return the registered entry for a deprecated name.

    Args:
        module (str): The public module of the old name.
        old (str): The deprecated attribute or parameter name.
        owner (str | None): The callable's qualified name for a renamed
            parameter; ``None`` for a module attribute.
        registry (tuple[Deprecation, ...]): Where to look; the SDK's
            :data:`DEPRECATIONS` unless a test passes its own.

    Returns:
        Deprecation: The matching entry.

    Raises:
        LookupError: When the name is not registered, so a helper call
            without a registry entry fails at import time instead of
            shipping a deprecation with no removal version.
    """
    for entry in registry:
        if entry.module == module and entry.old == old and entry.owner == owner:
            return entry
    target = f"{module}.{owner}({old}=...)" if owner else f"{module}.{old}"
    raise LookupError(
        f"{target} is not registered in tempest_fastapi_sdk.core.deprecation."
        f"DEPRECATIONS; add an entry with since/removed_in first."
    )


def warn_deprecated(
    entry: Deprecation, *, stacklevel: int = 2, detail: str = ""
) -> None:
    """Emit :class:`TempestDeprecationWarning` for a registered entry.

    Args:
        entry (Deprecation): The entry being used.
        stacklevel (int): Same meaning as in :func:`warnings.warn`, counted
            from the caller of this function: ``2`` points at whoever
            called the function that calls this one.
        detail (str): Extra sentence appended to the message, for advice
            the entry alone does not carry.
    """
    message = f"{entry.message} {detail}".rstrip()
    warnings.warn(message, TempestDeprecationWarning, stacklevel=stacklevel + 1)


def deprecated_module_getattr(
    module: str,
    namespace: MutableMapping[str, object],
    *,
    registry: tuple[Deprecation, ...] = DEPRECATIONS,
) -> Callable[[str], object]:
    """Build a module ``__getattr__`` that resolves deprecated names.

    Use it in the module that used to define the old name, after deleting
    the definition and registering the rename::

        if not TYPE_CHECKING:
            __getattr__ = deprecated_module_getattr(__name__, globals())

    Keeping the assignment out of ``TYPE_CHECKING`` keeps type checkers
    from typing every unknown attribute of the module as ``Any``; they
    report the old name as missing, which is the nudge to migrate.

    The first access resolves ``new``, warns at the caller's line and
    stores the object in ``namespace``, so the module warns once per
    process and ``from module import old`` (which Python looks up twice)
    still warns once. Under an ``error`` filter the warning raises before
    anything is stored, so every access keeps raising.

    Args:
        module (str): The module's ``__name__``.
        namespace (MutableMapping[str, object]): The module's ``globals()``.
        registry (tuple[Deprecation, ...]): Where the renames live; the
            SDK's :data:`DEPRECATIONS` unless a test passes its own.

    Returns:
        Callable[[str], object]: The ``__getattr__`` to assign.
    """
    renames: dict[str, Deprecation] = {
        entry.old: entry
        for entry in registry
        if entry.module == module and entry.owner is None
    }

    def module_getattr(name: str) -> object:
        """Resolve a deprecated name to its replacement, warning once.

        Args:
            name (str): The attribute being looked up.

        Returns:
            object: The replacement object.

        Raises:
            AttributeError: When ``name`` is not a registered rename.
        """
        entry = renames.get(name)
        if entry is None:
            raise AttributeError(f"module {module!r} has no attribute {name!r}")
        target_module, _, target_name = entry.new_path.rpartition(".")
        value: object = getattr(importlib.import_module(target_module), target_name)
        warn_deprecated(entry)
        namespace[name] = value
        return value

    return module_getattr


def renamed_parameter(
    old: str,
    *,
    registry: tuple[Deprecation, ...] = DEPRECATIONS,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Accept a renamed keyword under its old name, with a warning.

    The decorated callable keeps only the new parameter in its signature,
    so type checkers flag the old keyword while the runtime still maps it
    to the new one. Passing both raises :class:`TypeError`, the error a
    duplicate keyword raises anywhere else.

    Args:
        old (str): The deprecated keyword. The entry is looked up by the
            decorated callable's ``__module__`` and ``__qualname__``,
            which must match ``module`` and ``owner`` in the registry.
        registry (tuple[Deprecation, ...]): Where the rename lives; the
            SDK's :data:`DEPRECATIONS` unless a test passes its own.

    Returns:
        Callable[[Callable[_P, _R]], Callable[_P, _R]]: The decorator.

    Raises:
        LookupError: At decoration time, when the rename is not registered.
        TypeError: At decoration time, when the callable has no parameter
            named after the entry's ``new``.
    """

    def decorate(func: Callable[_P, _R]) -> Callable[_P, _R]:
        """Wrap ``func`` so the old keyword maps to the new one.

        Args:
            func (Callable[_P, _R]): The callable whose parameter was renamed.

        Returns:
            Callable[_P, _R]: The wrapper, with ``func``'s metadata.

        Raises:
            TypeError: When ``func`` has no parameter named ``entry.new``.
        """
        entry = find_deprecation(
            func.__module__, old, owner=func.__qualname__, registry=registry
        )
        if entry.new not in inspect.signature(func).parameters:
            raise TypeError(
                f"{func.__module__}.{func.__qualname__} has no parameter "
                f"{entry.new!r} to receive the deprecated {old!r}."
            )

        @functools.wraps(func)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            """Move the old keyword to the new name, warning, and call through.

            The ``kwargs.pop`` is exempt from ``tests/test_kwargs_guard.py``:
            the popped key is the deprecated spelling of a named parameter
            of ``func``, which receives it under the new name — the opposite
            of hiding a parameter in the catch-all.

            Args:
                *args (_P.args): Positional arguments, forwarded.
                **kwargs (_P.kwargs): Keyword arguments, forwarded after the
                    old keyword is renamed.

            Returns:
                _R: Whatever ``func`` returns.

            Raises:
                TypeError: When both the old and the new keyword are passed.
            """
            if old in kwargs:
                if entry.new in kwargs:
                    raise TypeError(
                        f"{func.__qualname__}() got both {old!r} (deprecated) "
                        f"and {entry.new!r}; pass only {entry.new!r}."
                    )
                warn_deprecated(entry)
                kwargs[entry.new] = kwargs.pop(old)  # kwargs-guard: skip
            return func(*args, **kwargs)

        return wrapper

    return decorate
