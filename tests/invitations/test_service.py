"""What each call of the invitation service does, on both dialects."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AppException, AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import (
    InvitationAlreadyAcceptedException,
    InvitationCancelledException,
    InvitationExpiredException,
    InvitationNotFoundException,
)
from tempest_fastapi_sdk.invitations import (
    BaseInvitationModel,
    InvitationService,
    InvitationStatusEnum,
)
from tempest_fastapi_sdk.invitations import models as invitation_models
from tempest_fastapi_sdk.utils import hash_opaque_token, utcnow
from tests.invitations._app import (
    Account,
    Invitation,
    accounts,
    create_account,
    expire,
    invite,
    read,
    service_for,
)


async def _explode(session: AsyncSession, invitation: BaseInvitationModel) -> str:
    """Write an account and then fail.

    Args:
        session (AsyncSession): The service's session.
        invitation (BaseInvitationModel): The claimed invitation.

    Returns:
        str: Never.

    Raises:
        RuntimeError: Always.
    """
    await create_account(session, invitation)
    raise RuntimeError("no seats left")


async def _spoil(db: AsyncDatabaseManager, how: str) -> str:
    """Create an invitation and take it out of ``pending``.

    Args:
        db (AsyncDatabaseManager): The database.
        how (str): ``accepted``, ``cancelled``, ``deactivated`` or ``expired``.

    Returns:
        str: Its token.
    """
    issued = await invite(db)
    async with db.get_session_context() as session:
        service = service_for(session)
        if how == "accepted":
            await service.accept(issued.token, provision=create_account)
        elif how == "cancelled":
            await service.cancel(issued.invitation.id)
        elif how == "deactivated":
            await session.execute(
                update(Invitation)
                .where(Invitation.id == issued.invitation.id)
                .values(is_active=False)
            )
    if how == "expired":
        await expire(db, issued.invitation.id)
    return issued.token


class TestToken:
    async def test_only_the_hash_is_stored_or_logged(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No column, log record or ``repr`` has the plaintext."""
        with caplog.at_level(logging.DEBUG):
            issued = await invite(db)
            async with db.get_session_context() as session:
                await service_for(session).accept(
                    issued.token, provision=create_account
                )
                row = (
                    await session.execute(
                        text("SELECT * FROM invitation_test_invitations")
                    )
                ).one()

        assert issued.token not in str(tuple(row))
        assert hash_opaque_token(issued.token) in tuple(row)
        assert issued.token not in caplog.text
        assert issued.token not in repr(issued)

    async def test_the_address_is_normalized(self, db: AsyncDatabaseManager) -> None:
        issued = await invite(db, "  Ana@Example.COM ")

        assert issued.invitation.email == "ana@example.com"

    @pytest.mark.parametrize("ttl", [timedelta(0), timedelta(days=-1)])
    async def test_a_lifetime_must_be_positive(
        self, db: AsyncDatabaseManager, ttl: timedelta
    ) -> None:
        async with db.get_session_context() as session:
            repository = BaseRepository(session, model=Invitation)
            with pytest.raises(ValueError, match="ttl must be positive"):
                InvitationService(repository, ttl=ttl)
            with pytest.raises(ValueError, match="ttl must be positive"):
                await InvitationService(repository).create(email="a@b.co", ttl=ttl)

    async def test_the_lifetime_of_one_link(self, db: AsyncDatabaseManager) -> None:
        async with db.get_session_context() as session:
            issued = await service_for(session).create(
                email="a@b.co", ttl=timedelta(hours=1)
            )

        left = issued.invitation.expires_at - utcnow()
        assert timedelta(minutes=59) < left <= timedelta(hours=1)


class TestPreview:
    async def test_shows_only_the_public_side(self, db: AsyncDatabaseManager) -> None:
        issued = await invite(db)
        async with db.get_session_context() as session:
            preview = await service_for(session).preview(issued.token)

        assert preview.model_dump() == {
            "email": "ana@example.com",
            "expires_at": issued.invitation.expires_at,
            "payload": {"team": "Finance"},
        }

    async def test_shows_no_payload_by_default(self, db: AsyncDatabaseManager) -> None:
        issued = await invite(db)
        async with db.get_session_context() as session:
            service = InvitationService(BaseRepository(session, model=Invitation))
            preview = await service.preview(issued.token)

        assert preview.payload == {}


REFUSALS: list[tuple[str, type[AppException], int]] = [
    ("accepted", InvitationAlreadyAcceptedException, 409),
    ("cancelled", InvitationCancelledException, 410),
    ("deactivated", InvitationCancelledException, 410),
    ("expired", InvitationExpiredException, 410),
]


class TestRefusals:
    @pytest.mark.parametrize(("how", "expected", "status"), REFUSALS)
    async def test_each_reason_has_its_own_code(
        self,
        db: AsyncDatabaseManager,
        how: str,
        expected: type[AppException],
        status: int,
    ) -> None:
        """``preview`` and ``accept`` agree, and neither provisions."""
        token = await _spoil(db, how)
        before = await accounts(db)

        async with db.get_session_context() as session:
            with pytest.raises(expected) as previewed:
                await service_for(session).preview(token)
            with pytest.raises(expected) as accepted:
                await service_for(session).accept(token, provision=_explode)

        assert previewed.value.status_code == accepted.value.status_code == status
        assert previewed.value.code == accepted.value.code
        assert accepted.value.details == {}
        assert await accounts(db) == before

    async def test_unknown_token_and_id(self, db: AsyncDatabaseManager) -> None:
        async with db.get_session_context() as session:
            service = service_for(session)
            calls: list[Callable[[], Awaitable[object]]] = [
                lambda: service.preview("nope"),
                lambda: service.accept("nope", provision=_explode),
                lambda: service.cancel(uuid4()),
                lambda: service.reissue(uuid4()),
            ]
            for call in calls:
                with pytest.raises(InvitationNotFoundException) as refused:
                    await call()
                assert refused.value.status_code == 404

    def test_the_codes_are_distinct(self) -> None:
        codes = {
            InvitationNotFoundException.code,
            *(refusal.code for _, refusal, _ in REFUSALS),
        }

        assert codes == {
            "INVITATION_NOT_FOUND",
            "INVITATION_ALREADY_ACCEPTED",
            "INVITATION_CANCELLED",
            "INVITATION_EXPIRED",
        }


class TestAccept:
    async def test_provisions_and_returns_what_the_hook_did(
        self, db: AsyncDatabaseManager
    ) -> None:
        issued = await invite(db)
        async with db.get_session_context() as session:
            email = await service_for(session).accept(
                issued.token, provision=create_account
            )

        stored = await read(db, issued.invitation.id)
        assert email == "ana@example.com"
        assert stored.status is InvitationStatusEnum.ACCEPTED
        assert stored.accepted_at is not None
        assert await accounts(db) == 1

    async def test_the_hook_reads_the_whole_payload(
        self, db: AsyncDatabaseManager
    ) -> None:
        issued = await invite(db)

        async def roles(session: AsyncSession, invitation: BaseInvitationModel) -> str:
            return str(invitation.payload["roles"])

        async with db.get_session_context() as session:
            assert (
                await service_for(session).accept(issued.token, provision=roles)
                == "['approver']"
            )

    async def test_a_failed_hook_leaves_it_pending(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Neither the claim nor the half-made account stays."""
        issued = await invite(db)
        async with db.get_session_context() as session:
            with pytest.raises(RuntimeError, match="no seats left"):
                await service_for(session).accept(issued.token, provision=_explode)

        assert (await read(db, issued.invitation.id)).status == "pending"
        assert await accounts(db) == 0

        async with db.get_session_context() as session:
            await service_for(session).accept(issued.token, provision=create_account)
        assert await accounts(db) == 1

    async def test_a_failed_hook_caught_inside_the_callers_block(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The caller goes on and commits its own work, not the claim."""
        issued = await invite(db)
        async with db.get_session_context() as session, transaction(session):
            session.add(Account(email="kept@example.com", hashed_password="x"))
            with pytest.raises(RuntimeError):
                await service_for(session).accept(issued.token, provision=_explode)

        assert (await read(db, issued.invitation.id)).status == "pending"
        assert await accounts(db) == 1

    async def test_the_callers_rollback_takes_the_accept_back(
        self, db: AsyncDatabaseManager
    ) -> None:
        issued = await invite(db)
        with pytest.raises(RuntimeError, match="later step"):
            async with db.get_session_context() as session, transaction(session):
                await service_for(session).accept(
                    issued.token, provision=create_account
                )
                raise RuntimeError("later step")

        assert (await read(db, issued.invitation.id)).status == "pending"
        assert await accounts(db) == 0

    async def test_without_autocommit_the_caller_commits(
        self, db: AsyncDatabaseManager
    ) -> None:
        """A rollback after the accept undoes it, as with any repository write."""
        issued = await invite(db)
        async with db.get_session_context() as session:
            await service_for(session, autocommit=False).accept(
                issued.token, provision=create_account
            )
            await session.rollback()

        assert (await read(db, issued.invitation.id)).status == "pending"
        assert await accounts(db) == 0

    async def test_a_repository_write_in_the_hook_does_not_commit(
        self, db: AsyncDatabaseManager
    ) -> None:
        """An autocommit repository joins the accept instead of ending it."""
        issued = await invite(db)

        async def through_repository(
            session: AsyncSession, invitation: BaseInvitationModel
        ) -> None:
            await BaseRepository(session, model=Account).add(
                Account(email=invitation.email, hashed_password="x")
            )
            raise RuntimeError("after the write")

        async with db.get_session_context() as session:
            with pytest.raises(RuntimeError):
                await service_for(session).accept(
                    issued.token, provision=through_repository
                )

        assert (await read(db, issued.invitation.id)).status == "pending"
        assert await accounts(db) == 0


class TestCancelAndReissue:
    async def test_cancel(self, db: AsyncDatabaseManager) -> None:
        issued = await invite(db)
        async with db.get_session_context() as session:
            cancelled = await service_for(session).cancel(issued.invitation.id)

        assert cancelled.status is InvitationStatusEnum.CANCELLED

    @pytest.mark.parametrize(("how", "expected", "status"), REFUSALS)
    async def test_cancel_wants_a_pending_one(
        self,
        db: AsyncDatabaseManager,
        how: str,
        expected: type[AppException],
        status: int,
    ) -> None:
        token = await _spoil(db, how)
        async with db.get_session_context() as session:
            invitation = (await session.scalars(select(Invitation))).one()
            assert invitation.token_hash == hash_opaque_token(token)
            with pytest.raises(expected):
                await service_for(session).cancel(invitation.id)

    async def test_the_previous_link_stops_working(
        self, db: AsyncDatabaseManager
    ) -> None:
        issued = await invite(db)
        async with db.get_session_context() as session:
            again = await service_for(session).reissue(issued.invitation.id)
            with pytest.raises(InvitationNotFoundException):
                await service_for(session).accept(
                    issued.token, provision=create_account
                )
            await service_for(session).accept(again.token, provision=create_account)

        assert again.invitation.id == issued.invitation.id
        assert again.token != issued.token
        assert await accounts(db) == 1

    async def test_an_expired_one_comes_back(self, db: AsyncDatabaseManager) -> None:
        issued = await invite(db)
        await expire(db, issued.invitation.id)
        async with db.get_session_context() as session:
            again = await service_for(session).reissue(issued.invitation.id)

        assert again.invitation.status is InvitationStatusEnum.PENDING

    @pytest.mark.parametrize(("how", "expected", "status"), REFUSALS[:3])
    async def test_a_closed_one_does_not(
        self,
        db: AsyncDatabaseManager,
        how: str,
        expected: type[AppException],
        status: int,
    ) -> None:
        await _spoil(db, how)
        async with db.get_session_context() as session:
            invitation = (await session.scalars(select(Invitation))).one()
            with pytest.raises(expected):
                await service_for(session).reissue(invitation.id)


class TestListing:
    async def test_the_sql_status_matches_the_python_one(
        self, db: AsyncDatabaseManager
    ) -> None:
        """An expired invitation is listed as such without being opened."""
        for how in ("pending", "accepted", "cancelled", "deactivated", "expired"):
            await _spoil(db, how)

        async with db.get_session_context() as session:
            rows = (
                await session.execute(select(Invitation, Invitation.status))
            ).tuples()
            assert sorted((row.status.value, status) for row, status in rows) == [
                ("accepted", "accepted"),
                ("cancelled", "cancelled"),
                ("cancelled", "cancelled"),
                ("expired", "expired"),
                ("pending", "pending"),
            ]

            repository = BaseRepository(session, model=Invitation)
            for value, total in (
                ("expired", 1),
                (InvitationStatusEnum.CANCELLED, 2),
                (["pending", "accepted"], 2),
            ):
                page = await repository.paginate(filters={"status": value})
                assert page["total"] == len(page["items"]) == total

            counted = await session.execute(
                select(Invitation.status, func.count()).group_by(Invitation.status)
            )
            assert {str(status): count for status, count in counted.tuples()} == {
                "pending": 1,
                "accepted": 1,
                "cancelled": 2,
                "expired": 1,
            }

    async def test_a_query_built_earlier_reads_the_clock_when_it_runs(
        self, db: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        issued = await invite(db)
        expired = select(Invitation.id).where(
            Invitation.status == InvitationStatusEnum.EXPIRED
        )
        async with db.get_session_context() as session:
            assert (await session.scalars(expired)).all() == []
            later = utcnow() + timedelta(days=8)
            monkeypatch.setattr(invitation_models, "utcnow", lambda: later)
            fresh = select(Invitation.id).where(
                Invitation.status == InvitationStatusEnum.EXPIRED
            )
            assert (await session.scalars(fresh)).all() == [issued.invitation.id]
