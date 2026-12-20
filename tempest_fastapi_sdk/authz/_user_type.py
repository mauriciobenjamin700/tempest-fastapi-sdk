"""Register the SDK's user base with the re-exported ``@requires`` (#1104).

Since ``tempest-common`` 0.4.0, :func:`~tempest_fastapi_sdk.authz.requires`
is the common's, which recognizes the user through
:func:`tempest_common.authz.register_user_type` instead of importing the
SDK's SQLAlchemy ``BaseModel``. The SDK used to look that base up lazily,
on the first check, so ``import tempest_fastapi_sdk.authz`` did not load
SQLAlchemy. Registering ``BaseModel`` itself here would import it at that
point; registering it only from ``db.model`` would leave a process that
uses ``@requires`` before importing any model without a user type.

:class:`LazyUserBase` keeps the old behavior: it is the class registered,
and its metaclass answers ``isinstance``/``issubclass`` against ``BaseModel``,
imported on the first check. When the database layer cannot be imported,
an annotation is never a user type and any value counts as a user, which
is what the SDK's ``_user_base() is None`` branch answered.
"""

from typing import Any

from tempest_common.authz.requires import register_user_type


def _user_base() -> type[Any] | None:
    """Return the SQLAlchemy declarative base user models inherit from.

    Returns:
        type[Any] | None: ``BaseModel``, or ``None`` when the database
        layer cannot be imported.
    """
    try:
        from tempest_fastapi_sdk.db.model import BaseModel
    except Exception:
        return None
    return BaseModel


class _LazyUserBaseMeta(type):
    """Metaclass that defers ``isinstance``/``issubclass`` to ``BaseModel``."""

    def __instancecheck__(cls, instance: object) -> bool:
        """Return whether ``instance`` is a user model instance.

        Args:
            instance (object): The value a guard returned.

        Returns:
            bool: ``isinstance(instance, BaseModel)``; ``True`` when the
            database layer is unavailable.
        """
        base = _user_base()
        return True if base is None else isinstance(instance, base)

    def __subclasscheck__(cls, subclass: type) -> bool:
        """Return whether ``subclass`` is a user model class.

        Args:
            subclass (type): A resolved annotation.

        Returns:
            bool: ``issubclass(subclass, BaseModel)``; ``False`` when the
            database layer is unavailable.
        """
        base = _user_base()
        return base is not None and issubclass(subclass, base)


class LazyUserBase(metaclass=_LazyUserBaseMeta):
    """Stand-in for the SDK's ``BaseModel`` in the ``@requires`` user registry."""


def register_sdk_user_type() -> None:
    """Register :class:`LazyUserBase` with ``tempest_common.authz``.

    Idempotent: :func:`tempest_common.authz.register_user_type` ignores a
    class it already holds.
    """
    register_user_type(LazyUserBase)


__all__: list[str] = [
    "LazyUserBase",
    "register_sdk_user_type",
]
