"""E-mail, upload and token settings mixins."""

from __future__ import annotations

from pydantic import Field, SecretStr

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    EmailKwargs,
    UploadKwargs,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    _DEV_SMTP_HOSTS,
    _DEV_SMTP_PORT,
    _IMPLICIT_TLS_SMTP_PORT,
    _LOOPBACK_SMTP_HOSTS,
    _STARTTLS_SMTP_PORT,
    is_reserved_domain,
)


class EmailSettings(BaseAppSettings):
    """SMTP / transactional email configuration.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.utils.EmailUtils` so a service can wire it up
    with ``EmailUtils(**settings.email_kwargs())``.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SMTP_HOST (str): Hostname of the SMTP server. Default: ``"localhost"``.
        SMTP_PORT (int): TCP port for the SMTP connection. Default: ``587``.
        SMTP_USERNAME (str | None): Auth username; ``None`` disables SMTP
            auth. Default: ``None``.
        SMTP_PASSWORD (SecretStr | None): Auth password, paired with the
            username. ``email_kwargs()`` hands the plain text to ``EmailUtils``.
            Default: ``None``.
        SMTP_FROM_ADDR (str): Default ``From`` address when the caller omits
            one. Default: ``"noreply@example.com"``.
        SMTP_USE_TLS (bool): Negotiate STARTTLS after connect (port 587).
            Default: ``True``.
        SMTP_USE_SSL (bool): Wrap the connection in TLS from the start
            (SMTPS, port 465). Default: ``False``.
        SMTP_TIMEOUT_SECONDS (float): Network timeout for SMTP operations.
            Default: ``30.0``.
        EMAIL_REQUIRE_TLS (bool): Refuse to send when the server does not
            advertise STARTTLS, instead of going on in clear text. Maps to
            ``EmailUtils(require_tls=...)``. Default: ``False``, so a
            development catcher without TLS keeps working.
        EMAIL_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production checks below, lists
            ``"email"`` in :meth:`disabled_integrations` and makes
            :meth:`email_kwargs` build an :class:`EmailUtils` whose every
            send raises ``IntegrationDisabledException`` (``503``).
            Default: ``True``.

    In ``ENV=production`` (see :class:`EnvironmentSettings`), with
    ``EMAIL_ENABLED`` on, three values are refused because they can only
    be a development setup:

    * ``SMTP_HOST`` whose first DNS label is ``mailpit`` or ``mailhog``;
    * ``SMTP_PORT=1025`` together with a loopback ``SMTP_HOST``
      (``localhost``, ``127.0.0.1``, ``::1``) — the port Mailpit and
      MailHog publish;
    * ``SMTP_HOST`` still at its declared default (``localhost``) with no
      ``SMTP_USERNAME`` — an unauthenticated default is the development
      catcher, not a configured relay. A local relay keeps booting by
      setting ``SMTP_USERNAME`` or addressing it as ``127.0.0.1``;
    * ``SMTP_FROM_ADDR`` that is empty, has no ``@``, or whose domain is
      reserved and can never send real mail: ``example.com``,
      ``example.net``, ``example.org`` or ``localhost`` (and any
      subdomain of them), or anything under ``.example``, ``.invalid``,
      ``.localhost`` or ``.test``. The declared default
      (``noreply@example.com``) is refused by itself as well;
    * a TLS mode that contradicts itself or the port: ``SMTP_USE_SSL``
      and ``SMTP_USE_TLS`` both on; ``SMTP_USE_SSL=true`` on ``587``
      (implicit TLS against the STARTTLS port — the handshake fails with
      ``[SSL: WRONG_VERSION_NUMBER]`` on every send); ``SMTP_USE_TLS=true``
      on ``465`` (STARTTLS against a port that expects TLS from the first
      byte). Other ports are not judged: a custom relay picks its own;
    * a session that may go in clear text: neither ``SMTP_USE_SSL`` nor
      ``EMAIL_REQUIRE_TLS`` on, with a ``SMTP_HOST`` that is not loopback.
      Opportunistic STARTTLS lets anyone on the path strip the keyword from
      the ``EHLO`` reply and read the ``AUTH`` and the message.

    Gmail (``smtp.gmail.com:587``, ``SMTP_USE_TLS`` plus
    ``EMAIL_REQUIRE_TLS``, an app password in
    ``SMTP_USERNAME``/``SMTP_PASSWORD``, a real ``SMTP_FROM_ADDR``)
    produces no violation.
    """

    EMAIL_ENABLED: bool = Field(
        default=True,
        title="Email integration enabled",
        description=(
            "Kill-switch for outgoing e-mail. ``false`` skips the "
            "production checks of the SMTP fields and makes every send "
            "answer ``503 INTEGRATION_DISABLED`` — for a deployment that "
            "ships before SMTP is configured."
        ),
        examples=[True, False],
    )
    SMTP_HOST: str = Field(
        default="localhost",
        title="SMTP server host",
        description="Hostname of the SMTP server.",
        examples=["localhost", "smtp.gmail.com", "email-smtp.us-east-1.amazonaws.com"],
    )
    SMTP_PORT: int = Field(
        default=587,
        ge=1,
        le=65535,
        title="SMTP TCP port",
        description=(
            "TCP port for the SMTP connection. ``587`` for STARTTLS, "
            "``465`` for SMTPS, ``25`` for plain SMTP."
        ),
        examples=[25, 465, 587, 1025],
    )
    SMTP_USERNAME: str | None = Field(
        default=None,
        title="SMTP auth username",
        description=(
            "Authentication username. ``None`` disables SMTP auth (dev "
            "MailHog / local relay)."
        ),
        examples=[None, "apikey", "noreply@example.com"],
    )
    SMTP_PASSWORD: SecretStr | None = Field(
        default=None,
        title="SMTP auth password",
        description="Authentication password. Pair with ``SMTP_USERNAME``.",
        examples=[None, "smtp-app-password"],
    )
    SMTP_FROM_ADDR: str = Field(
        default="noreply@example.com",
        title="Default From address",
        description=(
            "Default ``From`` address used when the caller doesn't pass "
            "one to :meth:`EmailUtils.send`."
        ),
        examples=["noreply@example.com", "alerts@example.com"],
    )
    SMTP_USE_TLS: bool = Field(
        default=True,
        title="Use STARTTLS",
        description=(
            "Whether STARTTLS should be negotiated after connect. Pair "
            "with port ``587``."
        ),
        examples=[True, False],
    )
    SMTP_USE_SSL: bool = Field(
        default=False,
        title="Use SMTPS (SSL from start)",
        description=(
            "Whether the connection should be wrapped in TLS from the "
            "start (SMTPS). Pair with port ``465``."
        ),
        examples=[False, True],
    )
    SMTP_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        gt=0.0,
        title="SMTP timeout (seconds)",
        description="Network timeout for SMTP operations.",
        examples=[5.0, 30.0, 60.0],
    )
    EMAIL_REQUIRE_TLS: bool = Field(
        default=False,
        title="Require TLS",
        description=(
            "Refuse to send when the server does not advertise STARTTLS, "
            "instead of falling back to clear text. Required in production "
            "unless ``SMTP_USE_SSL`` is on or ``SMTP_HOST`` is loopback."
        ),
        examples=[False, True],
    )

    def email_kwargs(self) -> EmailKwargs:
        """Map these settings onto :class:`EmailUtils` constructor kwargs.

        The setting names follow SMTP conventions while
        :class:`tempest_fastapi_sdk.utils.EmailUtils` uses transport-oriented
        names, so this method bridges the two:

        * ``SMTP_USE_TLS`` (STARTTLS after connect, port 587) maps to
          ``use_starttls``.
        * ``SMTP_USE_SSL`` (implicit TLS from connect, port 465) maps to
          ``use_tls``.
        * ``EMAIL_REQUIRE_TLS`` maps to ``require_tls``.

        With ``EMAIL_ENABLED`` off the dictionary also carries
        ``enabled=False``, so the same construction line builds a mailer
        that refuses every send with ``IntegrationDisabledException``
        instead of connecting to the development default. The key is
        absent while the integration is on, so the dictionary of a
        deployment that never touches the flag is unchanged.

        Returns:
            EmailKwargs: Keyword arguments ready to splat into
            ``EmailUtils(**settings.email_kwargs())``.

        Example:

            >>> from tempest_fastapi_sdk.utils import EmailUtils
            >>> mailer = EmailUtils(**settings.email_kwargs())
        """
        kwargs: EmailKwargs = {
            "host": self.SMTP_HOST,
            "port": self.SMTP_PORT,
            "from_addr": self.SMTP_FROM_ADDR,
            "username": self.SMTP_USERNAME,
            "password": (
                self.SMTP_PASSWORD.get_secret_value()
                if self.SMTP_PASSWORD is not None
                else None
            ),
            "use_tls": self.SMTP_USE_SSL,
            "use_starttls": self.SMTP_USE_TLS,
            "require_tls": self.EMAIL_REQUIRE_TLS,
            "timeout": self.SMTP_TIMEOUT_SECONDS,
        }
        if not self.EMAIL_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def production_violations(self) -> list[str]:
        """Refuse a dev catcher, a placeholder sender, or a weak or wrong TLS mode.

        Skipped entirely when ``EMAIL_ENABLED`` is off. The declared
        defaults compared against are read from
        ``EmailSettings.model_fields``, not copied literals. ``localhost``
        is refused only paired with port ``1025`` or as the untouched
        default without ``SMTP_USERNAME``, so an authenticated local relay
        (or one addressed as ``127.0.0.1``) keeps booting, and a loopback
        host is the one exemption from requiring TLS. The rule is listed in
        the class docstring.

        Returns:
            list[str]: The parent's entries plus one per offending field.
        """
        violations: list[str] = super().production_violations()
        if not self.EMAIL_ENABLED:
            return violations
        fields = EmailSettings.model_fields
        host: str = self.SMTP_HOST.strip().lower()
        if host.split(".", 1)[0] in _DEV_SMTP_HOSTS:
            violations.append("SMTP_HOST: a development mail catcher")
        elif host in _LOOPBACK_SMTP_HOSTS and self.SMTP_PORT == _DEV_SMTP_PORT:
            violations.append(
                "SMTP_PORT: loopback on 1025 is the Mailpit/MailHog development pair"
            )
        elif fields["SMTP_HOST"].default == self.SMTP_HOST and not self.SMTP_USERNAME:
            violations.append(
                "SMTP_HOST: still the declared default, with no SMTP_USERNAME"
            )
        sender: str = self.SMTP_FROM_ADDR.strip().lower()
        domain: str = sender.rpartition("@")[2] if "@" in sender else ""
        if (
            fields["SMTP_FROM_ADDR"].default == self.SMTP_FROM_ADDR
            or not domain
            or is_reserved_domain(domain)
        ):
            violations.append(
                "SMTP_FROM_ADDR: empty or a reserved placeholder domain that "
                "cannot send real mail"
            )
        violations.extend(self._tls_mode_violations())
        if not (
            self.SMTP_USE_SSL or self.EMAIL_REQUIRE_TLS or host in _LOOPBACK_SMTP_HOSTS
        ):
            violations.append(
                "EMAIL_REQUIRE_TLS: STARTTLS is opportunistic, so a man in the "
                "middle can strip it and read the AUTH in clear text; set "
                "EMAIL_REQUIRE_TLS=true (587) or SMTP_USE_SSL=true (465)"
            )
        return violations

    def _tls_mode_violations(self) -> list[str]:
        """Refuse a TLS mode that cannot work on the configured port.

        ``SMTP_USE_TLS`` is STARTTLS (``587``) and ``SMTP_USE_SSL`` is
        implicit TLS (``465``) — the names follow the SMTP settings
        convention, and the swap is easy to make. Each mismatch makes
        every send fail at connect time, which surfaces only on the first
        mail, so it is refused at boot. Only ``587`` and ``465`` are
        judged; any other port is a relay that documents its own mode.

        Returns:
            list[str]: At most one entry, naming the field to change and
            the value the port needs.
        """
        if self.SMTP_USE_SSL and self.SMTP_USE_TLS:
            return [
                "SMTP_USE_SSL: both SMTP_USE_SSL and SMTP_USE_TLS are true; "
                "turn one off — 587 needs SMTP_USE_TLS=true and "
                "SMTP_USE_SSL=false, 465 needs SMTP_USE_SSL=true and "
                "SMTP_USE_TLS=false"
            ]
        if self.SMTP_USE_SSL and self.SMTP_PORT == _STARTTLS_SMTP_PORT:
            return [
                "SMTP_USE_SSL: implicit TLS on 587, the STARTTLS port; 587 "
                "needs SMTP_USE_TLS=true and SMTP_USE_SSL=false (or move "
                "to SMTP_PORT=465)"
            ]
        if self.SMTP_USE_TLS and self.SMTP_PORT == _IMPLICIT_TLS_SMTP_PORT:
            return [
                "SMTP_USE_TLS: STARTTLS on 465, the implicit-TLS port; 465 "
                "needs SMTP_USE_SSL=true and SMTP_USE_TLS=false (or move "
                "to SMTP_PORT=587)"
            ]
        return []

    def disabled_integrations(self) -> list[str]:
        """Append ``"email"`` when ``EMAIL_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"email"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.EMAIL_ENABLED:
            disabled.append("email")
        return disabled


class UploadSettings(BaseAppSettings):
    """File upload constraints.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.utils.UploadUtils`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        UPLOAD_DIR (str): Root directory where uploaded files are persisted.
            Default: ``"./var/uploads"``.
        UPLOAD_MAX_SIZE_BYTES (int): Hard limit per file; ``0`` disables the
            check. Default: ``10485760``.
        UPLOAD_ALLOWED_EXTENSIONS (set[str]): Allowed lowercase extensions;
            empty means any. Default: ``set()``.
        UPLOAD_ALLOWED_MIMETYPES (set[str]): Allowed MIME types; empty means
            any. Default: ``set()``.
    """

    UPLOAD_DIR: str = Field(
        default="./var/uploads",
        title="Upload root directory",
        description=(
            "Root directory where uploaded files are persisted (relative "
            "paths resolve from the process CWD)."
        ),
        examples=["./var/uploads", "/data/uploads"],
    )
    UPLOAD_MAX_SIZE_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=0,
        title="Max upload size (bytes)",
        description="Hard limit per file. ``0`` disables the check.",
        examples=[0, 5 * 1024 * 1024, 10 * 1024 * 1024, 50 * 1024 * 1024],
    )
    UPLOAD_ALLOWED_EXTENSIONS: set[str] = Field(
        default_factory=set,
        title="Allowed file extensions",
        description=(
            "Lowercase file extensions (without the leading dot) allowed "
            'by default. Empty set means "any extension".'
        ),
        examples=[set(), {"png", "jpg", "pdf"}],
    )
    UPLOAD_ALLOWED_MIMETYPES: set[str] = Field(
        default_factory=set,
        title="Allowed MIME types",
        description=('MIME types allowed by default. Empty set means "any mime type".'),
        examples=[set(), {"image/png", "image/jpeg", "application/pdf"}],
    )

    def upload_kwargs(self) -> UploadKwargs:
        """Map these settings onto :class:`UploadUtils` constructor kwargs.

        Uses ``UPLOAD_DIR`` as the local-disk ``source``; pass an
        ``AsyncMinIOClient`` to ``UploadUtils`` directly when storing in a
        bucket instead.

        Returns:
            UploadKwargs: Keyword arguments ready to splat into
            ``UploadUtils(**settings.upload_kwargs())``.
        """
        return {
            "source": self.UPLOAD_DIR,
            "max_size_bytes": self.UPLOAD_MAX_SIZE_BYTES,
            "allowed_extensions": self.UPLOAD_ALLOWED_EXTENSIONS,
            "allowed_mimetypes": self.UPLOAD_ALLOWED_MIMETYPES,
        }


class TokenSettings(BaseAppSettings):
    """Shared-secret ``X-Token`` configuration.

    Used by :func:`tempest_fastapi_sdk.api.make_token_dependency` for
    internal service-to-service authentication. Validation is performed
    with :func:`hmac.compare_digest`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        TOKEN_SECRET (SecretStr): Expected ``X-Token`` header value. Empty
            makes :func:`~tempest_fastapi_sdk.api.make_token_dependency` raise
            unless the caller passes ``allow_unauthenticated=True``.
            Default: ``""``.
    """

    TOKEN_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Shared X-Token secret",
        description=(
            "The expected ``X-Token`` header value. Empty is refused by "
            "make_token_dependency unless allow_unauthenticated=True "
            "(local runs only)."
        ),
        examples=["", "internal-svc-secret-please-rotate"],
    )

    def production_violations(self) -> list[str]:
        """Refuse an empty shared secret in production.

        An empty ``TOKEN_SECRET`` passed with
        ``allow_unauthenticated=True`` turns
        :func:`~tempest_fastapi_sdk.api.make_token_dependency` into a gate
        that lets every request through; production refuses that pair.

        Returns:
            list[str]: The parent's entries plus one when
            ``TOKEN_SECRET`` is empty.
        """
        violations: list[str] = super().production_violations()
        if not self.TOKEN_SECRET.get_secret_value().strip():
            violations.append("TOKEN_SECRET: empty, which disables the X-Token check")
        return violations
