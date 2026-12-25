"""Exceptions raised by :mod:`tempest_fastapi_sdk.invitations`.

One ``code`` per reason, so the page behind the link can say what happened.
None of them carries the invited address: a token that is not recognized
answers the same whether or not somebody was ever invited.
"""

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.conflict import ConflictException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException


class InvitationNotFoundException(NotFoundException):
    """Raised when no invitation has this token or id.

    Also what the previous link answers after a reissue: its hash is no
    longer stored anywhere.
    """

    message: str = "Invitation not found"
    code: str = "INVITATION_NOT_FOUND"


class InvitationAlreadyAcceptedException(ConflictException):
    """Raised when the invitation was accepted before.

    The loser of two simultaneous accepts gets this one.
    """

    message: str = "This invitation was already accepted"
    code: str = "INVITATION_ALREADY_ACCEPTED"


class InvitationCancelledException(AppException):
    """Raised when the invitation was cancelled, or its row deactivated."""

    status_code: int = 410
    message: str = "This invitation was cancelled"
    code: str = "INVITATION_CANCELLED"


class InvitationExpiredException(AppException):
    """Raised when the invitation is past ``expires_at``."""

    status_code: int = 410
    message: str = "This invitation has expired"
    code: str = "INVITATION_EXPIRED"


__all__: list[str] = [
    "InvitationAlreadyAcceptedException",
    "InvitationCancelledException",
    "InvitationExpiredException",
    "InvitationNotFoundException",
]
