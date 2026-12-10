"""Constants and module-level helpers of ``make_auth_router``.

Split out of ``auth/router.py`` (#1064); the public names are re-exported
from :mod:`tempest_fastapi_sdk.auth.router`, where they always lived.
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from fastapi import Request
from sqlalchemy import inspect as sa_inspect

from tempest_fastapi_sdk.auth.guards import require_active
from tempest_fastapi_sdk.auth.schemas import (
    WebAuthnCredentialSchema,
)
from tempest_fastapi_sdk.exceptions import (
    ValidationException,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from typing import Any

    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_webauthn_credential_model import (
        BaseWebAuthnCredentialModel,
    )


MFA_THROTTLE_MAX_ATTEMPTS: int = 5
"""Wrong codes one account may submit to ``/auth/mfa/verify`` per window."""

MFA_THROTTLE_WINDOW_SECONDS: int = 900
"""Length, in seconds, of the default ``/auth/mfa/verify`` failure window."""

LOGIN_THROTTLE_MAX_ATTEMPTS: int = 5
"""Wrong passwords one e-mail may submit to ``/auth/login`` per window."""

LOGIN_THROTTLE_WINDOW_SECONDS: int = 900
"""Length, in seconds, of the default ``/auth/login`` failure window."""

LOGIN_THROTTLED_MESSAGE: str = "too many login attempts, try again later"
"""``detail`` of the login ``429``.

The same text for an e-mail that exists and one that does not, so the
refusal tells an attacker nothing about which accounts are real.
"""

SIGNUP_THROTTLED_MESSAGE: str = "too many signup attempts, try again later"
"""``detail`` of the signup ``429``."""


SignupHook = Callable[
    ["AsyncSession", "Any", "Any"],
    "Coroutine[Any, Any, None]",
]
"""Post-create hook for ``POST /auth/signup``.

Awaited as ``on_signup(session, user, payload)`` right after the row is
inserted and before the commit, which is what makes it the place to
write the columns a product-specific ``signup_schema`` added: the
account and its extra fields become one transaction, so a rejected
field cannot leave a half-built user behind.

The second argument is the created row — an instance of the service's
own ``user_model`` — and the third is the validated body, an instance of
whatever ``signup_schema`` declared. **Annotate your hook with those two
concrete classes**, which is what makes ``user.phone = …`` type-check on
your side.

Both are ``Any`` here on purpose. Callable parameters are contravariant,
so an alias naming ``BaseUserModel`` and ``SignupSchema`` would reject
exactly the hook everyone writes — one typed against their own model and
their own schema — and push every consumer into a ``cast`` for no gain:
the SDK can only ever pass those two objects, so the narrowing is sound
and it is the consumer, not the SDK, that knows the real types.
"""


def _overridden_below(cls: type, overridden: str, reference: str) -> bool:
    """Tell whether ``cls`` redefines ``overridden`` below ``reference``.

    Walks the MRO instead of comparing to ``UserAuthService`` so the router
    keeps importing the service only for type checking.

    Args:
        cls (type): The service class.
        overridden (str): The method a subclass may have redefined.
        reference (str): The method that must be redefined with it.

    Returns:
        bool: ``True`` when the class that defines ``overridden`` comes
        earlier in the MRO than the one that defines ``reference`` — an
        override of the first that left the second alone.
    """
    mro = cls.__mro__
    owner = next((c for c in mro if overridden in c.__dict__), None)
    anchor = next((c for c in mro if reference in c.__dict__), None)
    if owner is None or anchor is None:
        return False
    return mro.index(owner) < mro.index(anchor)


async def _reload_if_expired(session: AsyncSession, user: BaseUserModel) -> None:
    """Undo a commit's expiry before the page reads the row.

    ``async_sessionmaker`` defaults to ``expire_on_commit=True``, and a
    commit under it expires the whole identity map. The success pages
    render **after** the commit that consumed the token, so the first
    ``user.<column>`` they touch triggers a lazy refresh — I/O outside the
    greenlet, which in async is
    ``MissingGreenlet: greenlet_spawn has not been called``, and a 500 on a
    page that had already done its work.

    ``inspect(user).expired`` answers without touching the database, so a
    consumer whose factory sets ``expire_on_commit=False`` — which is what
    :class:`~tempest_fastapi_sdk.AsyncDatabaseManager` builds — pays
    nothing. Only the default-configured session buys the extra ``SELECT``.

    Args:
        session (AsyncSession): The session the page will read through.
        user (BaseUserModel): The row the template and the locale
            resolution are about.
    """
    if sa_inspect(user).expired:
        await session.refresh(user)


async def _read_form_fields(request: Request) -> dict[str, str]:
    """Read the fields of a submitted HTML form.

    The bundled reset form is a plain ``<form method="post">``, which a
    browser submits as ``application/x-www-form-urlencoded``. That encoding
    is a query string in the body, so :func:`urllib.parse.parse_qs` reads it
    and the page needs no ``python-multipart``: declaring the fields with
    FastAPI's ``Form(...)`` made ``make_auth_router`` raise ``RuntimeError``
    at construction whenever ``AUTH_BACKEND_LINKS=True`` and that package
    was absent, which is the case for ``[auth,email]``. A
    ``multipart/form-data`` body (a project template that sets ``enctype``)
    still goes through Starlette's parser, which does need the package.

    A repeated field keeps its last value, as Starlette's form parser does.

    Args:
        request (Request): The incoming form submission.

    Returns:
        dict[str, str]: Field name to submitted value. A field the body
        does not carry is absent from the mapping.
    """
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        return {key: value for key, value in form.items() if isinstance(value, str)}
    body = (await request.body()).decode("utf-8", errors="replace")
    parsed = parse_qs(body, keep_blank_values=True)
    return {key: values[-1] for key, values in parsed.items()}


def _require_jinja2() -> None:
    """Refuse to build the backend pages when Jinja2 is not installed.

    The pages render **after** the work they report: ``GET
    /auth/activate/{token}`` consumes the token and commits, then renders.
    Without Jinja2 the render raised ``ImportError`` on the first click, so
    the account was activated, the link was spent, and the user saw a 500.
    Checking at construction turns that into a boot failure that names the
    extra to install.

    Raises:
        RuntimeError: When ``AUTH_BACKEND_LINKS=True`` and ``jinja2`` cannot
            be imported.
    """
    try:
        importlib.import_module("jinja2")
    except ImportError as exc:
        raise RuntimeError(
            "AUTH_BACKEND_LINKS=True renders HTML pages with Jinja2, which is "
            "not installed. Install it with "
            "`pip install tempest-fastapi-sdk[auth,email]`."
        ) from exc


logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.auth.router")


def _decode_credential_id(value: str) -> bytes:
    """Decode a base64url credential ID coming from a client.

    Args:
        value (str): Base64url text, with or without padding.

    Returns:
        bytes: The raw credential ID.

    Raises:
        ValidationException: When the text is not valid base64url. The
            alternative — treating it as an unknown credential — would
            answer 404 for a malformed request.
    """
    from base64 import urlsafe_b64decode
    from binascii import Error as BinasciiError

    padded = value + "=" * (-len(value) % 4)
    try:
        return urlsafe_b64decode(padded)
    except (BinasciiError, ValueError) as exc:
        raise ValidationException(
            message="credential_id is not valid base64url",
        ) from exc


def _credential_schema(
    record: BaseWebAuthnCredentialModel,
) -> WebAuthnCredentialSchema:
    """Render a stored credential for the API.

    The raw credential ID is bytes; the API speaks base64url without
    padding, matching what the browser's WebAuthn JSON serialization
    produces, so a client can compare the two directly.

    Args:
        record (BaseWebAuthnCredentialModel): The stored credential.

    Returns:
        WebAuthnCredentialSchema: The response model.
    """
    from base64 import urlsafe_b64encode

    return WebAuthnCredentialSchema(
        credential_id=urlsafe_b64encode(record.credential_id).decode().rstrip("="),
        name=record.name,
        transports=record.transports,
        aaguid=record.aaguid,
        backed_up=record.backed_up,
        created_at=record.created_at,
        last_used_at=record.last_used_at,
    )


def _make_user_loader(
    service: UserAuthService,
) -> Callable[[str, AsyncSession], Coroutine[Any, Any, BaseUserModel | None]]:
    """Build the awaitable ``(user_id, session) -> BaseUserModel`` JWT user loader.

    Loads the user on the **request-scoped** session handed in by
    :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency`, so the instance stays
    attached to the same session the route body writes through. The earlier
    version opened a private session per call and returned the user after that
    session closed, which left every authenticated route of this router holding a
    **detached** instance: a mutation in the route body was flushed against a
    session that did not contain it (a silent no-op) and the following
    ``session.refresh(user)`` raised ``InvalidRequestError: Instance is not
    persistent within this Session``. ``POST /auth/password-change`` failed that
    way — answering 500 *and* leaving the old password in place.

    An inactive account is refused with ``403``: ``login`` already refuses
    it, but a token issued before the deactivation stays valid until it
    expires, and every route here (``/me``, password and email change, MFA,
    passkeys) acts on the account. No route of this router serves an
    inactive account — the activation and re-send flows take no bearer
    token.

    A subject that is not a UUID is declined (``None``), which the
    dependency answers with ``401``: a well-signed token from another
    service sharing the secret, or with an arbitrary ``sub``, is an invalid
    credential. Parsing it unguarded raised ``ValueError`` and answered
    ``500`` (#1004).

    Args:
        service (UserAuthService): The service owning the user model to load.

    Returns:
        Callable: The two-argument loader the shared-session dependency calls.
    """
    from uuid import UUID

    async def _load(user_id: str, session: AsyncSession) -> BaseUserModel | None:
        try:
            primary_key = UUID(str(user_id))
        except ValueError:
            return None
        obj: BaseUserModel | None = await session.get(service.user_model, primary_key)
        if obj is not None:
            require_active(obj, exception=service.inactive_account_error)
        return obj

    return _load
