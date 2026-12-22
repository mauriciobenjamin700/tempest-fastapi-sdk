"""The one lifecycle predicate every SDK principal reader applies.

An account can be switched off two ways the SDK ships: ``is_active =
False`` (``repository.soft_delete``) and
:meth:`~tempest_fastapi_sdk.db.SoftDeleteMixin.mark_deleted`, which stamps
``deleted_at`` and leaves ``is_active`` alone. Login, refresh, the bearer
and session user dependencies, the guards, OAuth, WebAuthn and the admin
login all ask :func:`account_is_live`, so an account deleted either way is
refused by all of them, not only by the queries the project filters itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_fastapi_sdk.db.mixins import SoftDeleteMixin

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def account_is_live(user: BaseUserModel) -> bool:
    """Return whether ``user`` may authenticate.

    Args:
        user (BaseUserModel): The account row.

    Returns:
        bool: ``True`` when ``is_active`` is set and, for a model with
        :class:`~tempest_fastapi_sdk.db.SoftDeleteMixin`, ``deleted_at`` is
        ``None``.
    """
    if not user.is_active:
        return False
    return not (isinstance(user, SoftDeleteMixin) and user.deleted_at is not None)


__all__: list[str] = ["account_is_live"]
