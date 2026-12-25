"""503s raised when an integration is switched off or cannot be reached."""

import logging
from typing import Any, ClassVar, overload

from tempest_common.email.errors import EmailDeliveryError
from tempest_common.storage.errors import IntegrationDisabledError
from tempest_integrations.errors import (
    ApifyRequestError,
    GoogleDriveAuthRevokedError,
    GoogleDriveError,
    GooglePlacesError,
    LinkedInApiError,
    LinkedInForbiddenError,
    LinkedInRateLimitError,
    LinkedInUnauthorizedError,
)
from tempest_integrations.errors import (
    GmapsScraperJobError as _GmapsScraperJobError,
)

from tempest_fastapi_sdk.exceptions.base import AppException


class IntegrationDisabledException(AppException, IntegrationDisabledError):  # noqa: N818
    """Raised when code uses an integration its ``<NAME>_ENABLED`` turned off.

    A deployment that ships in phases boots with some third-party
    integrations not configured yet (``STORAGE_ENABLED=false``,
    ``EMAIL_ENABLED=false``, ``FIREBASE_ENABLED=false``). The production
    guard skips them, and every SDK client built from those settings
    answers each operation with this exception instead of talking to a
    server that was never set up — so the failure is the same ``503`` with
    the same ``code`` everywhere, never a silent no-op and never a
    connection error against a development default.

    The integration name in ``details["integration"]`` is the same string
    :meth:`~tempest_fastapi_sdk.settings.BaseAppSettings.disabled_integrations`
    lists (``"storage"``, ``"email"``, ``"firebase"``, ``"revenuecat"``).

    Logged at ``WARNING``, without a traceback and outside ``500.log``
    (``log_level``): the ``503`` is the configured answer, not a failure.
    Logged as a 5xx error, eight of eleven records in one service's "500"
    source were this exception, with storage and AI switched off, and the
    one real bug was buried among them.

    Attributes:
        integration (str): The integration that refused the call.
    """

    status_code: int = 503
    message: str = "This integration is disabled in this environment"
    code: str = "INTEGRATION_DISABLED"
    details_example: ClassVar[dict[str, Any]] = {"integration": "email"}
    log_level: ClassVar[int | None] = logging.WARNING

    @overload
    def __init__(self, integration: str, *, message: str | None = None) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        integration: str | None = None,
        *,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception, in the SDK's form or in ``make_error``'s.

        The SDK's form is ``(integration, *, message)``. The form
        ``(message, /, *, code, details)`` is the one
        :func:`tempest_common.errors.make_error` calls, and is chosen
        whenever ``code`` or ``details`` is passed, or when no positional
        argument is given; ``integration`` is then read from
        ``details["integration"]``.

        Args:
            integration (str | None): Name of the disabled integration, as
                listed by ``disabled_integrations()`` — or, in ``make_error``'s
                form, the message override.
            message (str | None): The SDK's form only: override the message.
                ``None`` names the integration: ``"The email integration is
                disabled in this environment"``.
            code (str | None): ``make_error``'s form only: override the
                class-level ``code`` on this instance.
            details (dict[str, Any] | None): ``make_error``'s form only:
                context dict carrying ``"integration"``.
        """
        if code is None and details is None and integration is not None:
            self.integration: str = integration
            super().__init__(
                message=message
                or f"The {integration} integration is disabled in this environment",
                details={"integration": integration},
                message_params={"integration": integration},
            )
            return
        context: dict[str, Any] = dict(details or {})
        name: str = str(context.get("integration", ""))
        self.integration = name
        resolved_message: str | None = integration
        if (
            resolved_message is None
            or resolved_message == IntegrationDisabledError.message
        ) and name:
            resolved_message = f"The {name} integration is disabled in this environment"
        super().__init__(
            message=resolved_message,
            code=code,
            details=context,
            message_params={"integration": name} if name else None,
        )


class EmailDeliveryException(AppException, EmailDeliveryError):  # noqa: N818
    """Raised when the SMTP server could not take a message.

    :meth:`~tempest_fastapi_sdk.utils.EmailUtils.send` raises it for every
    transport failure: the host does not resolve, the connection is
    refused or times out, the TLS handshake fails (``SMTP_USE_SSL=true``
    against the STARTTLS port ``587`` answers ``[SSL:
    WRONG_VERSION_NUMBER]``), the server rejects the login, or it refuses
    the message. The original error is chained as ``__cause__``, so code
    that needs the SMTP reply code still reaches it.

    The response carries no ``details``: the host, the port and the
    recipient are server-side facts, and the client can only retry later.
    They are logged once, at ``ERROR``, by the mailer that raised — which
    is why the exception handler logs it at ``WARNING`` without a traceback
    (``log_level``): a second ``ERROR`` record with a traceback reported
    the same outage twice.

    It is not :class:`IntegrationDisabledException`: that one means the
    deployment chose to run without e-mail, this one means e-mail is
    configured and failed.
    """

    status_code: int = 503
    message: str = "The e-mail server could not be reached; try again later"
    code: str = "EMAIL_UNAVAILABLE"
    log_level: ClassVar[int | None] = logging.WARNING


class ZapSendFailedException(AppException):
    """Raised when the zap-api ``202`` answers a key whose send already failed.

    :meth:`~tempest_fastapi_sdk.integrations.messaging.zap.ZapInbox.send_text`
    raises it when the ``202`` carries ``status="failed"``. A fresh send never
    answers that: the gateway enqueues every new row as ``queued``. It only
    comes back as the ``deduped=True`` answer to a key whose outbox row the
    gateway's worker already marked ``failed`` — read in the gateway's
    ``outbound-submit.ts`` and outbox repository, not measured against a
    running gateway. It is a ``502`` because the failure is the downstream
    gateway's, not the caller's request.

    ``details["idempotency_key"]`` names that send. Reusing the key returns
    the same failed row again, so a real retry needs a fresh key.

    Attributes:
        idempotency_key (str): The key the refused send went out with.
    """

    status_code: int = 502
    message: str = "The WhatsApp gateway refused the message"
    code: str = "ZAP_SEND_FAILED"
    details_example: ClassVar[dict[str, Any]] = {"idempotency_key": "reply-ABCD1234"}

    def __init__(self, idempotency_key: str) -> None:
        """Initialize the exception.

        Args:
            idempotency_key (str): The key the refused send went out with.
        """
        self.idempotency_key: str = idempotency_key
        super().__init__(details={"idempotency_key": idempotency_key})


class GoogleDriveException(AppException, GoogleDriveError):  # noqa: N818
    """Raised when Google Drive, or Google's token endpoint, refuses a call.

    The Google Drive upload backend
    (:mod:`tempest_fastapi_sdk.integrations.storage.google_drive`) raises
    it for every non-success answer it does not retry, and once its retries
    for ``429``/``5xx`` are spent. ``details`` carries what the upstream
    said: the HTTP status in ``details["status"]`` (``None`` when the server
    was never reached) and the first ``error.errors[].reason`` of a Drive
    error body — or the OAuth ``error`` of the token endpoint, such as
    ``invalid_grant`` — in ``details["reason"]``.

    It is a ``502``: the request reached the service fine, the storage
    behind it did not take it. Neither the access token, the signed
    assertion nor the private key ever appears in the message.

    Attributes:
        upstream_status (int | None): Google's HTTP status, or ``None``.
        reason (str | None): Google's machine-readable reason.
    """

    status_code: int = 502
    message: str = "Google Drive refused the request"
    code: str = "GOOGLE_DRIVE_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 403,
        "reason": "insufficientFilePermissions",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None,
        reason: str | None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): Google's HTTP status, or ``None``
                when the request never got an answer.
            reason (str | None): Google's reason string, when the body had
                one.
            message (str | None): Override the message. Already redacted
                by the caller when it quotes an upstream body.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status`` and ``reason``.
        """
        context: dict[str, Any] = (
            {"status": upstream_status, "reason": reason}
            if details is None
            else dict(details)
        )
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


class GoogleDriveFolderNotFoundException(GoogleDriveException):
    """Raised when the configured Drive folder answers ``404``.

    Drive answers ``404 notFound`` both for a folder id that does not
    exist and for one the service account cannot see, so the message says
    what to do about the second, more common case: share the folder (or
    add the account as a member of the Shared Drive) with the service
    account's ``client_email``.

    Attributes:
        folder_id (str): The folder the backend writes into.
        principal_email (str | None): The account the folder must be
            shared with, when known.
    """

    message: str = "The configured Google Drive folder was not found"
    code: str = "GOOGLE_DRIVE_FOLDER_NOT_FOUND"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 404,
        "reason": "notFound",
        "folder_id": "1AbC...",
    }

    def __init__(self, folder_id: str, *, principal_email: str | None) -> None:
        """Initialize the exception.

        Args:
            folder_id (str): The configured folder id.
            principal_email (str | None): The service account's
                ``client_email``, named in the message when given.
        """
        self.folder_id: str = folder_id
        self.principal_email: str | None = principal_email
        who = principal_email or "the service account"
        super().__init__(
            upstream_status=404,
            reason="notFound",
            message=(
                f"Google Drive folder {folder_id!r} was not found or is not "
                f"shared with {who}. Share the folder (or add the account as a "
                f"member of the Shared Drive) with {who}, and check "
                "GOOGLE_DRIVE_FOLDER_ID."
            ),
        )
        self.details["folder_id"] = folder_id


class GoogleDriveAuthRevokedException(  # noqa: N818
    GoogleDriveException, GoogleDriveAuthRevokedError
):
    """Raised when Google's token endpoint rejects a refresh token (``invalid_grant``).

    A user OAuth refresh token stops working when the user revokes access,
    changes their password under certain conditions, leaves the token unused,
    or — for an OAuth consent screen still in *Testing* mode — seven days
    after issuance. Retrying the same refresh token can never succeed, so
    the caller must ask the account owner to reconnect Google Drive.

    Subclasses :class:`GoogleDriveException` with ``status_code = 502`` so
    ``except GoogleDriveException`` keeps catching it and a downstream Drive
    token revocation is not mistaken for the end user's own session expiring.
    """

    status_code: int = 502
    message: str = (
        "Google Drive authorization was revoked or expired; reconnect Google Drive"
    )
    code: str = "GOOGLE_DRIVE_AUTH_REVOKED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 400,
        "reason": "invalid_grant",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None = 400,
        reason: str | None = "invalid_grant",
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = 400,
        reason: str | None = "invalid_grant",
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): Google's HTTP status, normally
                ``400``.
            reason (str | None): Google's OAuth error string, normally
                ``"invalid_grant"``.
            message (str | None): Override the message. Already redacted
                by the caller when it quotes an upstream body.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status`` and ``reason``.
        """
        if details is None:
            details = {"status": upstream_status, "reason": reason}
            message = (
                message
                or text
                or (
                    "Google Drive authorization was revoked or expired "
                    f"({reason or 'invalid_grant'}). Reconnect Google Drive "
                    "to grant a new refresh token."
                )
            )
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class ApifyRequestException(AppException, ApifyRequestError):  # noqa: N818
    """Raised when an Apify actor request fails over HTTP or returns invalid data.

    :class:`~tempest_fastapi_sdk.integrations.scraping.apify.ApifyClient`
    raises this for every non-2xx answer, network or timeout failure, circuit
    breaker rejection, and malformed JSON payload instead of swallowing the
    failure into an empty list. Callers can then decide whether to retry,
    record a per-item error, or abort a batch.

    It maps to HTTP ``502`` because the downstream Apify API refused or could
    not complete the request. The API token is never placed in URLs or error
    messages.

    Attributes:
        upstream_status (int | None): Apify's HTTP status code, or ``None``
            when the request failed before an HTTP response arrived.
        actor_id (str | None): The normalized actor identifier that was called.
        upstream_detail (str | None): Short machine- or human-readable detail
            extracted from the upstream response or transport error. Also
            stored in ``details["detail"]`` so ``HTTPException.detail`` stays
            the response message.
    """

    status_code: int = 502
    message: str = "Apify refused the request"
    code: str = "APIFY_REQUEST_FAILED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 401,
        "actor_id": "apify~instagram-scraper",
        "detail": "user-or-token-not-found",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None = None,
        actor_id: str | None = None,
        detail: str | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = None,
        actor_id: str | None = None,
        detail: str | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): Apify's HTTP status code, or ``None``
                when no response was received.
            actor_id (str | None): Normalized actor identifier invoked.
            detail (str | None): Short error detail from the response or
                transport failure. Stored in ``upstream_detail`` and
                ``details["detail"]``.
            message (str | None): Optional message override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``actor_id`` and ``detail``.
        """
        context: dict[str, Any] = dict(details or {})
        if details is None:
            context["status"] = upstream_status
            if actor_id is not None:
                context["actor_id"] = actor_id
            if detail is not None:
                context["detail"] = detail
        self.upstream_status: int | None = context.get("status")
        self.actor_id: str | None = context.get("actor_id")
        self.upstream_detail: str | None = context.get("detail")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


class LinkedInApiException(AppException, LinkedInApiError):  # noqa: N818
    """Raised when LinkedIn's API or OAuth endpoint refuses a call.

    :mod:`tempest_fastapi_sdk.integrations.social.linkedin` raises this
    hierarchy for every non-2xx or transport failure. ``details`` carries
    the upstream HTTP status in ``details["status"]`` (``None`` when the
    request never reached LinkedIn) and a machine-readable classification
    or upstream error code in ``details["reason"]``. When LinkedIn returns
    a numeric ``serviceErrorCode`` or a ``Retry-After`` header, they are
    attached as ``details["service_error_code"]`` and
    ``details["retry_after"]`` respectively.

    It answers ``502`` because the caller's request reached this service
    fine and the downstream social API failed. Access tokens and client
    secrets never appear in the message or ``details``.

    Attributes:
        upstream_status (int | None): LinkedIn's HTTP status, or ``None``.
        reason (str | None): Classification or upstream error code.
        service_error_code (int | None): LinkedIn's ``serviceErrorCode``,
            when present in the JSON error payload.
        retry_after (float | None): Seconds from the ``Retry-After``
            header when numeric, or ``None``.
    """

    status_code: int = 502
    message: str = "LinkedIn refused the request"
    code: str = "LINKEDIN_API_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 500,
        "reason": "upstream_error",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None,
        reason: str | None = None,
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): LinkedIn's HTTP status, or
                ``None`` for a transport failure.
            reason (str | None): Machine-readable classification or
                upstream error code.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            retry_after (float | None): Numeric ``Retry-After`` value in
                seconds, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        context: dict[str, Any] = dict(details or {})
        if details is None:
            context = {"status": upstream_status, "reason": reason}
            if service_error_code is not None:
                context["service_error_code"] = service_error_code
            if retry_after is not None:
                context["retry_after"] = retry_after
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        self.service_error_code: int | None = context.get("service_error_code")
        self.retry_after: float | None = context.get("retry_after")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


class LinkedInUnauthorizedException(LinkedInApiException, LinkedInUnauthorizedError):  # noqa: N818
    """Raised when LinkedIn answers ``401`` (invalid or expired token).

    Subclasses :class:`LinkedInApiException`, so ``except
    LinkedInApiException`` still catches it. Keeps ``status_code = 502``
    rather than ``401`` so a downstream LinkedIn token expiration is not
    mistaken by the end user's client for their own session expiring.
    """

    status_code: int = 502
    message: str = "LinkedIn rejected or expired the access token"
    code: str = "LINKEDIN_UNAUTHORIZED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 401,
        "reason": "unauthorized",
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "unauthorized",
        service_error_code: int | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "unauthorized",
        service_error_code: int | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"unauthorized"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 401, "reason": reason or "unauthorized"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class LinkedInForbiddenException(LinkedInApiException, LinkedInForbiddenError):  # noqa: N818
    """Raised when LinkedIn answers ``403`` (missing scope or permission).

    Typical causes are publishing on behalf of an organization without
    ``w_organization_social`` approved, or posting to an author URN the
    token owner cannot administer.
    """

    status_code: int = 502
    message: str = "LinkedIn denied the request due to missing permissions or scopes"
    code: str = "LINKEDIN_FORBIDDEN"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 403,
        "reason": "forbidden",
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "forbidden",
        service_error_code: int | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "forbidden",
        service_error_code: int | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"forbidden"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 403, "reason": reason or "forbidden"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class LinkedInRateLimitException(LinkedInApiException, LinkedInRateLimitError):  # noqa: N818
    """Raised when LinkedIn answers ``429`` (rate limit exceeded).

    Answers ``503`` to signal a transient upstream throttle; when LinkedIn
    supplies a numeric ``Retry-After`` header, it is preserved in
    :attr:`retry_after` and ``details["retry_after"]``.
    """

    status_code: int = 503
    message: str = "LinkedIn rate limit reached; try again later"
    code: str = "LINKEDIN_RATE_LIMITED"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 429,
        "reason": "rate_limited",
        "retry_after": 60.0,
    }

    @overload
    def __init__(
        self,
        *,
        reason: str | None = "rate_limited",
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        reason: str | None = "rate_limited",
        service_error_code: int | None = None,
        retry_after: float | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            reason (str | None): Upstream error code or ``"rate_limited"``.
            service_error_code (int | None): LinkedIn's numeric
                ``serviceErrorCode``, when present.
            retry_after (float | None): Numeric ``Retry-After`` seconds,
                when supplied by LinkedIn.
            message (str | None): Optional human-readable override.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status``, ``reason``, ``service_error_code``
                and ``retry_after``.
        """
        if details is None:
            details = {"status": 429, "reason": reason or "rate_limited"}
            if service_error_code is not None:
                details["service_error_code"] = service_error_code
            if retry_after is not None:
                details["retry_after"] = retry_after
        super().__init__(
            message if message is not None else text, code=code, details=details
        )


class GooglePlacesException(AppException, GooglePlacesError):  # noqa: N818
    """Raised when the Google Places API (New) v1 refuses a request or fails.

    :class:`~tempest_fastapi_sdk.integrations.places.google_places.GooglePlacesClient`
    raises this for non-2xx responses (except ``404`` on detail/website lookups,
    which returns ``None``), transport or timeout failures, circuit breaker
    rejections, and malformed JSON payloads.

    It maps to HTTP ``502`` because the downstream Google Places API refused
    or could not fulfill the request. API keys are never included in messages
    or details, and upstream error text is redacted before being surfaced.

    Attributes:
        upstream_status (int | None): Google's HTTP status code, or ``None``
            when no HTTP response was received.
        reason (str | None): Machine-readable error status or reason extracted
            from the upstream Google error envelope or transport failure.
    """

    status_code: int = 502
    message: str = "Google Places refused the request"
    code: str = "GOOGLE_PLACES_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "status": 403,
        "reason": "PERMISSION_DENIED",
    }

    @overload
    def __init__(
        self,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        upstream_status: int | None = None,
        reason: str | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            upstream_status (int | None): Google Places HTTP status code, or
                ``None`` when no response arrived.
            reason (str | None): Machine-readable error status or reason, when
                available.
            message (str | None): Optional message override, already redacted
                when quoting upstream text.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``status`` and ``reason``.
        """
        context: dict[str, Any] = (
            {"status": upstream_status, "reason": reason}
            if details is None
            else dict(details)
        )
        self.upstream_status: int | None = context.get("status")
        self.reason: str | None = context.get("reason")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


class GmapsScraperJobError(AppException, _GmapsScraperJobError):
    """Raised when a ``gosom/google-maps-scraper`` job fails or times out.

    :meth:`~tempest_fastapi_sdk.integrations.places.gmaps_scraper.GmapsScraperClient.scrape`
    raises this error when the sidecar reports ``status="failed"``, returns an
    incomplete job response, or does not finish within ``wait_seconds``. It is
    a ``502`` because the failure belongs to the downstream scraper sidecar,
    not to the caller's request.

    Attributes:
        job_id (str | None): Sidecar job identifier, when known.
        status (str | None): Last job status observed (for example
            ``"failed"`` or ``"pending"`` on timeout).
        reason (str | None): Short machine- or operator-readable failure
            detail from the sidecar, or ``"timeout"`` when polling exceeded
            the deadline.
    """

    status_code: int = 502
    message: str = "The Google Maps scraper job failed"
    code: str = "GMAPS_SCRAPER_JOB_ERROR"
    details_example: ClassVar[dict[str, Any]] = {
        "job_id": "550e8400-e29b-41d4-a716-446655440000",
        "status": "failed",
        "reason": "timeout",
    }

    @overload
    def __init__(
        self,
        *,
        job_id: str | None = None,
        status: str | None = None,
        reason: str | None = None,
        message: str | None = None,
    ) -> None: ...

    @overload
    def __init__(
        self,
        message: str | None = None,
        /,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...

    def __init__(
        self,
        text: str | None = None,
        *,
        job_id: str | None = None,
        status: str | None = None,
        reason: str | None = None,
        message: str | None = None,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the exception.

        Accepts the SDK's form and ``make_error``'s
        ``(message, /, *, code, details)``, chosen when ``details`` is passed:
        the attributes are then read from it.

        Args:
            text (str | None): The message, passed positionally.
            job_id (str | None): Sidecar job identifier, when known.
            status (str | None): Last status reported by the sidecar.
            reason (str | None): Failure reason or ``"timeout"``.
            message (str | None): Override the default human-readable message.
            code (str | None): Override the class-level ``code``.
            details (dict[str, Any] | None): ``make_error``'s form only:
                ``job_id``, ``status`` and ``reason``.
        """
        context: dict[str, Any] = dict(details or {})
        if details is None:
            context = {"job_id": job_id, "status": status}
            if reason is not None:
                context["reason"] = reason
        self.job_id: str | None = context.get("job_id")
        self.status: str | None = context.get("status")
        self.reason: str | None = context.get("reason")
        super().__init__(
            message=message if message is not None else text,
            code=code,
            details=context,
        )


__all__: list[str] = [
    "ApifyRequestException",
    "EmailDeliveryException",
    "GmapsScraperJobError",
    "GoogleDriveAuthRevokedException",
    "GoogleDriveException",
    "GoogleDriveFolderNotFoundException",
    "GooglePlacesException",
    "IntegrationDisabledException",
    "LinkedInApiException",
    "LinkedInForbiddenException",
    "LinkedInRateLimitException",
    "LinkedInUnauthorizedException",
    "ZapSendFailedException",
]
