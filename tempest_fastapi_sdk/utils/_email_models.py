"""Value types and constants of :mod:`tempest_fastapi_sdk.utils.email`.

Attachments, the bulk-send report and the helpers :class:`EmailUtils`
uses to build an envelope. Split out of
:mod:`tempest_fastapi_sdk.utils.email`, which re-exports every public name
from its own path. Nothing here imports ``aiosmtplib`` or ``jinja2``.
"""

from __future__ import annotations

import email.utils
import mimetypes
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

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


__all__: list[str] = [
    "DEFAULT_BULK_BATCH_SIZE",
    "DEFAULT_BULK_CONCURRENCY",
    "BulkEmailReport",
    "EmailAttachment",
    "FailedRecipient",
]
