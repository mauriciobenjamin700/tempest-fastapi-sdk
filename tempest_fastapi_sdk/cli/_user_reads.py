"""Lookups, session operations and ``--set`` parsing of ``tempest user``."""

from __future__ import annotations

import enum
import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

import typer

from tempest_fastapi_sdk.cli import _user_loaders
from tempest_fastapi_sdk.cli._user_loaders import (
    _FALSE_WORDS,
    _OWN_FLAG_COLUMNS,
    _TRUE_WORDS,
)

if TYPE_CHECKING:
    from sqlalchemy import Column

    from tempest_fastapi_sdk.db import BaseUserModel, BaseUserRefreshTokenModel


async def _list_users(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    admin_only: bool,
) -> list[tuple[str, str, bool, bool]]:
    """Return ``(id, email, is_admin, is_active)`` rows."""
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            query = select(user_model)
            if admin_only:
                query = query.where(user_model.is_admin.is_(True))
            result = await session.execute(query)
            return [
                (str(u.id), u.email, bool(u.is_admin), bool(u.is_active))
                for u in result.scalars().all()
            ]
    finally:
        await db.disconnect()


async def _fetch_user(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
) -> dict[str, Any] | None:
    """Read one user's whole row, found by email.

    The row is materialized into a plain dict inside the session: the
    ORM instance expires at commit, and reading a column off it after
    the session closes raises ``MissingGreenlet`` in async context.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Email to look up (normalized to lower).

    Returns:
        dict[str, Any] | None: ``column -> value`` for every mapped
        column, or ``None`` when no user matches.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            return {name: getattr(user, name) for name in _mapped_columns(user_model)}
    finally:
        await db.disconnect()


async def _set_user_active(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    is_active: bool,
    refresh_token_model: type[BaseUserRefreshTokenModel] | None,
) -> tuple[str, int] | None:
    """Flip ``is_active`` for one user, found by email.

    Deactivating revokes the user's refresh tokens in the same
    transaction. Leaving them alive would let a stolen token keep
    minting access tokens for an account the operator just turned off —
    the same window ``set-password`` closes.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Email of the user to update (normalized to lower).
        is_active (bool): The new ``is_active`` value.
        refresh_token_model (type[BaseUserRefreshTokenModel] | None):
            The project's refresh-token table, or ``None`` when it has
            none.

    Returns:
        tuple[str, int] | None: The user's id and how many refresh
        tokens were revoked, or ``None`` when no user matches.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.auth.service import revoke_user_refresh_tokens
    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            user.is_active = is_active
            revoked = 0
            if not is_active and refresh_token_model is not None:
                revoked = await revoke_user_refresh_tokens(
                    session,
                    refresh_token_model,
                    user_id=user.id,
                )
            await session.commit()
            await session.refresh(user)
            return str(user.id), revoked
    finally:
        await db.disconnect()


async def _delete_user(
    database_url: str,
    user_model: type[BaseUserModel],
    *,
    email: str,
    refresh_token_model: type[BaseUserRefreshTokenModel] | None,
) -> str | None:
    """Delete one user row, found by email.

    The user's refresh tokens are deleted first, in the same
    transaction: the scaffolded token table carries a plain
    ``ForeignKey`` with no ``ON DELETE CASCADE``, so deleting the user
    while a token still points at it fails with an integrity error that
    names a constraint rather than the cause.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        email (str): Email of the user to delete (normalized to lower).
        refresh_token_model (type[BaseUserRefreshTokenModel] | None):
            The project's refresh-token table, or ``None`` when it has
            none.

    Returns:
        str | None: The deleted user's id, or ``None`` when no user
        matches.
    """
    from sqlalchemy import delete, select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            result = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = result.scalar_one_or_none()
            if user is None:
                return None
            user_id = str(user.id)
            if refresh_token_model is not None:
                await session.execute(
                    delete(refresh_token_model).where(
                        refresh_token_model.user_id == user.id,
                    ),
                )
            await session.delete(user)
            await session.commit()
            return user_id
    finally:
        await db.disconnect()


async def _revoke_sessions(
    database_url: str,
    user_model: type[BaseUserModel],
    refresh_token_model: type[BaseUserRefreshTokenModel],
    *,
    email: str,
) -> int | None:
    """Revoke every live refresh token of one user, found by email.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        refresh_token_model (type[BaseUserRefreshTokenModel]): The
            project's refresh-token table.
        email (str): Email of the user to log out.

    Returns:
        int | None: How many tokens this call revoked — a row already
        revoked is not counted again — or ``None`` when no user matches.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.auth.service import revoke_user_refresh_tokens
    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            found = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = found.scalar_one_or_none()
            if user is None:
                return None
            revoked = await revoke_user_refresh_tokens(
                session,
                refresh_token_model,
                user_id=user.id,
            )
            await session.commit()
            return revoked
    finally:
        await db.disconnect()


async def _list_user_sessions(
    database_url: str,
    user_model: type[BaseUserModel],
    refresh_token_model: type[BaseUserRefreshTokenModel],
    *,
    email: str,
) -> list[dict[str, Any]] | None:
    """List the refresh tokens issued to one user.

    Args:
        database_url (str): The resolved database URL.
        user_model (type[BaseUserModel]): The concrete user model.
        refresh_token_model (type[BaseUserRefreshTokenModel]): The
            project's refresh-token table.
        email (str): Email of the user to inspect.

    Returns:
        list[dict[str, Any]] | None: One entry per token, newest first,
        or ``None`` when no user matches the email. An empty list is a
        user with no session, which is a result, not an error.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager

    db = cli_database_manager(database_url)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            found = await session.execute(
                select(user_model).where(user_model.email == email.lower()),
            )
            user = found.scalar_one_or_none()
            if user is None:
                return None
            rows = await session.execute(
                select(refresh_token_model)
                .where(refresh_token_model.user_id == user.id)
                .order_by(refresh_token_model.created_at.desc()),
            )
            return [
                {
                    "id": str(token.id),
                    "family_id": str(token.family_id),
                    "created_at": token.created_at,
                    "expires_at": token.expires_at,
                    "revoked_at": token.revoked_at,
                    "used_at": token.used_at,
                }
                for token in rows.scalars().all()
            ]
    finally:
        await db.disconnect()


def _mapped_columns(user_model: type[BaseUserModel]) -> dict[str, Column[Any]]:
    """Map every mapped column name of ``user_model`` to its column.

    Args:
        user_model (type[BaseUserModel]): The concrete user model.

    Returns:
        dict[str, Column[Any]]: Attribute name -> column, in mapper
        order, including the ones ``create`` fills from its own options.
    """
    from sqlalchemy import inspect as sa_inspect

    columns: dict[str, Column[Any]] = {}
    for attr in sa_inspect(user_model).column_attrs:
        columns[attr.key] = cast("Column[Any]", attr.columns[0])
    return columns


def _coerce_column_value(column: Column[Any], raw: str) -> Any:
    """Convert a command-line string to the column's Python type.

    Covers the types a seeded row realistically carries: strings,
    booleans, numbers, UUIDs, ISO-8601 date/time values, enums (by value
    first, then by member name, matching how
    :class:`~tempest_fastapi_sdk.db.enums.TempestEnum` stores them) and
    JSON columns. Anything else is passed through as the raw string, so
    a custom type that accepts one keeps working.

    Args:
        column (Column[Any]): The target column.
        raw (str): The value as typed on the command line.

    Returns:
        Any: The converted value.

    Raises:
        ValueError: When ``raw`` cannot be converted to the column type.
    """
    try:
        python_type: Any = column.type.python_type
    except NotImplementedError:
        return raw
    if python_type is str:
        return raw
    if python_type is bool:
        lowered = raw.strip().lower()
        if lowered in _TRUE_WORDS:
            return True
        if lowered in _FALSE_WORDS:
            return False
        raise ValueError(
            f"expected a boolean (one of {', '.join(sorted(_TRUE_WORDS))} / "
            f"{', '.join(sorted(_FALSE_WORDS))}), got {raw!r}"
        )
    if python_type is int:
        return int(raw)
    if python_type is float:
        return float(raw)
    if python_type is Decimal:
        return Decimal(raw)
    if python_type is UUID:
        return UUID(raw)
    if python_type is datetime:
        return datetime.fromisoformat(raw)
    if python_type is date:
        return date.fromisoformat(raw)
    if python_type is time:
        return time.fromisoformat(raw)
    if python_type is bytes:
        return raw.encode()
    if isinstance(python_type, type) and issubclass(python_type, enum.Enum):
        try:
            return python_type(raw)
        except ValueError:
            try:
                return python_type[raw]
            except KeyError as exc:
                accepted = ", ".join(str(member.value) for member in python_type)
                raise ValueError(f"expected one of {accepted}, got {raw!r}") from exc
    from sqlalchemy import JSON

    if isinstance(column.type, JSON) or python_type in (dict, list):
        return json.loads(raw)
    return raw


def _parse_set_options(
    user_model: type[BaseUserModel],
    pairs: list[str],
) -> dict[str, Any]:
    """Turn ``--set name=value`` pairs into validated model kwargs.

    Args:
        user_model (type[BaseUserModel]): The concrete user model.
        pairs (list[str]): The raw ``name=value`` strings.

    Returns:
        dict[str, Any]: Column name -> converted value.

    Raises:
        typer.Exit: With code 2 when a pair is malformed, names a column
            the model does not map, names a column ``create`` owns, or
            carries a value the column type rejects.
    """
    columns = _mapped_columns(user_model)
    data: dict[str, Any] = {}
    for pair in pairs:
        name, separator, raw = pair.partition("=")
        name = name.strip()
        if not separator or not name:
            typer.echo(
                f"error: --set expects 'column=value', got {pair!r}",
                err=True,
            )
            raise typer.Exit(2)
        if name in _OWN_FLAG_COLUMNS:
            typer.echo(
                f"error: --set {name}=... is not allowed; use "
                f"{_OWN_FLAG_COLUMNS[name]} instead.",
                err=True,
            )
            raise typer.Exit(2)
        if name not in columns:
            accepted = ", ".join(
                column for column in columns if column not in _OWN_FLAG_COLUMNS
            )
            typer.echo(
                f"error: {user_model.__name__} has no column {name!r}. "
                f"Accepted columns: {accepted}.",
                err=True,
            )
            raise typer.Exit(2)
        try:
            data[name] = _coerce_column_value(columns[name], raw)
        except (ValueError, TypeError) as exc:
            typer.echo(f"error: --set {name}={raw!r}: {exc}", err=True)
            raise typer.Exit(2) from exc
    return data


def _missing_required_columns(
    user_model: type[BaseUserModel],
    provided: dict[str, Any],
) -> list[str]:
    """List columns the insert would send as ``NULL`` against ``NOT NULL``.

    A column counts as missing when the database requires a value, no
    Python-side or server-side default supplies one, it is not the
    primary key, ``create`` does not write it from its own options, and
    ``--set`` did not provide it.

    Args:
        user_model (type[BaseUserModel]): The concrete user model.
        provided (dict[str, Any]): Values already collected via ``--set``.

    Returns:
        list[str]: The column names still missing, in mapper order.
    """
    missing: list[str] = []
    for name, column in _mapped_columns(user_model).items():
        if name in provided or name in _OWN_FLAG_COLUMNS:
            continue
        if column.primary_key or column.nullable:
            continue
        if column.default is not None or column.server_default is not None:
            continue
        missing.append(name)
    return missing


def _fill_required_columns(
    user_model: type[BaseUserModel],
    provided: dict[str, Any],
) -> dict[str, Any]:
    """Complete ``provided`` with the required columns still missing.

    On a terminal each missing column is prompted for, mirroring what
    the ``--admin``/``--no-admin`` prompt already does. Without a TTY
    there is nobody to ask, so the run fails naming every column the
    insert would have sent as ``NULL`` — which is the error the database
    would have raised anyway, minus the stack trace.

    Args:
        user_model (type[BaseUserModel]): The concrete user model.
        provided (dict[str, Any]): Values collected via ``--set``.

    Returns:
        dict[str, Any]: ``provided`` plus the prompted values.

    Raises:
        typer.Exit: With code 2 when a required column is missing in a
            non-interactive run, is answered with an empty string, or is
            answered with a value the column type rejects.
    """
    missing = _missing_required_columns(user_model, provided)
    if not missing:
        return provided
    if not _user_loaders._stdin_is_interactive():
        listed = ", ".join(missing)
        typer.echo(
            f"error: {user_model.__name__} requires a value for: {listed}. "
            f"Pass each one as --set <column>=<value>.",
            err=True,
        )
        raise typer.Exit(2)
    columns = _mapped_columns(user_model)
    filled = dict(provided)
    for name in missing:
        answer = typer.prompt(name).strip()
        if not answer:
            typer.echo(f"error: {name} is required.", err=True)
            raise typer.Exit(2)
        try:
            filled[name] = _coerce_column_value(columns[name], answer)
        except (ValueError, TypeError) as exc:
            typer.echo(f"error: {name}={answer!r}: {exc}", err=True)
            raise typer.Exit(2) from exc
    return filled
