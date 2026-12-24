"""The optional flows of :func:`~tempest_fastapi_sdk.auth.make_auth_router`.

A service that does not offer password recovery, or changes e-mail
addresses only from a back office, names the flow in
``make_auth_router(exclude=...)`` and every route of it stays out of the
application and of the OpenAPI schema — by flow, never by path, so a
renamed route cannot come back unnoticed.
"""

from __future__ import annotations

from collections.abc import Collection

from tempest_fastapi_sdk.core.enums import BaseStrEnum


class AuthFlowEnum(BaseStrEnum):
    """A group of auth routes that is mounted, or left out, as a whole.

    Login, refresh, logout and ``/me`` belong to no flow: the router always
    mounts them. Signup has its own switch (``AUTH_SIGNUP_ENABLED`` /
    ``allow_signup=False``). The backend-rendered pages of a flow
    (``AUTH_BACKEND_LINKS``) leave with its JSON routes.

    Attributes:
        ACTIVATION: ``/activate/{token}`` and ``/activation/request``.
        PASSWORD_RESET: ``/password-reset/request``, ``/confirm`` and the
            ``/password-reset/{token}`` pages.
        PASSWORD_CHANGE: ``/password-change``.
        EMAIL_VERIFY: ``/email-verify/request``, ``/confirm`` and the
            ``/email-verify/{token}`` page.
        EMAIL_CHANGE: ``/email-change/request``, ``/confirm`` and the
            ``/email-change/{token}`` page. The confirmation also opens the
            links of :attr:`EMAIL_RECOVERY`.
        EMAIL_RECOVERY: ``/email-recovery/request``, mounted only when
            ``AUTH_EMAIL_RECOVERY_ENABLED`` is on.
        MFA: ``/mfa/*``, mounted only when ``AUTH_MFA_ENABLED`` is on.
        WEBAUTHN: ``/webauthn/*``, mounted only when
            ``AUTH_WEBAUTHN_ENABLED`` is on.
        OAUTH: ``/oauth/*``, mounted only when ``AUTH_OAUTH_ENABLED`` is on.
    """

    ACTIVATION = "activation"
    PASSWORD_RESET = "password_reset"
    PASSWORD_CHANGE = "password_change"
    EMAIL_VERIFY = "email_verify"
    EMAIL_CHANGE = "email_change"
    EMAIL_RECOVERY = "email_recovery"
    MFA = "mfa"
    WEBAUTHN = "webauthn"
    OAUTH = "oauth"


def resolve_excluded_flows(
    exclude: Collection[AuthFlowEnum],
) -> frozenset[AuthFlowEnum]:
    """Validate ``exclude`` and freeze it.

    A name that is no flow would leave its routes mounted while the service
    believes they are gone, so it is refused instead of ignored.

    Args:
        exclude (Collection[AuthFlowEnum]): The flows to leave out. The
            string value of a member (``"password_reset"``) is accepted too,
            for a list read from settings.

    Returns:
        frozenset[AuthFlowEnum]: The flows, as members.

    Raises:
        ValueError: When an entry names no flow, or when ``exclude`` is a
            single flow instead of a collection of them.
    """
    if isinstance(exclude, str):
        raise ValueError(
            f"exclude takes a collection of AuthFlowEnum, got {str(exclude)!r}; "
            "wrap it: exclude={AuthFlowEnum...}."
        )
    known = {flow.value for flow in AuthFlowEnum}
    unknown = sorted(str(entry) for entry in exclude if entry not in known)
    if unknown:
        raise ValueError(
            f"Unknown auth flow in exclude: {', '.join(unknown)}. "
            f"Valid flows: {', '.join(sorted(known))}."
        )
    return frozenset(AuthFlowEnum(entry) for entry in exclude)


__all__: list[str] = [
    "AuthFlowEnum",
    "resolve_excluded_flows",
]
