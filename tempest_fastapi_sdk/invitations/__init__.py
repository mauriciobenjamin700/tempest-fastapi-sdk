"""Invitations by e-mail: single-use token, expiry and accept.

* :func:`make_invitation_model` / :class:`BaseInvitationModel` — the table,
  with ``status`` computed on read and filterable in SQL;
* :class:`InvitationService` — :meth:`~InvitationService.create` returns the
  plaintext token once, :meth:`~InvitationService.preview` shows the public
  side, :meth:`~InvitationService.accept` claims the invitation and runs the
  project's :class:`ProvisionInvitation` in one unit of work,
  :meth:`~InvitationService.cancel` and :meth:`~InvitationService.reissue`
  manage a pending one.

Only the SHA-256 of a token is stored, and nothing is mailed: delivering the
link is the project's.

Re-exports use the PEP 484 ``from x import Y as Y`` form combined with
``__all__`` so every type-checker accepts them.
"""

from tempest_fastapi_sdk.invitations.models import (
    BaseIntInvitationModel as BaseIntInvitationModel,
)
from tempest_fastapi_sdk.invitations.models import (
    BaseInvitationModel as BaseInvitationModel,
)
from tempest_fastapi_sdk.invitations.models import (
    BaseUUIDInvitationModel as BaseUUIDInvitationModel,
)
from tempest_fastapi_sdk.invitations.models import (
    InvitationStatusEnum as InvitationStatusEnum,
)
from tempest_fastapi_sdk.invitations.models import (
    make_invitation_model as make_invitation_model,
)
from tempest_fastapi_sdk.invitations.schemas import (
    InvitationPreviewSchema as InvitationPreviewSchema,
)
from tempest_fastapi_sdk.invitations.service import (
    DEFAULT_INVITATION_TTL as DEFAULT_INVITATION_TTL,
)
from tempest_fastapi_sdk.invitations.service import (
    InvitationService as InvitationService,
)
from tempest_fastapi_sdk.invitations.service import (
    IssuedInvitation as IssuedInvitation,
)
from tempest_fastapi_sdk.invitations.service import (
    ProvisionInvitation as ProvisionInvitation,
)

__all__: list[str] = [
    "DEFAULT_INVITATION_TTL",
    "BaseIntInvitationModel",
    "BaseInvitationModel",
    "BaseUUIDInvitationModel",
    "InvitationPreviewSchema",
    "InvitationService",
    "InvitationStatusEnum",
    "IssuedInvitation",
    "ProvisionInvitation",
    "make_invitation_model",
]
