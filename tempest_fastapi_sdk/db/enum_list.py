"""A column holding a list of enum values, typed on both sides.

:class:`~tempest_fastapi_sdk.db.enums.TempestEnum` covers one value per
row. A list of them — the roles an invite grants, the features of a plan —
used to be a hand-written ``TypeDecorator`` over ``JSON``, and without one
the read hands back ``list[str]`` in an attribute annotated
``list[RoleEnum]``, which no type-checker notices.

```python
class InviteModel(BaseModel):
    roles: Mapped[list[RoleEnum]] = mapped_column(EnumList(RoleEnum), default=list)
```

:class:`EnumList` stores each member's ``.value`` in a JSON array, hands
back members, and tracks in-place changes (``invite.roles.append(...)``) on
every ORM mapping without a wrapper.
"""

from __future__ import annotations

import enum
import functools
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, ClassVar, Self, SupportsIndex, cast

from sqlalchemy import JSON, Column, Table, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapper
from sqlalchemy.types import TypeDecorator, TypeEngine

logger = logging.getLogger(__name__)

_keep_unreadable: ContextVar[bool] = ContextVar(
    "tempest_enum_list_keep_unreadable", default=False
)
"""Whether a read hands back what it cannot convert; the admin turns it on."""


@contextmanager
def unreadable_lists(*, keep: bool) -> Iterator[None]:
    """Choose what a read does with a list its enum does not cover.

    Internal to the admin, whose pages are where such a row gets fixed. With
    ``keep``, every :class:`EnumList` read in this context gives an
    :class:`UnreadableEnumList` instead of raising or dropping values. It is
    a context variable because a column type sees neither the session nor the
    execution options of the statement it converts for.

    Args:
        keep (bool): ``True`` to keep the stored value, ``False`` for the
            strict read, also inside a block that keeps.

    Yields:
        None: The block that reads.
    """
    token = _keep_unreadable.set(keep)
    try:
        yield
    finally:
        _keep_unreadable.reset(token)


class UnknownEnumValueError(ValueError):
    """A list holds a value its enum does not declare.

    Raised when such a value is assigned, appended or bound, and when a row
    read from the database holds one — typically a member removed from the
    enum while old rows still carry it.

    Attributes:
        enum_class (type[enum.Enum]): The enum that was expected.
        values (list[object]): Every value of the list it does not declare.
        column (str | None): ``"<table>.<column>"`` for a value that reached
            the database layer, the attribute name for an assignment, or
            ``None`` when neither is known.
    """

    def __init__(
        self,
        enum_class: type[enum.Enum],
        values: list[object],
        column: str | None = None,
    ) -> None:
        """Record what was refused.

        Args:
            enum_class (type[enum.Enum]): The enum that was expected.
            values (list[object]): The values it does not declare.
            column (str | None): Where the list lives, when known.
        """
        super().__init__(enum_class, values, column)
        self.enum_class: type[enum.Enum] = enum_class
        self.values: list[object] = values
        self.column: str | None = column

    def __str__(self) -> str:
        """Name the column, the values and the enum.

        Returns:
            str: One sentence, with the values the enum accepts.
        """
        found = ", ".join(repr(value) for value in self.values)
        accepted = ", ".join(repr(member.value) for member in self.enum_class)
        where = f"{self.column}: " if self.column else ""
        return (
            f"{where}{found} not in {self.enum_class.__name__} "
            f"(accepted values: {accepted})"
        )


def _to_member[EnumT: enum.Enum](
    enum_class: type[EnumT], value: object
) -> EnumT | None:
    """Return the member ``value`` stands for.

    A member of another enum is not accepted even when both share the value:
    two ``StrEnum`` members with one value compare equal, so nothing later
    would tell them apart.

    Args:
        enum_class (type[EnumT]): The enum to read from.
        value (object): A member or a member's value.

    Returns:
        EnumT | None: The member, or ``None`` when the enum has none.
    """
    if isinstance(value, enum_class):
        return value
    if isinstance(value, enum.Enum):
        return None
    try:
        return enum_class(value)
    except ValueError:
        return None


def _to_members[EnumT: enum.Enum](
    enum_class: type[EnumT],
    values: Iterable[object],
    column: str | None = None,
) -> list[EnumT]:
    """Convert values into members, refusing the ones the enum lacks.

    Args:
        enum_class (type[EnumT]): The enum to read from.
        values (Iterable[object]): Members or their values.
        column (str | None): Where the list lives, for the error.

    Returns:
        list[EnumT]: The members, in the same order, repetitions included.

    Raises:
        UnknownEnumValueError: When any value is not in the enum.
    """
    members: list[EnumT] = []
    unknown: list[object] = []
    for value in values:
        member = _to_member(enum_class, value)
        if member is None:
            unknown.append(value)
        else:
            members.append(member)
    if unknown:
        raise UnknownEnumValueError(enum_class, unknown, column)
    return members


class TrackedEnumList[EnumT: enum.Enum](MutableList[EnumT]):
    """The list an :class:`EnumList` attribute holds on a mapped instance.

    A ``list`` that reports every in-place change to its row, and converts
    or refuses what goes in at the line that writes it, instead of at the
    flush. Each enum gets its own subclass (:func:`_tracked_class`), which
    is how ``coerce`` — a classmethod SQLAlchemy calls with the attribute
    name and the value only — knows the enum.

    Attributes:
        enum_class (type[enum.Enum]): The enum of the members.
    """

    enum_class: ClassVar[type[enum.Enum]]

    def __init__(self, values: Iterable[object] = ()) -> None:
        """Convert ``values`` into members.

        Args:
            values (Iterable[object]): Members or their values.

        Raises:
            UnknownEnumValueError: When any value is not in the enum.
        """
        super().__init__(self._members(values))

    def _members(
        self, values: Iterable[object], attribute: str | None = None
    ) -> list[EnumT]:
        """Convert ``values``, naming the attribute that holds this list.

        Args:
            values (Iterable[object]): Members or their values.
            attribute (str | None): The attribute name; ``None`` reads it
                from the row this list belongs to, if any.

        Returns:
            list[EnumT]: The members.
        """
        name = attribute or next(iter(self._parents.values()), None)
        return _to_members(cast("type[EnumT]", self.enum_class), values, name)

    def json_values(self) -> object:
        """Return what the database stores for this list.

        Returns:
            object: A list with each member's ``.value``; for an
            :class:`UnreadableEnumList`, the stored JSON, whatever it is.
        """
        return [member.value for member in self]

    @classmethod
    def coerce(cls, key: str, value: object) -> Self | None:
        """Turn an assigned value into a tracked list.

        Args:
            key (str): The attribute name.
            value (object): What was assigned or loaded.

        Returns:
            Self | None: A tracked copy, or ``value`` itself when it is one
            already; ``None`` stays ``None``.

        Raises:
            TypeError: When ``value`` is neither a list nor a tuple.
            UnknownEnumValueError: When it holds a value outside the enum.
        """
        if value is None or isinstance(value, cls):
            return value
        _require_sequence(cls.enum_class, value, key)
        members = _to_members(cls.enum_class, cast("Iterable[object]", value), key)
        return cls(members)

    def __reduce_ex__(self, proto: SupportsIndex) -> tuple[Any, ...]:
        """Pickle through the enum, since the per-enum class has no import path.

        Args:
            proto (SupportsIndex): The pickle protocol.

        Returns:
            tuple[Any, ...]: The rebuild function and its arguments.
        """
        return (_rebuild_tracked, (self.enum_class, list(self)))

    def __setitem__(
        self, index: SupportsIndex | slice, value: EnumT | Iterable[EnumT]
    ) -> None:
        """Replace one member, or a slice of them.

        Args:
            index (SupportsIndex | slice): What to replace.
            value (EnumT | Iterable[EnumT]): A member, or an iterable of
                them for a slice.
        """
        if isinstance(index, slice):
            super().__setitem__(index, self._members(cast("Iterable[object]", value)))
        else:
            super().__setitem__(index, self._members([value])[0])

    def __imul__(self, count: SupportsIndex) -> Self:
        """Repeat the list in place.

        ``MutableList`` does not override this one, so ``row.roles *= 2``
        changed the list without marking the row.

        Args:
            count (SupportsIndex): How many times to repeat.

        Returns:
            Self: This list.
        """
        result = super().__imul__(count)
        self.changed()
        return result

    def append(self, x: EnumT) -> None:
        """Add one member at the end.

        Args:
            x (EnumT): The member.
        """
        super().append(self._members([x])[0])

    def extend(self, x: Iterable[EnumT]) -> None:
        """Add members at the end; ``+=`` goes through here too.

        Args:
            x (Iterable[EnumT]): The members.
        """
        super().extend(self._members(x))

    def insert(self, i: SupportsIndex, x: EnumT) -> None:
        """Add one member at a position.

        Args:
            i (SupportsIndex): The position.
            x (EnumT): The member.
        """
        super().insert(i, self._members([x])[0])


@functools.cache
def _tracked_class(enum_class: type[enum.Enum]) -> type[TrackedEnumList[Any]]:
    """Return the :class:`TrackedEnumList` subclass bound to an enum.

    Args:
        enum_class (type[enum.Enum]): The enum.

    Returns:
        type[TrackedEnumList[Any]]: The same class for the same enum.
    """
    return type(
        f"Tracked{enum_class.__name__}List",
        (TrackedEnumList,),
        {"enum_class": enum_class, "__doc__": TrackedEnumList.__doc__},
    )


class UnreadableEnumList(TrackedEnumList[Any]):
    """A stored value the enum does not cover, kept for the admin to show.

    As a list it holds the members it could read and, in their places, the
    stored values it could not; JSON that is not an array leaves it empty.
    It is never written: binding one raises :attr:`reason`.

    Attributes:
        stored (object): The decoded JSON, as the row has it.
        reason (UnknownEnumValueError | TypeError): What a strict read raises.
    """

    def __init__(
        self, stored: object, reason: UnknownEnumValueError | TypeError
    ) -> None:
        """Keep a value and the error it gives.

        Args:
            stored (object): The decoded JSON.
            reason (UnknownEnumValueError | TypeError): The error.
        """
        items = stored if isinstance(stored, list) else []
        members = [_to_member(self.enum_class, item) for item in items]
        list.__init__(
            self,
            [
                item if member is None else member
                for item, member in zip(items, members, strict=True)
            ],
        )
        self.stored: object = stored
        self.reason: UnknownEnumValueError | TypeError = reason

    def json_values(self) -> object:
        """Return the stored JSON.

        Returns:
            object: :attr:`stored`.
        """
        return self.stored


@functools.cache
def _unreadable_class(enum_class: type[enum.Enum]) -> type[UnreadableEnumList]:
    """Return the :class:`UnreadableEnumList` subclass bound to an enum.

    It is also a subclass of the enum's :func:`_tracked_class`, whose
    ``coerce`` runs on every loaded value and lets its own instances through.

    Args:
        enum_class (type[enum.Enum]): The enum.

    Returns:
        type[UnreadableEnumList]: The same class for the same enum.
    """
    return type(
        f"Unreadable{enum_class.__name__}List",
        (UnreadableEnumList, _tracked_class(enum_class)),
        {"__doc__": UnreadableEnumList.__doc__},
    )


def _rebuild_tracked(
    enum_class: type[enum.Enum], members: list[enum.Enum]
) -> TrackedEnumList[Any]:
    """Rebuild a tracked list from its pickle.

    Args:
        enum_class (type[enum.Enum]): The enum.
        members (list[enum.Enum]): The members.

    Returns:
        TrackedEnumList[Any]: The list.
    """
    return _tracked_class(enum_class)(members)


def _require_sequence(
    enum_class: type[enum.Enum], value: object, column: str | None
) -> None:
    """Refuse anything but a list or a tuple.

    A ``str`` would be read as its characters and a ``set`` has no order to
    store, so neither is guessed at.

    Args:
        enum_class (type[enum.Enum]): The enum, for the message.
        value (object): The value to check.
        column (str | None): Where the list lives, when known.

    Raises:
        TypeError: When ``value`` is neither a list nor a tuple.
    """
    if isinstance(value, list | tuple):
        return
    where = f"{column}: " if column else ""
    raise TypeError(
        f"{where}expected a list of {enum_class.__name__}, got {type(value).__name__}"
    )


class EnumList[EnumT: enum.Enum](TypeDecorator[list[EnumT]]):
    """A list of enum members, stored as a JSON array of their values.

    ```python
    roles: Mapped[list[RoleEnum]] = mapped_column(EnumList(RoleEnum), default=list)
    grants: Mapped[list[RoleEnum] | None] = mapped_column(EnumList(RoleEnum))
    ```

    The column is ``JSON``, and ``JSONB`` on PostgreSQL: its ``json`` type
    has no equality operator, so ``WHERE roles = ...``, ``DISTINCT`` and
    ``GROUP BY`` fail on it. ``JSONB`` keeps the array's order and its
    repetitions.

    * **Writing** a value outside the enum raises
      :class:`UnknownEnumValueError`: on assignment and on ``append`` and the
      like for a mapped instance, on execution for a Core statement (there
      wrapped by SQLAlchemy in ``StatementError``). A member's value
      (``"admin"``) is accepted and becomes the member, which is what a
      ``BaseSchema`` dump holds.
    * **Reading** a value the enum no longer declares raises the same error,
      naming the column, the value and the enum. ``drop_unknown=True`` leaves
      it out of the list instead and logs a warning.
    * **In-place changes** are persisted: every mapping of this type gets a
      list that marks the row as changed.
    * ``None`` is SQL ``NULL``, never the JSON ``null``.

    The database does not check the members: there is no ``ENUM`` type and no
    ``CHECK``, so adding a member to the enum needs no migration, and removing
    one is a data migration you write.

    Attributes:
        impl (JSON): The wrapped type.
        cache_ok (bool): Safe to cache: the enum and ``drop_unknown`` are
            both part of the key.
        hashable (bool): ``False``, since the value is a list.
    """

    impl = JSON(none_as_null=True)
    cache_ok = True
    hashable = False

    def __init__(self, enum_class: type[EnumT], drop_unknown: bool = False) -> None:
        """Bind the column to an enum.

        ``drop_unknown`` is not keyword-only on purpose: SQLAlchemy builds the
        type's cache key from the positional parameters and skips the others.

        Args:
            enum_class (type[EnumT]): The enum of the members. Its values
                must be ``str`` or ``int``, which JSON gives back unchanged.
            drop_unknown (bool): Read a row holding a value the enum does
                not declare by leaving that value out and logging a warning.
                The row keeps it until the list is written again. Writing
                such a value is refused either way.

        Raises:
            TypeError: When ``enum_class`` is not an enum, or a member's
                value is neither ``str`` nor ``int``.
        """
        if not (isinstance(enum_class, type) and issubclass(enum_class, enum.Enum)):
            raise TypeError(f"EnumList expects an enum class, got {enum_class!r}")
        for member in enum_class:
            if not isinstance(member.value, str | int):
                raise TypeError(
                    f"{member} has a {type(member.value).__name__} value; "
                    "EnumList stores str and int values only"
                )
        super().__init__()
        self.enum_class: type[EnumT] = enum_class
        self.drop_unknown: bool = drop_unknown
        self._column_name: str | None = None

    @property
    def python_type(self) -> type[list[EnumT]]:
        """Return the Python type values of this column carry.

        Returns:
            type[list[EnumT]]: Always :class:`list`.
        """
        return list

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[object]:
        """Pick ``JSONB`` on PostgreSQL and ``JSON`` everywhere else.

        Args:
            dialect (Dialect): The dialect in use.

        Returns:
            TypeEngine[object]: The type the DDL emits.
        """
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB(none_as_null=True))
        return dialect.type_descriptor(JSON(none_as_null=True))

    def to_members(self, value: object) -> list[EnumT]:
        """Convert a list of members or values, as a write does.

        Args:
            value (object): A list or a tuple.

        Returns:
            list[EnumT]: The members.

        Raises:
            TypeError: When ``value`` is neither a list nor a tuple.
            UnknownEnumValueError: When it holds a value outside the enum.
        """
        _require_sequence(self.enum_class, value, self._column_name)
        return _to_members(
            self.enum_class, cast("Iterable[object]", value), self._column_name
        )

    def process_bind_param(
        self, value: object, dialect: Dialect
    ) -> list[object] | None:
        """Turn members into the values the array stores.

        Args:
            value (object): The value being bound.
            dialect (Dialect): The dialect in use.

        Returns:
            list[object] | None: The values, or ``None`` for SQL ``NULL``.
        """
        if value is None:
            return None
        if isinstance(value, UnreadableEnumList):
            raise value.reason
        return [member.value for member in self.to_members(value)]

    def process_result_value(
        self, value: object, dialect: Dialect
    ) -> list[EnumT] | None:
        """Turn the stored array into members.

        Args:
            value (object): The decoded JSON.
            dialect (Dialect): The dialect in use.

        Returns:
            list[EnumT] | None: The members, or ``None`` for ``NULL``.

        Raises:
            TypeError: When the column holds JSON that is not an array.
            UnknownEnumValueError: When the array holds a value outside the
                enum and ``drop_unknown`` is off.
        """
        if value is None:
            return None
        try:
            return self.to_members(value)
        except (UnknownEnumValueError, TypeError) as exc:
            if _keep_unreadable.get():
                return _unreadable_class(self.enum_class)(value, exc)
            if not self.drop_unknown or isinstance(exc, TypeError):
                raise
            logger.warning("dropped on read — %s", exc)
        return [
            member
            for item in cast("list[object]", value)
            if (member := _to_member(self.enum_class, item)) is not None
        ]


@event.listens_for(EnumList, "before_parent_attach", propagate=True)
def _own_type(type_: EnumList[Any], column: Column[Any]) -> None:
    """Give each column its own copy of the type, so an error can name it.

    One ``EnumList(RoleEnum)`` instance may be reused across columns, and a
    mixin's column is copied into each table.

    Args:
        type_ (EnumList[Any]): The type being attached.
        column (Column[Any]): The column taking it.
    """
    own = type_.copy()
    column.type = own
    event.listen(column, "after_parent_attach", functools.partial(_name_type, own))


def _name_type(type_: EnumList[Any], column: Column[Any], table: Table) -> None:
    """Record ``"<table>.<column>"`` once the column joins its table.

    Declarative names the column after creating it, so the name is only
    certain here.

    Args:
        type_ (EnumList[Any]): The column's type.
        column (Column[Any]): The column.
        table (Table): The table it joined.
    """
    type_._column_name = f"{table.fullname}.{column.name}"


@event.listens_for(Mapper, "mapper_configured")
def _track_enum_lists(mapper: Mapper[Any], class_: type[Any]) -> None:
    """Track in-place changes on every mapped :class:`EnumList` attribute.

    Args:
        mapper (Mapper[Any]): The mapper just configured.
        class_ (type[Any]): Its class.
    """
    for prop in mapper.column_attrs:
        type_ = prop.columns[0].type
        if isinstance(type_, EnumList):
            enum_class: type[enum.Enum] = type_.enum_class
            _tracked_class(enum_class).associate_with_attribute(
                getattr(class_, prop.key)
            )


__all__: list[str] = [
    "EnumList",
    "TrackedEnumList",
    "UnknownEnumValueError",
]
