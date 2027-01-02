---
description: "Use to invite someone by e-mail with a single-use token, an expiry and an accept; covers the model, service, routes, mailing the link, listing by status and migration."
---

# User invitations

Someone invites Ana by e-mail, with her role already set. Ana opens the link, checks
it and accepts. It looks like a token with an expiry, but four details usually go
wrong:

- the token stored in plain text: whoever reads the table accepts any invitation;
- `EXPIRED` written when somebody opens the link: an invitation nobody opened never
  shows as expired;
- two clicks on the same link creating two accounts;
- the account failing to be created after the invitation was already spent.

The `tempest_fastapi_sdk.invitations` module takes care of all four. What the accept
creates is yours, in a function you pass.

!!! info "No extra"
    The module uses only the SDK core. The example below also uses `[auth]` (password
    hashing), `[email]` (delivery), `[sqlite]` (database) and `uvicorn`:
    `uv add "tempest-fastapi-sdk[auth,email,sqlite]" uvicorn`.

## The whole example

Copy it into `main.py`. It uses SQLite, creates the tables and takes the user from a
header, so you can try it without a login.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, Header, Query, status
from pydantic import EmailStr, Field, SecretStr
from sqlalchemy import ForeignKey, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    BaseSchema,
    ForbiddenException,
    TempestAPIRouter,
    register_exception_handlers,
)
from tempest_fastapi_sdk.core import BaseStrEnum
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.invitations import (
    BaseUUIDInvitationModel,
    InvitationPreviewSchema,
    InvitationService,
    InvitationStatusEnum,
    IssuedInvitation,
)
from tempest_fastapi_sdk.schemas import BasePaginationSchema
from tempest_fastapi_sdk.utils import EmailUtils, PasswordUtils, utcnow

ACCEPT_PAGE: str = "https://app.example.com/invitation"

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
mailer: EmailUtils = EmailUtils("localhost", 1025, from_addr="no-reply@example.com")
passwords: PasswordUtils = PasswordUtils()


class RoleEnum(BaseStrEnum):
    MEMBER = "member"
    APPROVER = "approver"


class UserModel(BaseUserModel):
    __tablename__ = "users"

    role: Mapped[str] = mapped_column(String(20), default=RoleEnum.MEMBER.value)


class InvitationModel(BaseUUIDInvitationModel):
    __tablename__ = "invitations"

    invited_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )


class InvitationCreateSchema(BaseSchema):
    email: EmailStr
    team: str
    role: RoleEnum


class InvitationResponseSchema(BaseSchema):
    id: UUID
    email: str
    status: InvitationStatusEnum
    expires_at: datetime


class InvitationTokenSchema(BaseSchema):
    token: str


class InvitationAcceptSchema(InvitationTokenSchema):
    password: SecretStr = Field(min_length=12)


class AccountResponseSchema(BaseSchema):
    id: UUID
    email: str
    role: str


class TeamInvitationService:
    def __init__(self, session: AsyncSession) -> None:
        self.repository: BaseRepository[InvitationModel] = BaseRepository(
            session, model=InvitationModel
        )
        self.invitations: InvitationService[InvitationModel] = InvitationService(
            self.repository,
            ttl=timedelta(days=7),
            public_payload_keys=frozenset({"team"}),
        )

    async def create(
        self, data: InvitationCreateSchema, invited_by: UUID
    ) -> IssuedInvitation[InvitationModel]:
        return await self.invitations.create(
            email=data.email,
            invited_by=invited_by,
            payload={"team": data.team, "role": str(data.role)},
        )

    async def paginate(
        self, status: InvitationStatusEnum | None, page: int
    ) -> BasePaginationSchema[InvitationResponseSchema]:
        found = await self.repository.paginate(
            filters={"status": status} if status is not None else None, page=page
        )
        return BasePaginationSchema[InvitationResponseSchema](
            items=[
                InvitationResponseSchema.model_validate(item) for item in found["items"]
            ],
            total=found["total"],
            page=found["page"],
            page_size=found["page_size"],
            pages=found["pages"],
        )

    async def accept(self, data: InvitationAcceptSchema) -> AccountResponseSchema:
        async def create_account(
            session: AsyncSession, invitation: InvitationModel
        ) -> AccountResponseSchema:
            user = UserModel(
                email=invitation.email,
                hashed_password=await passwords.hash_async(
                    data.password.get_secret_value()
                ),
                role=str(invitation.payload["role"]),
                email_verified_at=utcnow(),
            )
            await BaseRepository(session, model=UserModel).add(user)
            return AccountResponseSchema.model_validate(user)

        return await self.invitations.accept(data.token, provision=create_account)


async def send_invitation(email: str, token: str) -> None:
    await mailer.send(
        email,
        subject="You have been invited",
        body=f"Accept the invitation: {ACCEPT_PAGE}#token={token}",
    )


async def get_service() -> AsyncIterator[TeamInvitationService]:
    async with db.get_session_context() as session:
        yield TeamInvitationService(session)


async def current_admin(x_user_id: Annotated[UUID, Header()]) -> UserModel:
    async with db.get_session_context() as session:
        user = await BaseRepository(session, model=UserModel).get_or_none(
            {"id": x_user_id, "is_admin": True, "is_active": True}
        )
    if user is None:
        raise ForbiddenException()
    return user


Service = Annotated[TeamInvitationService, Depends(get_service)]
Admin = Annotated[UserModel, Depends(current_admin)]

router = TempestAPIRouter(prefix="/api/invitations", tags=["invitations"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    data: InvitationCreateSchema,
    admin: Admin,
    service: Service,
    background: BackgroundTasks,
) -> InvitationResponseSchema:
    issued = await service.create(data, admin.id)
    background.add_task(send_invitation, issued.invitation.email, issued.token)
    return InvitationResponseSchema.model_validate(issued.invitation)


@router.get("")
async def list_invitations(
    admin: Admin,
    service: Service,
    status: InvitationStatusEnum | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> BasePaginationSchema[InvitationResponseSchema]:
    return await service.paginate(status, page)


@router.post("/preview")
async def preview_invitation(
    data: InvitationTokenSchema, service: Service
) -> InvitationPreviewSchema:
    return await service.invitations.preview(data.token)


@router.post("/accept", status_code=status.HTTP_201_CREATED)
async def accept_invitation(
    data: InvitationAcceptSchema, service: Service
) -> AccountResponseSchema:
    return await service.accept(data)


@router.post("/{invitation_id}/cancel")
async def cancel_invitation(
    invitation_id: UUID, admin: Admin, service: Service
) -> InvitationResponseSchema:
    cancelled = await service.invitations.cancel(invitation_id)
    return InvitationResponseSchema.model_validate(cancelled)


@router.post("/{invitation_id}/reissue")
async def reissue_invitation(
    invitation_id: UUID,
    admin: Admin,
    service: Service,
    background: BackgroundTasks,
) -> InvitationResponseSchema:
    issued = await service.invitations.reissue(invitation_id)
    background.add_task(send_invitation, issued.invitation.email, issued.token)
    return InvitationResponseSchema.model_validate(issued.invitation)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await db.disconnect()


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(router)


@app.post("/demo/setup")
async def setup() -> dict[str, UUID]:
    async with db.get_session_context() as session:
        admin = UserModel(
            email=f"{uuid4()}@example.com", hashed_password="demo", is_admin=True
        )
        session.add(admin)
        await session.flush()
        admin_id: UUID = admin.id
    return {"admin_id": admin_id}
```

Start a test mail server and the application:

```bash
docker run -d --rm -p 127.0.0.1:1025:1025 -p 127.0.0.1:8025:8025 axllent/mailpit
uv run uvicorn main:app

curl -X POST localhost:8000/demo/setup
# {"admin_id":"2f1b..."}

curl -X POST localhost:8000/api/invitations \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"email": "ana@example.com", "team": "Finance", "role": "approver"}'
```

The e-mail shows up at `http://localhost:8025`, with the link. Copy its token and see
what the accept page gets:

```bash
curl -X POST localhost:8000/api/invitations/preview \
  -H "Content-Type: application/json" -d '{"token": "..."}'
```

```json
{
  "email": "ana@example.com",
  "expires_at": "2027-01-01T12:00:00Z",
  "payload": {"team": "Finance"}
}
```

The role is not there: the preview shows only the `payload` keys you listed in
`public_payload_keys`. Accept by sending `{"token": "...", "password": "..."}` to
`/api/invitations/accept`: the account is born with the `approver` role.

!!! danger "Replace the header with a real login"
    `X-User-Id` is only for the example. Use the user dependency from the
    [Auth flow](auth-flow.md) on the inviter's routes. `preview` and `accept` stay
    public: there, the token is the proof.

## The token shows up once

`create` returns an `IssuedInvitation`: the stored row in `invitation` and the
plaintext token in `token`. The database keeps only the SHA-256. The object's `repr`
leaves the token out, so logging the object does not leak the link.

Two choices in the example are worth noticing:

- the inviter's response **does not carry the token**. Whoever opens the link proves
  they read that mailbox, which is why the accept may fill `email_verified_at`;
- the link puts the token after the `#`. The browser does not send that part to the
  server, so it reaches no access log; the page reads it and sends it in the `POST`
  body.

## Sending the e-mail

The SDK sends nothing: you choose the channel. The example uses `EmailUtils`
([Transactional email](email.md)) in a `BackgroundTasks`, which runs after the commit.

!!! warning "Send after the commit"
    Inside an open transaction, the e-mail would leave even if the transaction were
    undone later, with a link that does not exist. If the delivery fails, use
    `reissue`: the old token cannot be recovered.

## The accept

`accept` marks the invitation and calls your function in the same transaction:

- if it raises, the invitation goes back to pending and what it wrote is undone. In
  the example, an address that already has an account answers `409` and the invitation
  stays valid;
- if two accepts arrive together, the second waits for the first. When the first
  succeeds, the second gets `INVITATION_ALREADY_ACCEPTED`; when it fails, the second
  takes over.

`accept` returns whatever your function returns.

!!! warning "Write through the `session` you receive"
    What is written on another session is not undone when something fails. Do not
    commit or send e-mail inside the function either: the transaction may still roll
    back.

### Inviting someone who already has an account

To join a group, the function creates the membership instead of the account. Compare
the invitation's address with the logged-in one, or a forwarded link gives somebody
else access:

```python
from uuid import UUID

from sqlalchemy import ForeignKey, Uuid
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository, ForbiddenException
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.invitations import BaseUUIDInvitationModel, InvitationService


class MembershipModel(BaseModel):
    __tablename__ = "memberships"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    team_id: Mapped[UUID] = mapped_column(Uuid)


class InvitationForAnotherAccountException(ForbiddenException):
    code = "INVITATION_FOR_ANOTHER_ACCOUNT"
    message = "This invitation was sent to another address"


async def join_team(
    invitations: InvitationService[BaseUUIDInvitationModel],
    token: str,
    user: BaseUserModel,
) -> UUID:
    async def add_membership(
        session: AsyncSession, invitation: BaseUUIDInvitationModel
    ) -> UUID:
        if invitation.email != user.email:
            raise InvitationForAnotherAccountException()
        team_id = UUID(str(invitation.payload["team_id"]))
        await BaseRepository(session, model=MembershipModel).add(
            MembershipModel(user_id=user.id, team_id=team_id)
        )
        return team_id

    return await invitations.accept(token, provision=add_membership)
```

## Listing by status

`status` is computed on read, in Python and in SQL, from `accepted_at`,
`cancelled_at`, `is_active` and `expires_at`. There is no status column and no job to
mark expired ones, and the filter works as on any column:

```bash
curl "localhost:8000/api/invitations?status=expired" -H "X-User-Id: 2f1b..."
```

| `status` | When |
| --- | --- |
| `pending` | can be accepted |
| `accepted` | was accepted |
| `cancelled` | was cancelled, or its row was deactivated (`is_active`) |
| `expired` | went past `expires_at` without being accepted or cancelled |

## Cancelling and resending

`cancel` only takes a pending invitation. `reissue` replaces the token and restarts the
lifetime, of an expired invitation too. The old link stops working right away.

Checking **who** may cancel or resend is yours; in the example, administrators only.

!!! tip "More than one invitation for the same address"
    It is allowed, because the same person may be invited to two groups. If only one
    makes sense for you, look before creating, with
    `filters={"email": ..., "status": "pending"}`, and call `reissue`. Two requests at
    the same instant can still create two invitations; what prevents the double account
    is the unique e-mail of the user table.

## The errors

| Code | HTTP | When |
| --- | --- | --- |
| `INVITATION_NOT_FOUND` | 404 | unknown token or id, or a token replaced by `reissue` |
| `INVITATION_ALREADY_ACCEPTED` | 409 | was accepted before |
| `INVITATION_CANCELLED` | 410 | was cancelled or deactivated |
| `INVITATION_EXPIRED` | 410 | went past its lifetime |

The last three only show up for whoever has the token or the id. The public routes
take no e-mail address, so they cannot be used to find out who was invited.

## The migration

`tempest db revision -m "invitations"` generates it from your model:

```python
import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def upgrade() -> None:
    """Create the invitations."""
    op.create_table(
        "invitations",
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
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("expires_at", UtcDateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", UtcDateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_invitations"),
        sa.UniqueConstraint("token_hash", name="uq_invitations_token_hash"),
    )
    op.create_index("ix_invitations_email", "invitations", ["email"])
    op.create_index("ix_invitations_invited_by", "invitations", ["invited_by"])


def downgrade() -> None:
    """Drop the invitations."""
    op.drop_table("invitations")
```

!!! tip "Without a class of your own"
    `make_invitation_model()` builds the same table. If your user's `id` is an integer,
    pass `user_id_type=int`; in a class of yours, subclass `BaseIntInvitationModel`.

## Recap

- `create` returns the token once; the database keeps only the hash.
- `preview` shows only what you chose.
- `accept` marks and creates in the same transaction: both or neither.
- `status` is computed on read and filters in SQL.
- `reissue` invalidates the old link; the e-mail is yours.

Full reference at
[`tempest_fastapi_sdk.invitations`](../../../reference/admin-data-api/invitations/).
