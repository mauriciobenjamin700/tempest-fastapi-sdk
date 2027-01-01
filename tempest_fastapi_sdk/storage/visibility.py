"""Check that each bucket answers anonymous reads the way the app declares.

A private bucket whose policy on the store allows anonymous ``GetObject`` keeps
working: uploads succeed and presigned URLs open. Dropping the query string of
one of those URLs is then enough to read the object, and nothing fails to say
so. The opposite mistake, a public bucket that denies anonymous reads, only
shows up as broken images in the browser (#1329).

:func:`verify_bucket_visibility` measures it instead of reading the bucket
policy, which many S3-compatible stores do not implement or guard behind extra
permissions: it writes a small object under :data:`VISIBILITY_PROBE_PREFIX`,
fetches it **without a signature** from the address presigned URLs point at,
and deletes it.

What the probe sees is that one prefix. A policy that opens another prefix of
the bucket only (``avatars/*``) is not noticed.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx
from tempest_common.storage.client import ObjectStorageClient
from tempest_common.storage.errors import StorageError
from tempest_common.storage.local_client import (
    LocalObjectStorageClient as CommonLocalObjectStorageClient,
)

from tempest_fastapi_sdk.core.enums import BaseStrEnum

logger: logging.Logger = logging.getLogger(__name__)

VISIBILITY_PROBE_PREFIX: str = ".tempest-probe/"
"""Key prefix reserved for the probe objects; the rest of the key is a UUID."""

DEFAULT_VISIBILITY_TIMEOUT: float = 5.0
"""Seconds each network step of the unsigned GET may take."""

DEFAULT_VISIBILITY_INTERVAL: float = 300.0
"""Seconds a readiness check reuses its last answer before probing again."""


class BucketVisibilityOutcomeEnum(BaseStrEnum):
    """What the probe concluded about one bucket.

    Attributes:
        OK: The bucket answers as declared.
        EXPOSED: A private bucket served the object to an unsigned GET.
        UNREADABLE: A public bucket refused the unsigned GET (401/403).
        UNVERIFIED: No conclusion: the store could not be written, the
            public address did not answer, or a ``200`` came from something
            other than the store. A ``401``/``403`` from a proxy in front of
            it is not told apart from the store's own.
        UNUSED: An optional bucket the probe could not write to because it is
            missing, or because the credential has no access to it. A store
            answers the second to a credential that cannot list buckets even
            when the bucket does not exist.
    """

    OK = "ok"
    EXPOSED = "exposed"
    UNREADABLE = "unreadable"
    UNVERIFIED = "unverified"
    UNUSED = "unused"


_UNUSED_CODES: frozenset[str] = frozenset({"NoSuchBucket", "AccessDenied"})
"""S3 codes of a write that mean an optional bucket is not in use."""


@dataclass(frozen=True, slots=True)
class BucketVisibilityReport:
    """The result of probing one bucket.

    Attributes:
        bucket (str): The bucket probed.
        public (bool): Whether the application declares it public.
        outcome (BucketVisibilityOutcomeEnum): The conclusion.
        status_code (int | None): Status of the unsigned GET, ``None`` when
            it got no answer or was never sent.
        detail (str): Why the outcome is ``UNVERIFIED`` or ``UNUSED``; empty
            otherwise.
            Carries error names and S3 codes, never a credential.
    """

    bucket: str
    public: bool
    outcome: BucketVisibilityOutcomeEnum
    status_code: int | None = None
    detail: str = ""

    @property
    def ok(self) -> bool:
        """Tell whether there is nothing to fix in this bucket.

        Returns:
            bool: ``True`` when it answers as declared, or is optional and not
            in use.
        """
        return self.outcome in {
            BucketVisibilityOutcomeEnum.OK,
            BucketVisibilityOutcomeEnum.UNUSED,
        }

    def __str__(self) -> str:
        """Describe the result in one line, for a terminal or a log.

        Returns:
            str: Bucket, declared visibility, status code and conclusion.
        """
        declared = "public" if self.public else "private"
        status = "no answer" if self.status_code is None else str(self.status_code)
        conclusion = {
            BucketVisibilityOutcomeEnum.OK: "as declared",
            BucketVisibilityOutcomeEnum.EXPOSED: (
                "anyone with an object's URL can read it without a signature"
            ),
            BucketVisibilityOutcomeEnum.UNREADABLE: "anonymous reads are denied",
            BucketVisibilityOutcomeEnum.UNVERIFIED: f"not verified: {self.detail}",
            BucketVisibilityOutcomeEnum.UNUSED: f"not in use: {self.detail}",
        }[self.outcome]
        return (
            f"bucket {self.bucket!r} (declared {declared}): "
            f"unsigned GET -> {status}, {conclusion}"
        )


class StorageVisibilityError(RuntimeError):
    """Raised at startup when a private bucket is readable by anyone.

    Attributes:
        reports (list[BucketVisibilityReport]): The exposed buckets.
    """

    def __init__(self, reports: Collection[BucketVisibilityReport]) -> None:
        """Build the message from the exposed buckets.

        Args:
            reports (Collection[BucketVisibilityReport]): The exposed buckets.
        """
        self.reports: list[BucketVisibilityReport] = list(reports)
        super().__init__(
            "ENV=production refuses private buckets that serve anonymous reads:\n- "
            + "\n- ".join(sorted(str(report) for report in self.reports))
        )


def declared_buckets(client: ObjectStorageClient) -> list[str]:
    """List the buckets a client was configured with.

    Args:
        client (ObjectStorageClient): The storage client.

    Returns:
        list[str]: The default bucket, the ones with a credential of their
        own and the public ones, without repetition.
    """
    default: str | None = getattr(client, "default_bucket", None)
    return list(
        dict.fromkeys(
            [
                *([default] if default else []),
                *sorted(getattr(client, "routed_buckets", ())),
                *sorted(getattr(client, "public_buckets", ())),
            ]
        )
    )


def _error_name(exc: Exception) -> str:
    """Name a failure without its message, which may carry an address.

    Args:
        exc (Exception): The failure.

    Returns:
        str: The class name, plus the S3 code when the store gave one.
    """
    code = getattr(exc, "s3_code", None)
    return f"{type(exc).__name__} ({code})" if code else type(exc).__name__


async def _unsigned_get(
    url: str, expected: bytes, *, timeout: float
) -> tuple[int, bool]:
    """Fetch a URL with no credential, reading no more than the probe's size.

    Redirects are followed, as a browser does.

    Args:
        url (str): The URL, already without its query string.
        expected (bytes): The content the probe wrote.
        timeout (float): Seconds each network step may take.

    Returns:
        tuple[int, bool]: The final status code, and whether the body is the
        probe's.

    Raises:
        httpx.HTTPError: When the address does not answer.
    """
    body = b""
    async with (
        httpx.AsyncClient(timeout=timeout, follow_redirects=True) as http,
        http.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response,
    ):
        if response.status_code == httpx.codes.OK:
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > len(expected):
                    break
        return response.status_code, body == expected


def _conclude(
    bucket: str, *, public: bool, status_code: int, is_probe: bool
) -> BucketVisibilityReport:
    """Turn the unsigned answer into a report.

    A ``200`` counts as an anonymous read only when it carries the probe's
    bytes: a proxy or a single-page app in front of the address answers
    ``200`` to any path, which says nothing about the bucket.

    Args:
        bucket (str): The bucket probed.
        public (bool): Whether it is declared public.
        status_code (int): Status of the unsigned GET.
        is_probe (bool): Whether the body is the one the probe wrote.

    Returns:
        BucketVisibilityReport: The report.
    """
    denied = status_code in {httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN}
    detail = ""
    if is_probe:
        outcome = (
            BucketVisibilityOutcomeEnum.OK
            if public
            else BucketVisibilityOutcomeEnum.EXPOSED
        )
    elif denied:
        outcome = (
            BucketVisibilityOutcomeEnum.UNREADABLE
            if public
            else BucketVisibilityOutcomeEnum.OK
        )
    else:
        outcome = BucketVisibilityOutcomeEnum.UNVERIFIED
        detail = (
            "the body is not the probe object, so another server answered"
            if status_code == httpx.codes.OK
            else "neither the object nor a 401/403"
        )
    return BucketVisibilityReport(
        bucket=bucket,
        public=public,
        outcome=outcome,
        status_code=status_code,
        detail=detail,
    )


async def _probe_bucket(
    client: ObjectStorageClient,
    bucket: str,
    *,
    public: bool,
    optional: bool,
    timeout: float,
) -> BucketVisibilityReport:
    """Write, fetch unsigned and delete one probe object.

    The address is a presigned URL without its query string, so it is the
    host, the scheme and the bucket addressing browsers get, signed with the
    credential of this bucket. The delete runs whatever happened before it,
    a failed write included, since a write that timed out may have landed.

    Args:
        client (ObjectStorageClient): The storage client.
        bucket (str): The bucket to probe.
        public (bool): Whether it is declared public.
        optional (bool): Whether the bucket may be missing.
        timeout (float): Seconds each network step of the GET may take.

    Returns:
        BucketVisibilityReport: The report.
    """
    token = uuid.uuid4().hex
    key = f"{VISIBILITY_PROBE_PREFIX}{token}"
    content = f"tempest visibility probe {token}".encode()
    stored = False
    try:
        await client.put_object(key, content, bucket=bucket)
        stored = True
        signed = urlsplit(await client.presigned_get_url(key, bucket=bucket))
        url = urlunsplit((signed.scheme, signed.netloc, signed.path, "", ""))
        status_code, is_probe = await _unsigned_get(url, content, timeout=timeout)
        return _conclude(
            bucket, public=public, status_code=status_code, is_probe=is_probe
        )
    except (StorageError, OSError, httpx.HTTPError) as exc:
        unused = (
            optional and not stored and getattr(exc, "s3_code", None) in _UNUSED_CODES
        )
        return BucketVisibilityReport(
            bucket=bucket,
            public=public,
            outcome=(
                BucketVisibilityOutcomeEnum.UNUSED
                if unused
                else BucketVisibilityOutcomeEnum.UNVERIFIED
            ),
            detail=(
                f"{'the unsigned GET' if stored else 'writing the probe object'} "
                f"failed with {_error_name(exc)}"
            ),
        )
    finally:
        try:
            await client.remove_object(key, bucket=bucket)
        except (StorageError, OSError) as exc:
            if stored:
                logger.warning(
                    "Visibility probe object %r was left in bucket %r: %s",
                    key,
                    bucket,
                    _error_name(exc),
                )


async def verify_bucket_visibility(
    client: ObjectStorageClient,
    buckets: Collection[str] | None = None,
    *,
    public_buckets: Collection[str] | None = None,
    optional_buckets: Collection[str] = (),
    timeout: float = DEFAULT_VISIBILITY_TIMEOUT,
) -> list[BucketVisibilityReport]:
    """Probe buckets for anonymous reads and compare with what is declared.

    Each bucket gets a small object under :data:`VISIBILITY_PROBE_PREFIX`,
    fetched without a signature and then deleted. The credential needs write
    and delete on that prefix. Failures become ``UNVERIFIED`` reports, so one
    unreachable bucket does not hide the others.

    Args:
        client (ObjectStorageClient): The storage client.
        buckets (Collection[str] | None): Buckets to probe. ``None`` probes
            the default bucket, the ones with a credential of their own and
            the public ones.
        public_buckets (Collection[str] | None): Buckets expected to allow
            anonymous reads; every other one must deny them. ``None`` uses
            the client's own ``public_buckets``.
        optional_buckets (Collection[str]): Buckets that may not exist. One
            the probe cannot write to, because it is missing or the credential
            has no access to it, is reported as ``UNUSED`` instead of
            ``UNVERIFIED``. Names outside ``buckets`` are ignored.
        timeout (float): Seconds each network step of the GET may take.

    Returns:
        list[BucketVisibilityReport]: One report per bucket, in order. Empty
        for a client built with ``enabled=False`` and for the local backend,
        whose router only serves signed links.
    """
    if not getattr(client, "enabled", True) or isinstance(
        client, CommonLocalObjectStorageClient
    ):
        return []
    expected: Collection[str] = (
        getattr(client, "public_buckets", ())
        if public_buckets is None
        else public_buckets
    )
    targets = declared_buckets(client) if buckets is None else dict.fromkeys(buckets)
    return list(
        await asyncio.gather(
            *(
                _probe_bucket(
                    client,
                    bucket,
                    public=bucket in expected,
                    optional=bucket in optional_buckets,
                    timeout=timeout,
                )
                for bucket in targets
            )
        )
    )


def make_bucket_visibility_check(
    client: ObjectStorageClient,
    buckets: Collection[str] | None = None,
    *,
    public_buckets: Collection[str] | None = None,
    optional_buckets: Collection[str] = (),
    interval: float = DEFAULT_VISIBILITY_INTERVAL,
    timeout: float = DEFAULT_VISIBILITY_TIMEOUT,
) -> Callable[[], Awaitable[bool]]:
    """Build a readiness check that fails while a private bucket is exposed.

    Pass it in ``make_health_router(checks={"storage_visibility": ...})``.
    Every problem is logged at ``ERROR``, but only an exposed private bucket
    fails the check: taking the service out of rotation does not fix a
    public bucket that denies reads, nor a store that did not answer.

    Args:
        client (ObjectStorageClient): The storage client.
        buckets (Collection[str] | None): Buckets to probe, as in
            :func:`verify_bucket_visibility`. ``None`` knows only the buckets
            of the client; pass ``**settings.visibility_kwargs()`` to probe
            the ones the startup check does.
        public_buckets (Collection[str] | None): As in
            :func:`verify_bucket_visibility`.
        optional_buckets (Collection[str]): As in
            :func:`verify_bucket_visibility`.
        interval (float): Seconds an answer is reused, so a readiness route
            polled every few seconds does not write an object each time.
        timeout (float): Seconds each network step of the GET may take.

    Returns:
        Callable[[], Awaitable[bool]]: The check.
    """
    lock = asyncio.Lock()
    healthy = True
    expires_at = 0.0

    async def check() -> bool:
        """Probe when the last answer expired, else repeat it.

        Returns:
            bool: ``False`` while a private bucket serves anonymous reads.
        """
        nonlocal healthy, expires_at
        async with lock:
            if time.monotonic() >= expires_at:
                reports = await verify_bucket_visibility(
                    client,
                    buckets,
                    public_buckets=public_buckets,
                    optional_buckets=optional_buckets,
                    timeout=timeout,
                )
                log_visibility_problems(reports)
                healthy = not exposed_buckets(reports)
                expires_at = time.monotonic() + interval
            return healthy

    return check


def exposed_buckets(
    reports: Collection[BucketVisibilityReport],
) -> list[BucketVisibilityReport]:
    """Keep the reports of private buckets that served an anonymous read.

    Args:
        reports (Collection[BucketVisibilityReport]): The reports.

    Returns:
        list[BucketVisibilityReport]: The ``EXPOSED`` ones.
    """
    return [
        report
        for report in reports
        if report.outcome is BucketVisibilityOutcomeEnum.EXPOSED
    ]


def log_visibility_problems(reports: Collection[BucketVisibilityReport]) -> None:
    """Log at ``ERROR`` every bucket that does not answer as declared.

    Args:
        reports (Collection[BucketVisibilityReport]): The reports.
    """
    for report in reports:
        if not report.ok:
            logger.error("Storage visibility: %s", report)


__all__: list[str] = [
    "DEFAULT_VISIBILITY_INTERVAL",
    "DEFAULT_VISIBILITY_TIMEOUT",
    "VISIBILITY_PROBE_PREFIX",
    "BucketVisibilityOutcomeEnum",
    "BucketVisibilityReport",
    "StorageVisibilityError",
    "declared_buckets",
    "exposed_buckets",
    "log_visibility_problems",
    "make_bucket_visibility_check",
    "verify_bucket_visibility",
]
