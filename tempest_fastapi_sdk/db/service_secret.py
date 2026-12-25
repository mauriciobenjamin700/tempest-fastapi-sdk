"""Secrets a service generates on its first boot and keeps in its database.

A service published without a ``.env`` still needs a signing key that every
replica shares and that survives a restart. :func:`resolve_service_secret`
finds it: the configured value when there is one, else the row of
:class:`BaseServiceSecretModel`, else a value generated now and inserted. The
unique constraint on ``name`` decides between replicas that boot together.

The value is stored in **plain text**: whoever reads the table, or a backup of
the database, can sign as the service. Encrypting it would only move the
problem to the key that decrypts it.
"""

from __future__ import annotations

import logging
import secrets
from typing import ClassVar

from pydantic import SecretStr
from sqlalchemy import Dialect, String, Text, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column, validates
from sqlalchemy.types import TypeDecorator

from tempest_fastapi_sdk._placeholders import is_placeholder
from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.model import BaseModel

SERVICE_SECRET_MIN_LENGTH: int = 32
"""Shortest value accepted, configured or stored, in characters."""

SERVICE_SECRET_NAME_MAX_LENGTH: int = 100
"""Width of the ``name`` column."""

_GENERATED_BYTES: int = 64
"""Entropy of a generated value; enough for ``HS512``, the largest HMAC."""

_logger: logging.Logger = logging.getLogger("tempest.service_secret")


class ServiceSecretError(RuntimeError):
    """A secret could not be resolved, so the service must not start.

    The message names the secret and the reason, never the value.
    """


class _MaskedText(str):
    """The text a driver binds, whose ``repr`` does not show it.

    SQLAlchemy prints bound parameters with ``repr`` in ``echo=True`` and in
    the message of a statement error.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        """Hide the text.

        Returns:
            str: A fixed mask.
        """
        return "'**********'"


class SecretText(TypeDecorator[SecretStr]):
    """``TEXT`` column whose Python value is a ``SecretStr``.

    The database holds the plain text; what changes is what Python prints.
    The attribute, the row's ``repr`` and the bound parameter in a SQLAlchemy
    log or error all read as a mask. ``logging`` at ``DEBUG`` on
    ``sqlalchemy.engine`` prints the rows a query returns before any type sees
    them, so it still shows the value.

    Attributes:
        impl (type[Text]): The wrapped type.
        cache_ok (bool): Safe to cache in SQLAlchemy's statement cache.
    """

    impl = Text
    cache_ok = True

    @property
    def python_type(self) -> type[SecretStr]:
        """Return the Python type values of this column carry.

        Returns:
            type[SecretStr]: Always :class:`pydantic.SecretStr`.
        """
        return SecretStr

    def process_bind_param(
        self,
        value: SecretStr | str | None,
        dialect: Dialect,
    ) -> str | None:
        """Unwrap a value on its way into the database.

        Args:
            value (SecretStr | str | None): The value being bound.
            dialect (Dialect): The dialect in use.

        Returns:
            str | None: The text, masked in ``repr``, or ``None``.
        """
        if value is None:
            return None
        return _MaskedText(_reveal(value))

    def process_result_value(
        self,
        value: str | None,
        dialect: Dialect,
    ) -> SecretStr | None:
        """Wrap a value on its way out of the database.

        Args:
            value (str | None): The text the driver returned.
            dialect (Dialect): The dialect in use.

        Returns:
            SecretStr | None: The wrapped value, or ``None``.
        """
        return None if value is None else SecretStr(value)


class BaseServiceSecretModel(BaseModel):
    """Abstract table of the secrets a service generated for itself.

    Concrete subclasses pick the ``__tablename__`` (``service_secrets`` by
    convention). ``value`` is listed in ``__secret_columns__``, so the admin
    panel and the audit trail never show it.

    Attributes:
        name (str): What the secret is for (``"jwt"``). Unique: the
            constraint is what lets only one of two concurrent boots insert.
        value (SecretStr): The secret, stored in plain text.
    """

    __abstract__ = True
    __secret_columns__: ClassVar[frozenset[str]] = frozenset({"value"})

    name: Mapped[str] = mapped_column(
        String(SERVICE_SECRET_NAME_MAX_LENGTH),
        nullable=False,
        unique=True,
        doc="What the secret is for; unique.",
    )
    value: Mapped[SecretStr] = mapped_column(
        SecretText,
        nullable=False,
        doc="The secret, in plain text.",
    )

    @validates("value")
    def _wrap_value(self, key: str, value: SecretStr | str) -> SecretStr:
        """Refuse a weak value and keep the attribute masked.

        Args:
            key (str): The attribute name.
            value (SecretStr | str): The value being assigned.

        Returns:
            SecretStr: The value, wrapped.

        Raises:
            ValueError: When the value is a template placeholder or shorter
                than :data:`SERVICE_SECRET_MIN_LENGTH`.
        """
        problem = _weakness(_reveal(value))
        if problem is not None:
            raise ValueError(f"{type(self).__name__}.{key} {problem}")
        return value if isinstance(value, SecretStr) else SecretStr(value)


def make_service_secret_model(
    *,
    tablename: str = "service_secrets",
    class_name: str = "ServiceSecretModel",
) -> type[BaseServiceSecretModel]:
    """Build a concrete ``ServiceSecretModel`` subclass at runtime.

    Used by tests and small scripts. A project ships a hand-written
    ``src/db/models/service_secret.py`` instead, so Alembic and refactors see
    the class.

    Args:
        tablename (str): ``__tablename__`` for the generated class.
        class_name (str): Python class name.

    Returns:
        type[BaseServiceSecretModel]: A concrete mapped class.
    """
    attrs: dict[str, object] = {
        "__tablename__": tablename,
        "__module__": __name__,
        "__qualname__": class_name,
    }
    return type(class_name, (BaseServiceSecretModel,), attrs)


def _reveal(value: SecretStr | str) -> str:
    """Return the plain text of a secret.

    Args:
        value (SecretStr | str): The secret, wrapped or not.

    Returns:
        str: The text.
    """
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def _weakness(text: str) -> str | None:
    """Say why a value must not be used as a secret.

    Args:
        text (str): The value.

    Returns:
        str | None: The reason, without the value, or ``None`` when it is
        acceptable.
    """
    if is_placeholder(text):
        return "holds a template placeholder"
    if len(text.strip()) < SERVICE_SECRET_MIN_LENGTH:
        return f"is shorter than {SERVICE_SECRET_MIN_LENGTH} characters"
    return None


async def _read(
    db: AsyncDatabaseManager,
    model: type[BaseServiceSecretModel],
    name: str,
) -> SecretStr | None:
    """Read the stored secret in its own transaction.

    Args:
        db (AsyncDatabaseManager): The database that holds the table.
        model (type[BaseServiceSecretModel]): The concrete table.
        name (str): The secret to read.

    Returns:
        SecretStr | None: The value, or ``None`` when there is no row.

    Raises:
        ServiceSecretError: When the row is inactive or its value is weak.
    """
    async with db.get_session_context() as session:
        row = (
            await session.execute(
                select(model.value, model.is_active).where(model.name == name)
            )
        ).one_or_none()
    if row is None:
        return None
    if not row.is_active:
        raise ServiceSecretError(
            f"service secret {name!r}: the row in {model.__tablename__} is inactive; "
            "delete it to have a new value generated"
        )
    stored: SecretStr = row.value
    problem = _weakness(_reveal(stored))
    if problem is not None:
        raise ServiceSecretError(
            f"service secret {name!r}: the value in {model.__tablename__} {problem}; "
            "delete the row to have a new one generated"
        )
    return stored


async def _insert(
    db: AsyncDatabaseManager,
    model: type[BaseServiceSecretModel],
    name: str,
) -> str | None:
    """Generate a value and commit it, unless another process did so first.

    The database error is dropped on purpose: a driver may quote the whole
    rejected row, value included.

    Args:
        db (AsyncDatabaseManager): The database that holds the table.
        model (type[BaseServiceSecretModel]): The concrete table.
        name (str): The secret to create.

    Returns:
        str | None: ``None`` when the row was committed, else the name of the
        error class the insert ended with.
    """
    generated = SecretStr(secrets.token_urlsafe(_GENERATED_BYTES))
    try:
        async with db.get_session_context() as session:
            session.add(model(name=name, value=generated))
    except SQLAlchemyError as exc:
        return type(exc).__name__
    return None


async def resolve_service_secret(
    db: AsyncDatabaseManager,
    model: type[BaseServiceSecretModel],
    *,
    name: str,
    configured: SecretStr | str | None = None,
) -> SecretStr:
    """Return the secret called ``name``, generating it on the first boot.

    In order: ``configured``, when it is set and is not a template
    placeholder; the stored row; a value generated now and inserted. After an
    insert the value is read back, so every process returns what the table
    holds, including the one that lost the race for the unique ``name``.

    Call it while the application starts and let the error stop the boot::

        signing_key = await resolve_service_secret(
            db, ServiceSecretModel, name="jwt", configured=settings.JWT_SECRET
        )

    It opens its own short transactions, so the value is only returned once it
    is committed. The table must exist: run the migrations first.

    Args:
        db (AsyncDatabaseManager): The database that holds the table.
        model (type[BaseServiceSecretModel]): The concrete table.
        name (str): What the secret is for (``"jwt"``).
        configured (SecretStr | str | None): The value from the environment.
            ``None``, blank or a placeholder counts as not configured.

    Returns:
        SecretStr: The secret.

    Raises:
        ValueError: When ``name`` is blank or too long, or ``configured`` is
            set but shorter than :data:`SERVICE_SECRET_MIN_LENGTH`.
        ServiceSecretError: When the stored row is inactive or weak, or the
            insert failed and no other process had created the row.
    """
    if not name.strip() or len(name) > SERVICE_SECRET_NAME_MAX_LENGTH:
        raise ValueError(
            f"name must have between 1 and {SERVICE_SECRET_NAME_MAX_LENGTH} characters"
        )
    given = "" if configured is None else _reveal(configured)
    if given.strip() and not is_placeholder(given):
        problem = _weakness(given)
        if problem is not None:
            raise ValueError(f"the configured value of {name!r} {problem}")
        return SecretStr(given)
    stored = await _read(db, model, name)
    if stored is not None:
        return stored
    failure = await _insert(db, model, name)
    stored = await _read(db, model, name)
    if stored is None:
        raise ServiceSecretError(
            f"service secret {name!r}: could not be stored in "
            f"{model.__tablename__} ({failure or 'the row disappeared'})"
        )
    if failure is None:
        _logger.info("service secret %r generated and stored", name)
    return stored


__all__: list[str] = [
    "SERVICE_SECRET_MIN_LENGTH",
    "SERVICE_SECRET_NAME_MAX_LENGTH",
    "BaseServiceSecretModel",
    "SecretText",
    "ServiceSecretError",
    "make_service_secret_model",
    "resolve_service_secret",
]
