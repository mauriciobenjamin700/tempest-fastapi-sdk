"""Admin action and lens for accounts that never confirmed their e-mail."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from tempest_fastapi_sdk.admin.actions import (
    ActionHandler,
    AdminActionContext,
    AdminActionResult,
    admin_action,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.auth import UserAuthService

SEND_EMAIL_VERIFICATION_ACTION: Final[str] = "send_email_verification"
"""Stable name of the action in the submitted form."""


def make_send_email_verification_action(
    service: UserAuthService,
    *,
    label: str = "Enviar link de confirmação de e-mail",
) -> ActionHandler:
    """Build the action that mails the verification link to selected users.

    Pair it with a lens that lists who is missing:
    ``Lens("Sem e-mail confirmado", filters={"email_verified_at": None})``.

    Args:
        service (UserAuthService): The project's service, with its
            ``EmailUtils``.
        label (str): Dropdown label shown to the operator.

    Returns:
        ActionHandler: The decorated action, for ``AdminModel(actions=)``.
    """

    @admin_action(label=label, name=SEND_EMAIL_VERIFICATION_ACTION)
    async def send_email_verification(ctx: AdminActionContext) -> AdminActionResult:
        """Mail every selected account that still has to confirm.

        Args:
            ctx (AdminActionContext): The selection and the session.

        Returns:
            AdminActionResult: ``success`` when every link went out,
            ``warning`` with the count of accounts left out otherwise, and
            ``error`` when this configuration cannot prove an address.
        """
        users = await ctx.repository.list(filters={"id": ctx.ids})
        sent = 0
        for user in users:
            try:
                sent += await service.send_email_verification(ctx.db_session, user=user)
            except RuntimeError as exc:
                return AdminActionResult(str(exc), category="error")
        left = len(users) - sent
        if left:
            return AdminActionResult(
                f"{sent} link(s) enviado(s); {left} conta(s) sem envio: já "
                "confirmada, inativa, não aceita link por e-mail ou o "
                "servidor recusou a mensagem.",
                category="warning",
            )
        return AdminActionResult(f"{sent} link(s) enviado(s).")

    return send_email_verification


__all__: list[str] = [
    "SEND_EMAIL_VERIFICATION_ACTION",
    "make_send_email_verification_action",
]
