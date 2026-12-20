"""Tests for the object-level permission framework."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

from tempest_fastapi_sdk import ForbiddenException
from tempest_fastapi_sdk.authz import (
    PermissionRegistry,
    check_permission,
    default_registry,
)


class User:
    """Minimal user stand-in with the attributes the resolvers read."""

    def __init__(
        self,
        *,
        is_admin: bool = False,
        permissions: tuple[str, ...] = (),
    ) -> None:
        self.id: UUID = uuid4()
        self.is_admin: bool = is_admin
        self.permissions: set[str] = set(permissions)


class Order:
    """Minimal owned object."""

    def __init__(self, owner_id: UUID) -> None:
        self.owner_id: UUID = owner_id


@pytest.fixture
def registry() -> PermissionRegistry:
    return PermissionRegistry()


class TestCheckPermission:
    async def test_raises_forbidden_on_deny(self, registry: PermissionRegistry) -> None:
        with pytest.raises(ForbiddenException, match=r"order\.delete"):
            await registry.check_permission(User(), "order.delete")


class TestModuleLevelHelpers:
    @pytest.fixture(autouse=True)
    def _clear_default(self) -> Iterator[None]:
        default_registry.clear()
        yield
        default_registry.clear()

    async def test_module_check_permission_raises(self) -> None:
        with pytest.raises(ForbiddenException):
            await check_permission(User(), "order.delete", Order(uuid4()))


class TestPermissionMixin:
    @pytest.fixture(autouse=True)
    def _clear_default(self) -> Iterator[None]:
        default_registry.clear()
        yield
        default_registry.clear()
