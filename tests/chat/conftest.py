"""Fixtures of the messenger suite (``test_messenger_*``).

They live in a ``conftest.py`` so every themed module of the suite gets the
same wired service and the same pool of seeded users without importing a
fixture by name. A module of this package that defines its own ``service``
fixture (``test_isolation``) keeps it: the module-level definition wins.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.chat import ChatService
from tests._seed import seed_users
from tests.chat._messenger_support import (
    _PEOPLE_PER_TEST,
    _People,
    _service,
    _User,
)


@pytest.fixture
async def service(session: AsyncSession) -> AsyncIterator[ChatService]:
    """Yield a fully wired chat service.

    Args:
        session (AsyncSession): The suite's session.

    Yields:
        ChatService: The service under test.
    """
    yield _service(session)


@pytest.fixture
async def person(session: AsyncSession) -> _People:
    """Seed users and return a dispenser of their ids.

    Args:
        session (AsyncSession): The suite's session.

    Returns:
        _People: Call it for one existing user id at a time.
    """
    return _People(await seed_users(session, _User, _PEOPLE_PER_TEST))
