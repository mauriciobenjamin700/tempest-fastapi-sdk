"""SMTP email helpers backed by aiosmtplib.

Requires the ``[email]`` extra. The dependency is imported lazily so
``import tempest_fastapi_sdk`` keeps working when the extra is not
installed — :class:`EmailUtils` raises :class:`ImportError` on first
instantiation instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import email.utils
import logging
import mimetypes
import re
from collections.abc import Iterable
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, NoReturn, TypedDict

from tempest_fastapi_sdk.exceptions.integration import (
    EmailDeliveryException,
    IntegrationDisabledException,
)

if TYPE_CHECKING:
    import jinja2

try:
    import aiosmtplib as _aiosmtplib_mod

    _aiosmtplib: ModuleType | None = _aiosmtplib_mod
except ImportError:  # pragma: no cover - guarded by extras
    _aiosmtplib = None

try:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
except ImportError:  # pragma: no cover - guarded by extras
    Environment = None  # type: ignore[assignment,misc]
    FileSystemLoader = None  # type: ignore[assignment,misc]
    select_autoescape = None  # type: ignore[assignment]


DEFAULT_BULK_BATCH_SIZE: int = 500
"""Recipients served by one SMTP connection in :meth:`EmailUtils.send_many`.

Mirrors the cursor page the Web Push broadcast walks in. Larger means fewer
handshakes and a longer-lived connection — which some providers close on a
schedule of their own, so the win flattens out.
"""

DEFAULT_BULK_CONCURRENCY: int = 32
"""Connections open at once during a bulk send.

Same default as the Web Push fan-out, and for the same reason: unbounded
concurrency is what a provider answers with throttling or a closed socket.
"""

_PERMANENT_FLOOR: int = 500
"""SMTP codes at or above this are permanent (``5xx``) refusals."""

_LOGGER: logging.Logger = logging.getLogger(__name__)
"""Where a transport failure is logged, once, before it is translated."""

_DEFAULT_ATTACHMENT_CONTENT_TYPE: str = "application/octet-stream"
"""Content type of an attachment whose type cannot be guessed from its name."""

_CONTENT_TYPE_PATTERN: re.Pattern[str] = re.compile(
    r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+/[!#$%&'*+\-.^_`|~0-9A-Za-z]+",
)
"""A bare ``type/subtype`` made of RFC 2045 token characters, no parameters."""

_FORBIDDEN_FILENAME_CHARACTERS: frozenset[str] = frozenset(
    {"\r", "\n", "\0", "/", "\\"}
)
"""Characters refused in an attachment filename.

Line breaks would be a header injection (the standard library refuses them
too, but only when the message is assembled); ``/`` and ``\\`` make the
name a path that a careless client may resolve against its download folder.
"""


class _SMTPConnectionOptions(TypedDict):
    """Connection keywords shared by ``aiosmtplib.send`` and ``aiosmtplib.SMTP``.

    Built once by :meth:`EmailUtils._connection_options`, so :meth:`EmailUtils.send`
    and :meth:`EmailUtils.send_many` cannot drift apart on login or TLS again.

    Attributes:
        hostname (str): SMTP host.
        port (int): SMTP port.
        username (str | None): Login user; ``None`` skips ``AUTH``.
        password (str | None): Login password; ``None`` with a username logs
            in with an empty password (aiosmtplib's rule).
        use_tls (bool): Implicit TLS from the first byte.
        start_tls (bool | None): ``True`` forces STARTTLS, ``None`` upgrades
            only when advertised, ``False`` never upgrades.
        timeout (float): Socket timeout in seconds.
    """

    hostname: str
    port: int
    username: str | None
    password: str | None
    use_tls: bool
    start_tls: bool | None
    timeout: float


def _envelope_address(address: str) -> str:
    """Reduce a header-style address to the bare mailbox SMTP puts in ``RCPT TO``.

    ``"Ana Ção <ana@example.com>"`` becomes ``"ana@example.com"``. The display
    name belongs to the header, where the standard library's ``SMTP`` policy
    encodes it as an RFC 2047 encoded-word; left in the envelope, its non-ASCII
    characters make aiosmtplib demand ``SMTPUTF8`` from the server even though
    the mailbox itself is ASCII. Mirrors aiosmtplib's own ``parse_address``:
    a string :func:`email.utils.parseaddr` cannot split is returned stripped.

    Args:
        address (str): A bare address or a ``Name <address>`` form.

    Returns:
        str: The addr-spec alone.
    """
    _, mailbox = email.utils.parseaddr(address)
    return mailbox or address.strip()


def _guess_content_type(filename: str) -> str:
    """Guess an attachment's content type from its file name.

    Uses :func:`mimetypes.guess_type`. A name the table does not know, and a
    name with a compression suffix (``report.tar.gz``, ``data.csv.gz``), map
    to ``application/octet-stream``: for those ``guess_type``
    describes the *decompressed* content, which is not what the bytes are.

    Args:
        filename (str): The attachment's file name, e.g. ``"invoice.pdf"``.

    Returns:
        str: A ``type/subtype`` string, e.g. ``"application/pdf"``.
    """
    guessed, encoding = mimetypes.guess_type(filename)
    if guessed is None or encoding is not None:
        return _DEFAULT_ATTACHMENT_CONTENT_TYPE
    return guessed


@dataclass(frozen=True, slots=True)
class EmailAttachment:
    """A file attached from memory, without touching the disk.

    Pass it in ``attachments`` next to (or instead of) a :class:`~pathlib.Path`
    — for example the ``bytes`` a PDF renderer returns.

    Attributes:
        filename (str): Name the recipient sees. Must be non-empty and free
            of line breaks, NUL, ``/`` and ``\\``.
        content (bytes): The file's bytes.
        content_type (str | None): ``type/subtype`` such as
            ``"application/pdf"``, without parameters. ``None`` (the default)
            guesses it from ``filename`` with :func:`mimetypes.guess_type`
            — the same guess a :class:`~pathlib.Path` attachment gets. An
            unknown extension, or a compression suffix such as ``.gz``,
            falls back to ``application/octet-stream``.

    Raises:
        ValueError: When ``filename`` is empty or carries a forbidden
            character, or ``content_type`` is not a bare ``type/subtype``.
    """

    filename: str
    content: bytes
    content_type: str | None = None

    def __post_init__(self) -> None:
        """Validate the filename and the explicit content type.

        Raises:
            ValueError: When ``filename`` is empty or carries a forbidden
                character, or ``content_type`` is not a bare
                ``type/subtype``.
        """
        if not self.filename:
            raise ValueError("Attachment filename must not be empty")
        forbidden = _FORBIDDEN_FILENAME_CHARACTERS.intersection(self.filename)
        if forbidden:
            raise ValueError(
                f"Attachment filename {self.filename!r} contains forbidden "
                f"characters: {sorted(forbidden)!r}",
            )
        if self.content_type is not None and not _CONTENT_TYPE_PATTERN.fullmatch(
            self.content_type,
        ):
            raise ValueError(
                f"Attachment content_type {self.content_type!r} is not a bare "
                "'type/subtype' such as 'application/pdf'",
            )

    @property
    def resolved_content_type(self) -> str:
        """The content type the message is sent with.

        Returns:
            str: ``content_type`` when given, otherwise the type guessed
            from ``filename``.
        """
        if self.content_type is not None:
            return self.content_type
        return _guess_content_type(self.filename)

    @classmethod
    def from_path(cls, path: Path) -> EmailAttachment:
        """Read a file from disk into an attachment.

        Args:
            path (Path): The file to read. Its ``name`` becomes the
                attachment filename and drives the content-type guess.

        Returns:
            EmailAttachment: The attachment, with ``content_type`` left
            ``None`` so the type is guessed from the name.

        Raises:
            OSError: When the file cannot be read.
            ValueError: When the file name carries a forbidden character.
        """
        return cls(filename=path.name, content=path.read_bytes())


@dataclass(frozen=True)
class FailedRecipient:
    """One address a bulk send could not deliver to.

    Attributes:
        email (str): The address that failed.
        code (int | None): SMTP reply code, when the server gave one.
        message (str): The server's reply text, verbatim.
    """

    email: str
    code: int | None
    message: str


@dataclass(frozen=True)
class BulkEmailReport:
    """What a bulk send actually did.

    Split by what the caller should do next, which is the whole point:
    ``5xx`` means the mailbox does not exist and the address should be
    pruned, ``4xx`` means full or greylisted and the message should be
    requeued. Collapsing them into one "failed" list forces the caller to
    re-parse SMTP codes it already had.

    Attributes:
        delivered (int): Messages the server accepted.
        permanent (list[FailedRecipient]): ``5xx`` refusals — prune these.
        transient (list[FailedRecipient]): ``4xx`` refusals — retry these.
    """

    delivered: int
    permanent: list[FailedRecipient]
    transient: list[FailedRecipient]

    @property
    def failed(self) -> int:
        """Return how many recipients did not receive the message.

        Returns:
            int: ``len(permanent) + len(transient)``.
        """
        return len(self.permanent) + len(self.transient)


@dataclass(frozen=True)
class _BatchOutcome:
    """One connection's share of a bulk send.

    Attributes:
        delivered (int): Messages accepted on this connection.
        permanent (list[FailedRecipient]): ``5xx`` refusals in this batch.
        transient (list[FailedRecipient]): ``4xx`` refusals in this batch.
    """

    delivered: int
    permanent: list[FailedRecipient]
    transient: list[FailedRecipient]


def _classify(
    failure: FailedRecipient,
    *,
    permanent: list[FailedRecipient],
    transient: list[FailedRecipient],
) -> None:
    """File a refusal under permanent or transient by its SMTP code.

    A missing code is filed as transient: the safe error is retrying an
    address that will never work, not pruning one that would have.

    Args:
        failure (FailedRecipient): The refusal to file.
        permanent (list[FailedRecipient]): Accumulator for ``5xx``.
        transient (list[FailedRecipient]): Accumulator for ``4xx``.
    """
    if failure.code is not None and failure.code >= _PERMANENT_FLOOR:
        permanent.append(failure)
    else:
        transient.append(failure)


class EmailUtils:
    """Send transactional emails via SMTP.

    Connection configuration is supplied at construction time; each
    :meth:`send` call opens a fresh SMTP connection (aiosmtplib's
    high-level ``send`` helper handles connect/login/quit). For
    high-volume scenarios consider holding a persistent connection
    via ``aiosmtplib.SMTP`` directly.

    Attributes:
        host (str): SMTP server hostname.
        port (int): SMTP port.
        from_addr (str): Default sender address used as the ``From``
            header.
        use_tls (bool): Whether to connect using SSL/TLS from the
            start (port 465 style).
        use_starttls (bool): Whether to upgrade to TLS via STARTTLS
            after connect (port 587 style). Opportunistic — the upgrade
            happens only when the server advertises STARTTLS, so a plain
            server (e.g. MailHog) is left as-is instead of raising.
        require_tls (bool): Whether a session without TLS is refused. With
            ``use_tls`` off, STARTTLS becomes mandatory: a server (or a
            man in the middle) that does not advertise it gets no ``AUTH``
            and no message.
        enabled (bool): ``False`` when the e-mail integration is switched
            off; every send then raises ``IntegrationDisabledException``.
    """

    def __init__(
        self,
        host: str,
        port: int,
        *,
        from_addr: str,
        username: str | None = None,
        password: str | None = None,
        use_tls: bool = False,
        use_starttls: bool = True,
        require_tls: bool = False,
        timeout: float = 30.0,
        template_dir: str | Path | None = None,
        enabled: bool = True,
    ) -> None:
        """Initialize.

        Args:
            host (str): SMTP server hostname.
            port (int): SMTP port. Common values: ``25`` (plain),
                ``465`` (SSL/TLS), ``587`` (STARTTLS).
            from_addr (str): Default sender address.
            username (str | None): Auth username. When set, both
                :meth:`send` and :meth:`send_many` log in after connecting
                (and after STARTTLS, when it happens); ``None`` skips
                ``AUTH``.
            password (str | None): Auth password. ``None`` with a
                ``username`` logs in with an empty password — aiosmtplib's
                own rule, applied on both paths.
            use_tls (bool): Connect using SSL/TLS immediately. Set
                this for port ``465``.
            use_starttls (bool): Upgrade to TLS via STARTTLS after
                connect. Set this for port ``587`` (default). The upgrade
                is opportunistic — it is skipped (rather than raising)
                when the server doesn't advertise STARTTLS, so plain dev
                servers like MailHog work without extra config.
            require_tls (bool): Refuse to send without TLS. With
                ``use_tls`` on it changes nothing (the connection is TLS
                from the first byte); otherwise STARTTLS is forced, and a
                server whose ``EHLO`` does not advertise it fails the send
                with :class:`~tempest_fastapi_sdk.exceptions.EmailDeliveryException`
                before any ``AUTH`` or ``MAIL FROM`` crosses the wire. That
                closes the downgrade the opportunistic default allows: an
                attacker on the path strips ``STARTTLS`` from the reply and
                reads the credentials. Default ``False`` so a plain
                development catcher (MailHog, Mailpit) keeps working;
                ``EmailSettings`` refuses to boot in production without it
                or ``SMTP_USE_SSL``.
            timeout (float): SMTP socket timeout in seconds.
            template_dir (str | Path | None): Directory holding Jinja2
                templates for :meth:`render_template`. Optional —
                templates can be opted into later, and the directory is
                only loaded on first render. Requires the ``[email]``
                extra (Jinja2 ships alongside aiosmtplib).
            enabled (bool): ``False`` builds a mailer for an integration
                switched off by ``EMAIL_ENABLED=false``: :meth:`send` and
                :meth:`send_many` raise
                :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`
                (``503``, ``details={"integration": "email"}``) before
                building any message, and the ``[email]`` extra is not
                required. :meth:`render_template` keeps working.
                ``EmailSettings.email_kwargs`` passes it. Default ``True``.

        Raises:
            ImportError: When the ``[email]`` extra is not installed and
                ``enabled`` is ``True``.
            ValueError: When ``require_tls`` is on while both ``use_tls``
                and ``use_starttls`` are off — no TLS mode is left to
                require.

        Notes:
            Jinja environments are memoized one per resolved locale, plus a
            ``None`` key for locale-less renders, and built lazily on first
            use.
        """
        if enabled and _aiosmtplib is None:
            raise ImportError(
                "EmailUtils requires the [email] extra. "
                "Install with `pip install tempest-fastapi-sdk[email]`."
            )
        if require_tls and not (use_tls or use_starttls):
            raise ValueError(
                "EmailUtils: require_tls=True needs use_tls=True (port 465) or "
                "use_starttls=True (port 587); both are off"
            )
        self.enabled: bool = enabled
        self.host: str = host
        self.port: int = port
        self.from_addr: str = from_addr
        self._username: str | None = username
        self._password: str | None = password
        self.use_tls: bool = use_tls
        self.use_starttls: bool = use_starttls
        self.require_tls: bool = require_tls
        self._timeout: float = timeout
        self._template_dir: Path | None = (
            Path(template_dir) if template_dir is not None else None
        )
        self._jinja_envs: dict[str | None, jinja2.Environment] = {}

    def _connection_options(self) -> _SMTPConnectionOptions:
        """Build the connection keywords both send paths hand to aiosmtplib.

        One rule for login and one for TLS, shared by :meth:`send` (through
        ``aiosmtplib.send``) and :meth:`send_many` (through
        ``aiosmtplib.SMTP``), which both log in on connect.

        * **Login** — aiosmtplib logs in whenever ``username`` is set, with
          ``password or ""``. ``None`` username skips ``AUTH``.
        * **TLS** — ``use_tls`` means implicit TLS and disables STARTTLS
          (aiosmtplib refuses the pair). Otherwise ``require_tls`` forces
          STARTTLS (``True``), ``use_starttls`` alone makes it
          opportunistic (``None``), and neither disables it (``False``).

        Returns:
            _SMTPConnectionOptions: Keywords for ``aiosmtplib.send`` or
            ``aiosmtplib.SMTP``.
        """
        start_tls: bool | None
        if self.use_tls:
            start_tls = False
        elif self.require_tls:
            start_tls = True
        elif self.use_starttls:
            start_tls = None
        else:
            start_tls = False
        return {
            "hostname": self.host,
            "port": self.port,
            "username": self._username,
            "password": self._password,
            "use_tls": self.use_tls,
            "start_tls": start_tls,
            "timeout": self._timeout,
        }

    def require_enabled(self) -> None:
        """Refuse to go on when the e-mail integration is switched off.

        Called first by :meth:`send` and :meth:`send_many`. Code that has
        to decide **before** a side effect whether a mail can go out — the
        auth service refuses a signup that would need an activation link —
        calls it directly.

        Raises:
            IntegrationDisabledException: When the mailer was built with
                ``enabled=False``.
        """
        if not self.enabled:
            raise IntegrationDisabledException("email")

    def _build_message(
        self,
        recipients: list[str],
        *,
        subject: str,
        body: str,
        html: str | None,
        cc: list[str],
        reply_to: str | None,
        from_addr: str | None,
        attachments: Iterable[Path | EmailAttachment] | None,
    ) -> EmailMessage:
        """Assemble one message, shared by :meth:`send` and the bulk path.

        Args:
            recipients (list[str]): Addresses for the ``To`` header.
            subject (str): Subject line.
            body (str): Plain-text body.
            html (str | None): Optional HTML alternative.
            cc (list[str]): ``Cc`` recipients.
            reply_to (str | None): ``Reply-To`` header.
            from_addr (str | None): Sender override.
            attachments (Iterable[Path | EmailAttachment] | None): Files to
                attach, read from disk or carried in memory. Each part's
                ``Content-Type`` comes from
                :attr:`EmailAttachment.resolved_content_type`.

        Returns:
            EmailMessage: The assembled message.

        Raises:
            OSError: When a ``Path`` attachment cannot be read.
            ValueError: When a ``Path`` attachment's name carries a
                forbidden character.
        """
        message = EmailMessage()
        message["From"] = from_addr or self.from_addr
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject
        if cc:
            message["Cc"] = ", ".join(cc)
        if reply_to:
            message["Reply-To"] = reply_to
        message.set_content(body)
        if html is not None:
            message.add_alternative(html, subtype="html")

        for item in attachments or ():
            attachment = (
                item
                if isinstance(item, EmailAttachment)
                else EmailAttachment.from_path(item)
            )
            maintype, subtype = attachment.resolved_content_type.split("/", 1)
            message.add_attachment(
                attachment.content,
                maintype=maintype,
                subtype=subtype,
                filename=attachment.filename,
            )
        return message

    async def send(
        self,
        to: str | Iterable[str],
        subject: str,
        body: str,
        *,
        html: str | None = None,
        cc: Iterable[str] | None = None,
        bcc: Iterable[str] | None = None,
        attachments: Iterable[Path | EmailAttachment] | None = None,
        reply_to: str | None = None,
        from_addr: str | None = None,
    ) -> None:
        """Send a single email.

        Args:
            to (str | Iterable[str]): Recipient address(es). Listed
                in the ``To`` header.
            subject (str): Subject line.
            body (str): Plain-text body. Always sent; the HTML
                alternative is added as a multipart child when
                ``html`` is also provided.
            html (str | None): Optional HTML alternative body.
            cc (Iterable[str] | None): Additional ``Cc`` recipients.
            bcc (Iterable[str] | None): ``Bcc`` recipients (added to
                the envelope, not the headers).
            attachments (Iterable[Path | EmailAttachment] | None): Files to
                attach. A ``Path`` is read from disk and its content type is
                guessed from its name; an :class:`EmailAttachment` carries
                its bytes in memory, with an explicit or guessed type.
            reply_to (str | None): Value for the ``Reply-To`` header.
            from_addr (str | None): Override the default sender for
                this message.

        Raises:
            IntegrationDisabledException: When the mailer was built with
                ``enabled=False``. Nothing is sent.
            EmailDeliveryException: When the transport fails — the host
                does not resolve, the connection is refused or times out,
                the TLS handshake fails, the login is rejected, or the
                server refuses the message (``503 EMAIL_UNAVAILABLE``).
                The original ``aiosmtplib`` / ``OSError`` is chained as
                ``__cause__``, so the SMTP reply code stays reachable.
                Logged once at ``ERROR`` first — see :meth:`_raise_delivery_failed`.
            OSError: When an ``attachments`` path cannot be read. That
                is the caller's input, not the transport, so it is not
                translated.
            ValueError: When an ``attachments`` path's name carries a
                forbidden character (see :class:`EmailAttachment`).

        Notes:
            STARTTLS is negotiated **opportunistically** by default:
            aiosmtplib upgrades the connection only when the server
            advertises support, so a plain server such as MailHog does not
            hard-fail with ``SMTP STARTTLS extension not supported by
            server``. The same rule lets an attacker strip the keyword and
            read the ``AUTH``; ``require_tls=True`` forces the upgrade and
            fails there instead. ``use_tls`` (implicit TLS / SMTPS) is
            mutually exclusive with STARTTLS, so the upgrade is disabled in
            that case.

            The envelope (``MAIL FROM`` / ``RCPT TO``) carries the bare
            addresses: ``"Ana Ção <ana@example.com>"`` in ``to``, ``cc`` or
            ``bcc`` puts ``ana@example.com`` in ``RCPT TO`` and the name,
            RFC 2047 encoded, in the header. ``SMTPUTF8`` is required only
            when an **address** is non-ASCII.
        """
        self.require_enabled()
        recipients: list[str] = [to] if isinstance(to, str) else list(to)
        cc_list: list[str] = list(cc or [])
        bcc_list: list[str] = list(bcc or [])

        message = self._build_message(
            recipients,
            subject=subject,
            body=body,
            html=html,
            cc=cc_list,
            reply_to=reply_to,
            from_addr=from_addr,
            attachments=attachments,
        )

        assert _aiosmtplib is not None, "guarded by __init__"
        try:
            await _aiosmtplib.send(
                message,
                recipients=[
                    _envelope_address(address)
                    for address in recipients + cc_list + bcc_list
                ],
                **self._connection_options(),
            )
        except (_aiosmtplib.SMTPException, OSError) as exc:
            self._raise_delivery_failed(exc)

    def _raise_delivery_failed(self, exc: BaseException) -> NoReturn:
        """Log a transport failure once and raise ``EmailDeliveryException``.

        The record names only the SMTP host and port, never a recipient
        or a credential. A failure the server answered (an
        ``SMTPResponseException`` or ``SMTPRecipientsRefused``) is logged
        with its class and reply code but **without** the traceback: the
        reply text, and the exception's ``args``, can quote the refused
        address. Every other failure — DNS, refused connection, timeout,
        TLS handshake — carries ``exc_info``, which is where the
        diagnosis lives (``[SSL: WRONG_VERSION_NUMBER]`` is implicit TLS
        against a STARTTLS port).

        The raised exception chains ``exc`` only when it carries no
        server reply: a refusal is raised ``from None``, so the generic
        ``AppException`` handler — which logs every 5xx with ``exc_info``
        — never prints the reply text or the refused address either.

        Args:
            exc (BaseException): The ``aiosmtplib`` error or ``OSError``
                the transport raised.

        Raises:
            EmailDeliveryException: Always — the ``503 EMAIL_UNAVAILABLE``.
        """
        assert _aiosmtplib is not None, "guarded by __init__"
        answered: bool = isinstance(
            exc, (_aiosmtplib.SMTPResponseException, _aiosmtplib.SMTPRecipientsRefused)
        )
        _LOGGER.error(
            "SMTP delivery failed on %s:%s (%s)",
            self.host,
            self.port,
            type(exc).__name__,
            exc_info=None if answered else exc,
            extra={
                "smtp_host": self.host,
                "smtp_port": self.port,
                "smtp_error": type(exc).__name__,
                "smtp_code": getattr(exc, "code", None),
            },
        )
        if answered:
            raise EmailDeliveryException() from None
        raise EmailDeliveryException() from exc

    async def send_many(
        self,
        recipients: Iterable[str],
        subject: str,
        body: str,
        *,
        html: str | None = None,
        reply_to: str | None = None,
        from_addr: str | None = None,
        batch_size: int = DEFAULT_BULK_BATCH_SIZE,
        max_concurrency: int = DEFAULT_BULK_CONCURRENCY,
    ) -> BulkEmailReport:
        """Send one message to many recipients and report what happened.

        The loop a caller would otherwise write — ``for user in users:
        await mailer.send(...)`` — has four problems this method exists to
        remove, and the first two are why it is not simply ``gather`` over
        :meth:`send`:

        * **One connection per message.** :meth:`send` opens, authenticates
          and quits every time, so five thousand recipients cost five
          thousand TLS handshakes. Here each batch opens **one** connection
          and reuses it, which is where the time goes: connections drop
          from ``len(recipients)`` to ``len(recipients) / batch_size``.
        * **Unbounded fan-out.** ``gather`` over the whole list opens as
          many connections as there are recipients, and every hosted SMTP
          provider caps how many a sender may hold at once — past the cap
          the extra ones are throttled or dropped, and the cap belongs to
          the provider, not to us. At most ``max_concurrency`` connections
          are open at once — the same default the Web Push broadcast
          uses.
        * **Partial failure is unreportable.** The first bad address ends
          the loop; wrapping each item in ``try/except`` throws the detail
          away. Per-recipient failures never raise here, they land in the
          report.
        * **A dead address looks like a busy one.** SMTP separates ``5xx``
          (this mailbox does not exist — stop trying) from ``4xx`` (full,
          greylisted — try later), and the two call for opposite actions:
          prune versus requeue. They are reported apart.

        Concurrency is per connection, not per message: SMTP is a serial
        protocol on a single socket, so a batch is sent sequentially over
        its own connection and parallelism comes from running several
        batches at once.

        Args:
            recipients (Iterable[str]): Addresses to deliver to. Each gets
                its own message — nobody sees anyone else's address.
                A ``Name <address>`` form is accepted: the bare address goes
                in ``RCPT TO``, and a failure reports the string as passed.
            subject (str): Subject line, shared by every message.
            body (str): Plain-text body, shared by every message.
            html (str | None): Optional HTML alternative body.
            reply_to (str | None): Value for the ``Reply-To`` header.
            from_addr (str | None): Override the default sender.
            batch_size (int): Recipients per connection. Larger means
                fewer handshakes and a longer-lived connection, which some
                providers cut off on their own schedule.
            max_concurrency (int): Connections open at once.

        Returns:
            BulkEmailReport: Delivered count plus the permanent and
            transient failures, each with the code and message the server
            gave.

        Raises:
            IntegrationDisabledException: When the mailer was built with
                ``enabled=False``. Nothing is sent.
            EmailDeliveryException: Only for a failure of the operation
                itself — the host does not resolve, the connection is
                refused or times out, the TLS handshake fails,
                authentication is rejected, the server drops the
                connection mid-batch. Same ``503 EMAIL_UNAVAILABLE`` as
                :meth:`send`, with the ``aiosmtplib`` / ``OSError`` chained
                as ``__cause__``. A failure that belongs to one recipient
                is reported, never raised. Batches already delivered when
                another batch fails are not reported: the raise replaces
                the report.
            ValueError: When ``batch_size`` or ``max_concurrency`` is not
                positive, which would otherwise deliver nothing at all.
        """
        self.require_enabled()
        if batch_size <= 0 or max_concurrency <= 0:
            raise ValueError(
                "send_many: batch_size and max_concurrency must be positive; "
                f"got batch_size={batch_size}, max_concurrency={max_concurrency}"
            )

        targets: list[str] = [address for address in recipients if address]
        if not targets:
            return BulkEmailReport(delivered=0, permanent=[], transient=[])

        batches: list[list[str]] = [
            targets[start : start + batch_size]
            for start in range(0, len(targets), batch_size)
        ]
        limit = asyncio.Semaphore(max_concurrency)

        async def run(batch: list[str]) -> _BatchOutcome:
            """Deliver one batch over a single connection."""
            async with limit:
                return await self._send_batch(
                    batch,
                    subject=subject,
                    body=body,
                    html=html,
                    reply_to=reply_to,
                    from_addr=from_addr,
                )

        outcomes = await asyncio.gather(*(run(batch) for batch in batches))
        return BulkEmailReport(
            delivered=sum(outcome.delivered for outcome in outcomes),
            permanent=[row for outcome in outcomes for row in outcome.permanent],
            transient=[row for outcome in outcomes for row in outcome.transient],
        )

    async def _send_batch(
        self,
        batch: list[str],
        *,
        subject: str,
        body: str,
        html: str | None,
        reply_to: str | None,
        from_addr: str | None,
    ) -> _BatchOutcome:
        """Deliver one batch of recipients over a single SMTP connection.

        Args:
            batch (list[str]): The addresses this connection serves.
            subject (str): Subject line.
            body (str): Plain-text body.
            html (str | None): Optional HTML alternative.
            reply_to (str | None): ``Reply-To`` header.
            from_addr (str | None): Sender override.

        Returns:
            _BatchOutcome: Counts and per-recipient failures for this
            batch.

        Raises:
            EmailDeliveryException: When the connection, the login or the
                session fails — that is the operation failing, not one
                recipient.
        """
        assert _aiosmtplib is not None, "guarded by __init__"
        delivered = 0
        permanent: list[FailedRecipient] = []
        transient: list[FailedRecipient] = []

        client = _aiosmtplib.SMTP(**self._connection_options())
        try:
            await client.connect()
        except (_aiosmtplib.SMTPException, OSError) as exc:
            self._raise_delivery_failed(exc)
        try:
            for address in batch:
                message = self._build_message(
                    [address],
                    subject=subject,
                    body=body,
                    html=html,
                    cc=[],
                    reply_to=reply_to,
                    from_addr=from_addr,
                    attachments=None,
                )
                try:
                    await client.send_message(
                        message, recipients=[_envelope_address(address)]
                    )
                except _aiosmtplib.SMTPRecipientsRefused as exc:
                    for refusal in exc.recipients:
                        _classify(
                            FailedRecipient(
                                email=address,
                                code=refusal.code,
                                message=str(refusal.message),
                            ),
                            permanent=permanent,
                            transient=transient,
                        )
                except _aiosmtplib.SMTPResponseException as exc:
                    _classify(
                        FailedRecipient(
                            email=address,
                            code=exc.code,
                            message=str(exc.message),
                        ),
                        permanent=permanent,
                        transient=transient,
                    )
                else:
                    delivered += 1
        except (_aiosmtplib.SMTPException, OSError) as exc:
            self._raise_delivery_failed(exc)
        finally:
            with contextlib.suppress(Exception):
                await client.quit()

        return _BatchOutcome(
            delivered=delivered,
            permanent=permanent,
            transient=transient,
        )

    def render_template(
        self,
        template_name: str,
        context: dict[str, Any],
        *,
        locale: str | None = None,
    ) -> str:
        """Render a Jinja2 template from ``template_dir`` with ``context``.

        The Jinja environment is built lazily on first call and
        memoized per ``locale`` — subsequent renders for the same locale
        reuse the same loader. HTML autoescaping is enabled for
        ``.html`` / ``.htm`` / ``.xml`` templates so caller-supplied
        values cannot break out into markup.

        Template lookup order (first hit wins):

        1. ``template_dir/<locale>/<name>`` — project override, this locale.
        2. ``template_dir/<name>`` — project override, legacy flat layout.
        3. ``<sdk>/auth/templates/<locale>/<name>`` — SDK bundled, this
           locale (e.g. the localized activation / password-reset emails).

        When ``locale`` is ``None`` the locale subdirectories are skipped
        and only the flat ``template_dir`` and the SDK bundled root are
        searched — this preserves the pre-0.59 behavior for generic
        callers that ship their own ``template_dir``.

        Args:
            template_name (str): Template filename (e.g. ``"welcome.html"``,
                ``"password_reset.txt"``).
            context (dict[str, Any]): Variables exposed inside the
                template.
            locale (str | None): Canonical locale (e.g. ``"pt-BR"`` /
                ``"en-US"``) selecting the per-locale template
                subdirectory. ``None`` uses the flat layout.

        Returns:
            str: Rendered template body — pass this directly to
            :meth:`send` as ``body`` (text) or ``html``.

        Raises:
            RuntimeError: When ``template_dir`` was not configured at
                construction time.
            ImportError: When Jinja2 is missing (it ships with the
                ``[email]`` extra since v0.24.0; older installs may
                need to upgrade).
            jinja2.TemplateNotFound: When the file cannot be located
                under ``template_dir``.

        Example:

            >>> emails = EmailUtils(..., template_dir="emails/")
            >>> html = emails.render_template(
            ...     "welcome.html",
            ...     {"user_name": "Ana", "app_url": "https://app/"},
            ...     locale="pt-BR",
            ... )
            >>> await emails.send(
            ...     "ana@example.com",
            ...     subject="Bem-vinda!",
            ...     body="Bem-vinda, Ana!",
            ...     html=html,
            ... )

        Notes:
            Templates resolve through a ``ChoiceLoader``: the project's own
            ``template_dir`` first, then the SDK's bundled ones
            (``auth/activation``, ``auth/password_reset``). That is what lets
            the bundled auth flow render its default emails without the
            caller having to ship a ``template_dir`` at all.

            The bundled templates live under per-locale subdirectories
            (``pt-BR`` / ``en-US``), so a locale-less render falls back to
            the default locale's subdirectory to reach them.
        """
        if Environment is None:
            raise ImportError(
                "EmailUtils.render_template requires Jinja2. "
                "Install with `pip install tempest-fastapi-sdk[email]`."
            )
        env = self._jinja_envs.get(locale)
        if env is None:
            from jinja2 import ChoiceLoader

            search_paths: list[Path] = []
            sdk_auth_templates = Path(__file__).resolve().parent.parent / (
                "auth/templates"
            )
            from tempest_fastapi_sdk.auth.locale import DEFAULT_AUTH_LOCALE

            bundled_locale = locale or DEFAULT_AUTH_LOCALE
            if self._template_dir is not None:
                if locale is not None:
                    search_paths.append(self._template_dir / locale)
                search_paths.append(self._template_dir)
            if (sdk_auth_templates / bundled_locale).is_dir():
                search_paths.append(sdk_auth_templates / bundled_locale)
            if sdk_auth_templates.is_dir():
                search_paths.append(sdk_auth_templates)
            if not search_paths:
                raise RuntimeError(
                    "EmailUtils.render_template needs either ``template_dir`` "
                    "set or the SDK auth templates to be reachable."
                )
            env = Environment(
                loader=ChoiceLoader([FileSystemLoader(str(p)) for p in search_paths]),
                autoescape=select_autoescape(["html", "htm", "xml"]),
                enable_async=False,
            )
            self._jinja_envs[locale] = env
        template = env.get_template(template_name)
        rendered: str = template.render(**context)
        return rendered


__all__: list[str] = [
    "DEFAULT_BULK_BATCH_SIZE",
    "DEFAULT_BULK_CONCURRENCY",
    "BulkEmailReport",
    "EmailUtils",
    "FailedRecipient",
]
