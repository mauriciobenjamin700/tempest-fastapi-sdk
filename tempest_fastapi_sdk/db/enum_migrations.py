"""Alembic support for enum columns: rendering, replacement, and detection.

Changing an enum's members is a schema change, and Alembic handles it
badly out of the box in three separate ways. This module fixes each one.

**1. The generated migration does not even import.** Alembic renders a
custom type subclass such as
:class:`~tempest_fastapi_sdk.db.enums.TempestEnum` through its
``user_module_prefix`` path, producing
``tempest_fastapi_sdk.db.enums.TempestEnum(...)`` in a file whose only
imports are ``alembic.op`` and ``sqlalchemy as sa``.
:func:`render_enum_types` renders it as a plain ``sa.Enum`` with the
values spelled out instead — which also makes the migration a real
snapshot, independent of what the Python enum looks like later.

**2. Autogenerate never notices a changed member list.** On PostgreSQL
the labels live in ``pg_enum``, which autogenerate does not compare; on
SQLite they live inside a ``CHECK`` constraint, which it does not
compare either. Adding a member is silently a no-op. Worse, on SQLite
the ``VARCHAR`` length only moves when the *longest* value changes, so
even ``compare_type`` catches nothing. :func:`sync_enum_types` closes
this by reading the database and diffing it against the metadata.

**3. The obvious fix is the one PostgreSQL refuses.**
``ALTER TYPE ... ADD VALUE`` cannot run in a transaction block on older
servers, cannot remove a value at all, and cannot reorder. The
:class:`ReplaceEnumOp` operation therefore renames the old type, creates
the new one, casts every dependent column across, and drops the old —
all of which is ordinary DDL that runs inside Alembic's transaction:

```sql
ALTER TYPE order_status_enum RENAME TO order_status_enum__old;
CREATE TYPE order_status_enum AS ENUM ('open', 'in_progress', 'done');
ALTER TABLE "order" ALTER COLUMN status TYPE order_status_enum
    USING status::text::order_status_enum;
DROP TYPE order_status_enum__old;
```

On SQLite the same operation rebuilds the table through
``batch_alter_table`` so the ``CHECK`` constraint follows.
"""

from __future__ import annotations

from tempest_fastapi_sdk.db._enum_autogenerate import (
    render_enum_types as render_enum_types,
)
from tempest_fastapi_sdk.db._enum_autogenerate import (
    sqlite_enum_checks as sqlite_enum_checks,
)
from tempest_fastapi_sdk.db._enum_autogenerate import sync_enum_types as sync_enum_types
from tempest_fastapi_sdk.db._enum_base import OLD_TYPE_SUFFIX as OLD_TYPE_SUFFIX
from tempest_fastapi_sdk.db._enum_base import SQLITE_DIALECT as SQLITE_DIALECT
from tempest_fastapi_sdk.db._enum_base import EnumColumnRef as EnumColumnRef
from tempest_fastapi_sdk.db._enum_base import EnumTypeState as EnumTypeState
from tempest_fastapi_sdk.db._enum_base import _check_column as _check_column
from tempest_fastapi_sdk.db._enum_base import _parse_check_values as _parse_check_values
from tempest_fastapi_sdk.db._enum_check_ops import (
    CreateEnumCheckOp as CreateEnumCheckOp,
)
from tempest_fastapi_sdk.db._enum_check_ops import CreateEnumTypeOp as CreateEnumTypeOp
from tempest_fastapi_sdk.db._enum_check_ops import DropEnumCheckOp as DropEnumCheckOp
from tempest_fastapi_sdk.db._enum_check_ops import DropEnumTypeOp as DropEnumTypeOp
from tempest_fastapi_sdk.db._enum_hooks import (
    create_enum_types_on_add_column as create_enum_types_on_add_column,
)
from tempest_fastapi_sdk.db._enum_hooks import (
    drop_enum_types_on_downgrade as drop_enum_types_on_downgrade,
)
from tempest_fastapi_sdk.db._enum_introspection import (
    _declared_enum_types as _declared_enum_types,
)
from tempest_fastapi_sdk.db._enum_introspection import (
    type_bound_check_include_object as type_bound_check_include_object,
)
from tempest_fastapi_sdk.db._enum_replace_ops import (
    RenameEnumTypeOp as RenameEnumTypeOp,
)
from tempest_fastapi_sdk.db._enum_replace_ops import ReplaceEnumOp as ReplaceEnumOp
from tempest_fastapi_sdk.db._enum_replace_ops import (
    postgresql_replace_statements as postgresql_replace_statements,
)

__all__: list[str] = [
    "OLD_TYPE_SUFFIX",
    "SQLITE_DIALECT",
    "CreateEnumCheckOp",
    "CreateEnumTypeOp",
    "DropEnumCheckOp",
    "DropEnumTypeOp",
    "EnumColumnRef",
    "EnumTypeState",
    "RenameEnumTypeOp",
    "ReplaceEnumOp",
    "create_enum_types_on_add_column",
    "drop_enum_types_on_downgrade",
    "postgresql_replace_statements",
    "render_enum_types",
    "sqlite_enum_checks",
    "sync_enum_types",
    "type_bound_check_include_object",
]
