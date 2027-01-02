# Convite de usuário

Uma pessoa convida a Ana por e-mail, já com o papel definido. A Ana abre o link,
confere e aceita. Parece um token com validade, mas quatro detalhes costumam sair
errados:

- o token gravado em texto puro: quem lê a tabela aceita qualquer convite;
- o `EXPIRED` gravado na hora em que alguém abre o link: o convite que ninguém
  abriu nunca aparece vencido;
- dois cliques no mesmo link criando duas contas;
- a criação da conta falhar depois de o convite já ter sido queimado.

O módulo `tempest_fastapi_sdk.invitations` cuida dos quatro. O que o aceite cria é
seu, numa função que você passa.

!!! info "Sem extra"
    O módulo usa só o núcleo do SDK. O exemplo abaixo também usa `[auth]` (hash de
    senha), `[email]` (envio), `[sqlite]` (banco) e o `uvicorn`:
    `uv add "tempest-fastapi-sdk[auth,email,sqlite]" uvicorn`.

## O exemplo inteiro

Copie para `main.py`. Ele usa SQLite, cria as tabelas e recebe o usuário por
header, para você experimentar sem login.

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

Suba um servidor de e-mail de teste e a aplicação:

```bash
docker run -d --rm -p 127.0.0.1:1025:1025 -p 127.0.0.1:8025:8025 axllent/mailpit
uv run uvicorn main:app

curl -X POST localhost:8000/demo/setup
# {"admin_id":"2f1b..."}

curl -X POST localhost:8000/api/invitations \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"email": "ana@example.com", "team": "Finance", "role": "approver"}'
```

O e-mail chega em `http://localhost:8025`, com o link. Copie o token dele e veja o
que a tela de aceite recebe:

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

O papel não aparece: a prévia só mostra do `payload` as chaves que você listou em
`public_payload_keys`. Aceite mandando `{"token": "...", "password": "..."}` para
`/api/invitations/accept`: a conta nasce com o papel `approver`.

!!! danger "Troque o header por um login de verdade"
    O `X-User-Id` serve só para o exemplo. Use a dependência de usuário do
    [Auth flow](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/auth-flow.md) nas rotas de quem convida. `preview` e `accept`
    continuam públicas: quem prova alguma coisa ali é o token.

## O token aparece uma vez

`create` devolve um `IssuedInvitation`: a linha gravada em `invitation` e o token
em claro em `token`. No banco fica só o SHA-256. O `repr` do objeto omite o token,
então logar o objeto não vaza o link.

Repare em duas escolhas do exemplo:

- a resposta de quem convida **não traz o token**. Quem abre o link prova que lê
  aquela caixa de e-mail, e por isso o aceite pode preencher `email_verified_at`;
- o link leva o token depois do `#`. O navegador não manda essa parte ao servidor,
  então ela não vai para log de acesso; a página lê e envia no corpo do `POST`.

## Enviar o e-mail

O SDK não envia nada: você escolhe o canal. No exemplo é o `EmailUtils`
([Email transacional](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/email.md)) numa `BackgroundTasks`, que roda depois do commit.

!!! warning "Mande depois do commit"
    Dentro de uma transação aberta, o e-mail sairia mesmo que ela fosse desfeita
    depois, com um link que não existe. Se o envio falhar, use `reissue`: o token
    antigo não tem como ser recuperado.

## O aceite

O `accept` marca o convite e chama a sua função na mesma transação:

- se ela levantar exceção, o convite volta a ficar pendente, e o que ela gravou é
  desfeito. No exemplo, um e-mail que já tem conta responde `409` e o convite
  continua valendo;
- se dois aceites chegam juntos, o segundo espera o primeiro. Quando o primeiro
  termina bem, o segundo recebe `INVITATION_ALREADY_ACCEPTED`; quando falha, o
  segundo assume.

`accept` devolve o que a sua função devolver.

!!! warning "Grave pela `session` que você recebe"
    O que for gravado em outra sessão não é desfeito quando algo falha. Também não
    faça commit nem mande e-mail dentro da função: a transação ainda pode voltar.

### Convidar quem já tem conta

Para entrar num grupo, a função cria o vínculo em vez da conta. Compare o e-mail do
convite com o de quem está logado, senão um link encaminhado dá acesso a outra
pessoa:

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

## Listar por status

`status` é calculado na leitura, no Python e no SQL, a partir de `accepted_at`,
`cancelled_at`, `is_active` e `expires_at`. Não existe coluna de status nem job para
marcar vencidos, e o filtro funciona como em qualquer coluna:

```bash
curl "localhost:8000/api/invitations?status=expired" -H "X-User-Id: 2f1b..."
```

| `status` | Quando |
| --- | --- |
| `pending` | pode ser aceito |
| `accepted` | foi aceito |
| `cancelled` | foi cancelado, ou a linha foi desativada (`is_active`) |
| `expired` | passou de `expires_at` sem aceite nem cancelamento |

## Cancelar e reenviar

`cancel` só vale para convite pendente. `reissue` troca o token e recomeça a
validade, também de um convite vencido. O link antigo para de funcionar na hora.

Conferir **quem** pode cancelar ou reenviar é seu; no exemplo, só administrador.

!!! tip "Mais de um convite para o mesmo e-mail"
    É permitido, porque a mesma pessoa pode ser convidada para dois grupos. Se no
    seu caso só cabe um, procure antes de criar, com
    `filters={"email": ..., "status": "pending"}`, e chame `reissue`. Dois pedidos
    no mesmo instante ainda podem criar dois convites; quem impede a conta dupla é
    o e-mail único da tabela de usuários.

## Os erros

| Código | HTTP | Quando |
| --- | --- | --- |
| `INVITATION_NOT_FOUND` | 404 | token ou id desconhecido, ou token trocado por `reissue` |
| `INVITATION_ALREADY_ACCEPTED` | 409 | já foi aceito |
| `INVITATION_CANCELLED` | 410 | foi cancelado ou desativado |
| `INVITATION_EXPIRED` | 410 | passou da validade |

Os três últimos só aparecem para quem tem o token ou o id. As rotas públicas não
recebem e-mail, então não servem para descobrir quem foi convidado.

## A migração

`tempest db revision -m "invitations"` gera a partir do seu model:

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

!!! tip "Sem classe própria"
    `make_invitation_model()` monta a mesma tabela. Com `id` de usuário inteiro,
    passe `user_id_type=int`; numa classe sua, herde de `BaseIntInvitationModel`.

## Recap

- `create` devolve o token uma vez; o banco guarda só o hash.
- `preview` mostra só o que você escolheu.
- `accept` marca e cria na mesma transação: ou os dois, ou nenhum.
- `status` é calculado na leitura e filtra em SQL.
- `reissue` invalida o link antigo; o e-mail é seu.

Referência completa em
[`tempest_fastapi_sdk.invitations`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/admin-data-api/invitations.md).
