---
description: "Use to serve versioned terms and a privacy policy and to prove consent (LGPD); covers version files, SHA-256, pending status, optional Redis and the migration."
---

# Legal documents and consent

Every product serves a privacy policy and terms of use, and has to prove that the
person agreed. Storing `accepted = true` is not enough: the proof is **which text**
they accepted, when and from where. And when the text changes, you have to ask
again.

The `tempest_fastapi_sdk.legal` module solves it with files. Each version is a
`v<N>.md` in your repository, and the one in force has the highest number.
Publishing a new version is adding a file.

!!! info "No extra"
    The module uses only the SDK core. Redis is optional and comes in through a
    `Protocol`, so the `[cache]` extra is not required.

## The files

The folder has one subfolder per document type:

```text
data/legal/
├── privacy/
│   └── v1.md
└── terms/
    ├── v1.md
    └── v2.md
```

Each file starts with a header, and the text follows:

```markdown
---
published_at: 2026-12-01T00:00:00-03:00
---
# Termos de uso

Use com carinho.
```

`published_at` is required and must carry a timezone. Everything is read when the
API starts: a missing folder, a broken header or a `V2.md` that would be ignored
stops the boot, with the file's name in the message.

!!! danger "Never edit a published version"
    The acceptance stores the text's SHA-256. If you fix a comma in `v1.md`, the
    old acceptances no longer match the file and the proof gets weaker. If the
    text changed, create `v2.md`.

## The whole example

Create `data/legal/terms/v1.md` and `data/legal/privacy/v1.md` as above and copy
this into `main.py`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import StrEnum
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.legal import (
    BaseLegalAcceptanceModel,
    LegalDocuments,
    LegalService,
    make_legal_acceptance_model,
    make_legal_router,
)


class LegalKindEnum(StrEnum):
    TERMS = "terms"
    PRIVACY = "privacy"


class UserModel(BaseUserModel):
    __tablename__ = "users"


LegalAcceptanceModel = make_legal_acceptance_model()

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
documents: LegalDocuments = LegalDocuments("data/legal", LegalKindEnum)


def build_legal(session: AsyncSession) -> LegalService[BaseLegalAcceptanceModel]:
    return LegalService(documents, BaseRepository(session, model=LegalAcceptanceModel))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await db.disconnect()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.get_session_context() as session:
        yield session


async def current_user_id(x_user_id: UUID = Header()) -> UUID:
    return x_user_id


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(
    make_legal_router(
        documents=documents,
        service_factory=build_legal,
        session_factory=get_session,
        current_user_id=current_user_id,
    )
)


@app.post("/demo/users")
async def create_user(email: str) -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=email, hashed_password="demo")
        session.add(user)
        await session.flush()
        user_id: UUID = user.id
    return {"id": user_id}
```

Run it and read the document, with no user at all:

```bash
uv run uvicorn main:app

curl localhost:8000/api/legal/terms
```

```json
{
  "kind": "terms",
  "version": 1,
  "published_at": "2026-12-01T00:00:00-03:00",
  "content": "# Termos de uso\n\nUse com carinho.",
  "content_sha256": "c93e7254c21ba2638e3ec34678ccd6e52e85281e112049b36fe7cdddea9c0900"
}
```

Now accept and see what is missing:

```bash
curl -X POST "localhost:8000/demo/users?email=ana@example.com"
# {"id":"2f1b..."}

curl -X POST localhost:8000/api/legal/terms/accept \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" -d '{"version": 1}'

curl localhost:8000/api/legal/status -H "X-User-Id: 2f1b..."
```

```json
{
  "items": [
    {
      "kind": "terms",
      "current_version": 1,
      "accepted_version": 1,
      "accepted_at": "2026-12-24T14:53:59.972804Z",
      "pending": false
    },
    {
      "kind": "privacy",
      "current_version": 1,
      "accepted_version": null,
      "accepted_at": null,
      "pending": true
    }
  ],
  "pending": true
}
```

| Route | Who calls | What it does |
| --- | --- | --- |
| `GET /api/legal/{kind}` | anyone | returns the version in force |
| `POST /api/legal/{kind}/accept` | user | records the acceptance of the version in force |
| `GET /api/legal/status` | user | says what is left to accept |

Add `terms/v2.md` and restart: the `status` goes back to `pending: true` for the
terms, with no migration and nothing to run.

## Accepting what was read

The person opens version 1, version 2 comes out, and only then they tap "accept".
Recording 2 would prove consent to a text they did not see. So the app sends in
the body the version that was on the screen. If another one came out, the answer
is `409` with the version to show:

```json
{
  "detail": "A newer version of this document must be read first",
  "code": "LEGAL_VERSION_OUTDATED",
  "details": {"kind": "terms", "version": 2}
}
```

The body is optional. Without it, the version in force on the server counts.

Accepting again returns the **first** acceptance, with its original time. Two taps
at the same time end in a single row, because user, type and version are unique in
the database.

!!! warning "IP behind a proxy"
    The acceptance stores the IP and the `User-Agent` (cut at 255 characters).
    Behind a proxy, the connection's IP is the proxy's. Pass
    `trusted_ip_header="x-real-ip"` to `make_legal_router`, with the header your
    proxy **overwrites**. A header the client can send proves nothing.

## Several replicas

With nothing else, each process keeps the texts in memory. During a rolling
deploy, an old replica still answers version 1 while the new one already answers 2.
If that matters to you, give the replicas a common place:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.legal import LegalDocuments

redis: Redis = Redis.from_url("redis://localhost:6379/0")
documents: LegalDocuments = LegalDocuments(
    "data/legal", ["terms", "privacy"], store=redis
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Publish this replica's versions before serving."""
    await documents.warm_up()
    yield
    await redis.aclose()
```

`warm_up` publishes this replica's versions and never replaces a newer one with an
older one. With Redis down, the error goes to the log and the file answers.

## Deleting the account

By default, the database **refuses** to delete a user who has an acceptance
(`ON DELETE RESTRICT`), so the proof does not disappear by accident. Decide what
your retention policy says. If the acceptance should go along, say it in the
factory:

```python
from tempest_fastapi_sdk.legal import make_legal_acceptance_model

LegalAcceptanceModel = make_legal_acceptance_model(ondelete="CASCADE")
```

## In the admin panel

An acceptance is evidence, so nobody edits it, an operator included. Register the
table for reading only:

```python
from tempest_fastapi_sdk.admin import AdminModel, AdminSite

from src.db.models import LegalAcceptanceModel


def register_legal(site: AdminSite) -> None:
    """Show the acceptances, and let nobody change them."""
    site.register(
        AdminModel(
            model=LegalAcceptanceModel,
            list_display=["user_id", "kind", "version", "accepted_at"],
            can_create=False,
            can_edit=False,
            can_delete=False,
        )
    )
```

## The migration

It is a single table, and it does not change when a new version comes out.
`tempest db revision -m "legal acceptances"` generates this from your model:

```python
import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def upgrade() -> None:
    """Create the table of acceptances."""
    op.create_table(
        "legal_acceptances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("accepted_at", UtcDateTime(timezone=True), nullable=False),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_legal_acceptances"),
        sa.UniqueConstraint(
            "user_id",
            "kind",
            "version",
            name="uq_legal_acceptances_user_id_kind_version",
        ),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("legal_acceptances")
```

!!! tip "Integer keys"
    If your user's `id` is an integer, pass `user_id_type=int` to the factory.
    Writing the class by hand, subclass `BaseIntLegalAcceptanceModel`, or
    `BaseUUIDLegalAcceptanceModel` with a UUID key.

## Recap

- One `v<N>.md` file per version; the one in force is the highest `N`.
- An acceptance stores version, SHA-256, time, IP and `User-Agent`, once.
- A new version turns the `status` back to pending by itself.
- Send the version on the screen when accepting, and do not edit a published one.

Full reference at
[`tempest_fastapi_sdk.legal`](../../../reference/documents-files/legal/).
