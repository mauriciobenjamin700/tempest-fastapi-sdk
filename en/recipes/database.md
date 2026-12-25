# Database

This is the layer every Tempest service uses to talk to PostgreSQL
(production) or SQLite (development/tests) over **SQLAlchemy 2.0 async**.
It exists so you never rewrite the same engine, the same per-request
session, the same CRUD and the same pagination in every project.

!!! info "Installation"
    The database core ships with `tempest-fastapi-sdk`. The async drivers
    come via extras — `uv add "tempest-fastapi-sdk[postgres]"` (PostgreSQL,
    pulls in `asyncpg`) or `[sqlite]` (SQLite in dev, pulls in `aiosqlite`).

There are four pieces, and you'll meet them one at a time:

| Piece | Symbol | What for |
| --- | --- | --- |
| Base model | `BaseModel` | The four canonical columns (`id` / `is_active` / `created_at` / `updated_at`) + serialization helpers. |
| Connection | `AsyncDatabaseManager` | Engine, pool, per-request session, `health_check`. |
| Repository | `BaseRepository[Model]` | Async CRUD, convention-based filters, bulk ops, pagination. |
| Migrations | `AlembicHelper` | Alembic bootstrap, autogenerate, CI drift gate. |

Plus three opt-ins that show up when the domain asks for them: the
**mixins** (`SoftDeleteMixin`, `AuditMixin`, `MFAMixin`), **cursor
pagination**, and the **`SlowQueryLogger`**.

!!! tip "How to read the subpages"
    They are progressive. Start with the model, connect the database, stand up
    a repository, learn the filters, then pagination, migrations and
    observability. Every code block is a complete file — copy, paste, run.
    If you only want the API reference, jump to
    [Reference »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/reference.md).

## Where each task lives

Use this table to open only the subpage for the task at hand; they are listed in reading order.

| Subpage | What it solves |
| --- | --- |
| [1. The base model](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/models.md) | Use to declare tables with `BaseModel`: centralized table names, the constraint naming convention and the helpers you get for free. |
| [2. Connect to the database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/connection.md) | Use to open the engine and sessions with `AsyncDatabaseManager`: per-request session, lifespan, health check, use outside a request and SQLite (WAL, foreign keys). |
| [3. The repository](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/repository.md) | Use for async CRUD with `BaseRepository`: direct or subclass mode, constraint errors, eager-loading, signals and `F`/`Q` expressions. |
| [4. Convention-based filters](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/filters.md) | Use to filter with `field__operator` and know when a key or value is refused and how pagination inherits the operators. |
| [5. Bulk operations](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/bulk.md) | Use to write many rows at once, keeping or bypassing the unit of work, including idempotent inserts (ON CONFLICT DO NOTHING) and create-or-return by natural key (`get_or_create`, `add_or_return`). |
| [6. Soft-delete and auditing (mixins)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/mixins.md) | Use to add soft-delete, `created_by`/`updated_by` and the user's preferred language through mixins. |
| [7. Pagination](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/pagination.md) | Use to paginate by offset ("page 3 of 12") or by cursor (large tables) and restrict sortable columns and page size. |
| [8. Alembic migrations](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/migrations.md) | Use to bootstrap Alembic, generate and apply revisions, block drift in CI and migrate constraints from the old convention. |
| [9. Detect slow queries](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/slow-queries.md) | Use to log queries above a threshold with `SlowQueryLogger` and count each request's queries with `QueryCounter`. |
| [Adopt an existing schema](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/existing-schema.md) | Use to adopt the SDK on a database already in production: integer keys, naive UTC timestamps and tables without `is_active`, composing `BaseModel`'s mixins. |
| [Deletion impact](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/deletion-impact.md) | Use to show, before confirming, what a delete removes, detaches or is refused by, with `deletion_impact`. |
| [Pool metrics](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/pool-metrics.md) | Use to measure the SQLAlchemy pool with `PoolMetrics`: connections in use, overflow, wait for a connection, timeouts and hold time. |

## Recap

- `BaseModel` brings `id`, `is_active`, `created_at` and `updated_at`; you
  declare only your domain columns, and the Alembic hook keeps that order in
  generated migrations.
- A composite constraint is named after every column
  (`uq_books_title_release_year`); a database created before that fix
  migrates with the `RENAME`s `legacy_constraint_renames` writes.
- One `AsyncDatabaseManager` per application, in `resources.py` — not one per
  request.
- `BaseRepository` works instantiated for plain CRUD and subclassed once real
  queries appear; a filter is a dict with predictable conventions, and `None`
  on a bare column is `IS NULL`.
- Bulk work comes in two families: the one that hands the instances back
  (`add_all`, `update_many`) and the one that does not, but is a single trip to
  the database.
- A mixin joins when the domain asks for it: soft-delete and auditing cost a
  column, and the filter is yours — `SoftDeleteMixin` installs no global
  filter, so hiding a deleted row means passing `{"deleted_at": None}`.
- Pagination has two shapes with different purposes: `paginate` to walk pages,
  `cursor_paginate` for a list that grows while the user reads it.
- Migrations are `init` once, `revision --autogenerate` per change, `upgrade` on
  deploy — and `SlowQueryLogger` on the engine shows the slow query with
  `EXPLAIN` before a user complains.

## Next steps

The subpages above cover the core. The advanced database features have dedicated
recipes:

- [Multi-tenant »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/multi-tenant.md) — `TenantScopedRepository` for
  per-tenant isolation.
- [Audit trail »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/audit-trail.md) — `BaseAuditLogModel`, `add_audited` /
  `update_audited` / `delete_audited` (who changed what, in the same tx).
- [Transactional outbox »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/outbox.md) — `BaseOutboxModel` + `OutboxRelay`,
  `save_with_outbox` to publish events atomically with the write.
- [Offline sync »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/offline-sync.md) — `changes_since` + delta pagination
  for offline-first clients.
- [Safe deploys »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/deploy-safety.md) — destructive migrations + graceful
  shutdown.
- [Testing »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing.md) — in-memory SQLite, fixtures, `create_tables`.
