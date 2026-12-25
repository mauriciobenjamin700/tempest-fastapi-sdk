"""Clicks competing for the same invitation, each on its own connection.

The proof is the PostgreSQL run (``uv run pytest tests/invitations -m
docker``), where statements of different sessions really interleave. SQLite
runs the same scenarios, but it lets one writer in at a time over the whole
file.

``test_the_naive_check_provisions_twice`` keeps the rest honest: the same
harness, reading the row first and writing it later, accepts twice.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AppException, AsyncDatabaseManager
from tempest_fastapi_sdk.invitations import BaseInvitationModel
from tempest_fastapi_sdk.utils import utcnow
from tests.invitations._app import (
    Account,
    Invitation,
    accounts,
    invite,
    read,
    service_for,
)

CLICKS: int = 12


async def _slow_account(session: AsyncSession, invitation: BaseInvitationModel) -> str:
    """Create an account the database would accept twice, holding the claim.

    A random address, so a unique e-mail cannot be what stops the second one.

    Args:
        session (AsyncSession): The service's session.
        invitation (BaseInvitationModel): The claimed invitation.

    Returns:
        str: ``"provisioned"``.
    """
    session.add(Account(email=f"{uuid4()}@example.com", hashed_password="x"))
    await session.flush()
    await asyncio.sleep(0.05)
    return "provisioned"


async def _accept(db: AsyncDatabaseManager, start: asyncio.Event, token: str) -> str:
    """Accept on a session of its own.

    Args:
        db (AsyncDatabaseManager): The database.
        start (asyncio.Event): Releases every click together.
        token (str): The link's token.

    Returns:
        str: ``"provisioned"``, or the refusal's code.
    """
    async with db.get_session_context() as session:
        await start.wait()
        try:
            return await service_for(session).accept(token, provision=_slow_account)
        except AppException as refused:
            return refused.code


async def _race(
    *calls: Coroutine[object, object, str], start: asyncio.Event
) -> list[str]:
    """Start every call at once and collect the answers.

    Args:
        *calls (Coroutine[object, object, str]): Coroutines waiting on
            ``start``.
        start (asyncio.Event): The starting signal.

    Returns:
        list[str]: The answers, in order.
    """
    running = asyncio.gather(*calls)
    await asyncio.sleep(0.05)
    start.set()
    return await running


async def test_one_click_provisions(db: AsyncDatabaseManager) -> None:
    """Twelve clicks on one link: one account and eleven refusals."""
    issued = await invite(db)
    start = asyncio.Event()

    answers = await _race(
        *(_accept(db, start, issued.token) for _ in range(CLICKS)), start=start
    )

    assert answers.count("provisioned") == 1
    assert answers.count("INVITATION_ALREADY_ACCEPTED") == CLICKS - 1
    assert await accounts(db) == 1


async def test_the_second_click_takes_over_when_the_first_fails(
    db: AsyncDatabaseManager,
) -> None:
    """The waiting accept is not refused by a claim that was taken back."""
    issued = await invite(db)
    claimed = asyncio.Event()

    async def fails_late(session: AsyncSession, invitation: BaseInvitationModel) -> str:
        claimed.set()
        await asyncio.sleep(0.2)
        raise RuntimeError("no seats left")

    async def first() -> str:
        async with db.get_session_context() as session:
            with pytest.raises(RuntimeError):
                await service_for(session).accept(issued.token, provision=fails_late)
        return "failed"

    answers = list(await asyncio.gather(first(), _accept(db, claimed, issued.token)))
    assert answers == [
        "failed",
        "provisioned",
    ]
    assert (await read(db, issued.invitation.id)).status == "accepted"
    assert await accounts(db) == 1


@pytest.mark.parametrize("rival", ["cancel", "reissue"])
async def test_the_inviter_acts_during_the_accept(
    db: AsyncDatabaseManager, rival: str
) -> None:
    """Whoever claims first wins; the other learns it was accepted."""
    issued = await invite(db)
    claimed = asyncio.Event()

    async def slow(session: AsyncSession, invitation: BaseInvitationModel) -> str:
        claimed.set()
        return await _slow_account(session, invitation)

    async def accept() -> str:
        async with db.get_session_context() as session:
            return await service_for(session).accept(issued.token, provision=slow)

    async def act(invitation_id: UUID) -> str:
        await claimed.wait()
        async with db.get_session_context() as session:
            service = service_for(session)
            try:
                if rival == "cancel":
                    await service.cancel(invitation_id)
                else:
                    await service.reissue(invitation_id)
            except AppException as refused:
                return refused.code
        return "done"

    answers = list(await asyncio.gather(accept(), act(issued.invitation.id)))
    assert answers == [
        "provisioned",
        "INVITATION_ALREADY_ACCEPTED",
    ]


@pytest.mark.parametrize("db", ["postgres"], indirect=True)
@pytest.mark.docker
async def test_the_naive_check_provisions_twice(db: AsyncDatabaseManager) -> None:
    """Reading the status first and writing it later loses the race.

    The barrier holds both clicks between the read and the write, so the race
    happens on every run.
    """
    issued = await invite(db)
    start = asyncio.Event()
    both_read = asyncio.Barrier(2)

    async def naive() -> str:
        async with db.get_session_context() as session:
            await start.wait()
            invitation = (await session.scalars(select(Invitation))).one()
            status = invitation.status
            await both_read.wait()
            if status != "pending":
                return "refused"
            await session.execute(update(Invitation).values(accepted_at=utcnow()))
            return await _slow_account(session, issued.invitation)

    assert await _race(naive(), naive(), start=start) == ["provisioned"] * 2
    assert await accounts(db) == 2
