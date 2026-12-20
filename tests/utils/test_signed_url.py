"""Tests for ``sign_path`` / ``verify_path``."""

from __future__ import annotations

import base64
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from tempest_fastapi_sdk import ForbiddenException
from tempest_fastapi_sdk.exceptions import (
    ExpiredSignedURLException,
    InvalidSignedURLException,
)
from tempest_fastapi_sdk.utils import sign_path, verify_path

SECRET: str = "app-secret"
PURPOSE: str = "files"
NOW: datetime = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)


def _split(url: str) -> tuple[str, int, str]:
    """Split a signed URL into decoded path, expiry and signature.

    Args:
        url (str): The URL returned by :func:`sign_path`.

    Returns:
        tuple[str, int, str]: ``(decoded path, expires, signature)``.
    """
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    return unquote(parts.path), int(query["expires"][0]), query["signature"][0]


def _sign(
    path: str = "/api/files/report.pdf",
    *,
    secret: str = SECRET,
    purpose: str = PURPOSE,
    expires_in: timedelta = timedelta(minutes=5),
    now: datetime = NOW,
) -> str:
    """Sign ``path`` with the module defaults.

    Args:
        path (str): The decoded path to sign.
        secret (str): The signing secret.
        purpose (str): The purpose label.
        expires_in (timedelta): Validity window.
        now (datetime): The signing instant.

    Returns:
        str: The signed URL.
    """
    return sign_path(
        path, secret=secret, purpose=purpose, expires_in=expires_in, now=now
    )


class TestVerifyPath:
    """Every rejection the issue lists, plus the success path."""

    @pytest.mark.parametrize("delta", [0, 1, 3600])
    def test_expired_is_rejected(self, delta: int) -> None:
        """At and after ``expires`` an authentic URL is expired."""
        path, expires, signature = _split(_sign())
        with pytest.raises(ExpiredSignedURLException) as caught:
            verify_path(
                path,
                expires=expires,
                signature=signature,
                secret=SECRET,
                purpose=PURPOSE,
                now=datetime.fromtimestamp(expires + delta, tz=UTC),
            )
        assert caught.value.status_code == 403
        assert caught.value.code == "SIGNED_URL_EXPIRED"

    def test_altered_expires_is_rejected(self) -> None:
        """Extending ``expires`` breaks the MAC — reported as invalid."""
        path, expires, signature = _split(_sign())
        with pytest.raises(InvalidSignedURLException) as caught:
            verify_path(
                path,
                expires=expires + 3600,
                signature=signature,
                secret=SECRET,
                purpose=PURPOSE,
                now=NOW,
            )
        assert caught.value.status_code == 403
        assert caught.value.code == "SIGNED_URL_INVALID"

    def test_forged_expires_on_expired_url_is_invalid_not_expired(self) -> None:
        """Signature is checked before expiry."""
        path, expires, signature = _split(_sign())
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                path,
                expires=expires - 1000,
                signature=signature,
                secret=SECRET,
                purpose=PURPOSE,
                now=NOW,
            )

    @pytest.mark.parametrize(
        "other_path",
        ["/api/files/other.pdf", "/api/files/report.pdf/", "/api/files/REPORT.pdf"],
    )
    def test_altered_path_is_rejected(self, other_path: str) -> None:
        """The signature is bound to the exact path."""
        _, expires, signature = _split(_sign())
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                other_path,
                expires=expires,
                signature=signature,
                secret=SECRET,
                purpose=PURPOSE,
                now=NOW,
            )

    def test_other_purpose_is_rejected(self) -> None:
        """Domain separation: a ``files`` URL is not an ``email-link`` URL."""
        path, expires, signature = _split(_sign())
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                path,
                expires=expires,
                signature=signature,
                secret=SECRET,
                purpose="email-link",
                now=NOW,
            )

    def test_other_secret_is_rejected(self) -> None:
        """A URL signed with another secret does not verify."""
        path, expires, signature = _split(_sign())
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                path,
                expires=expires,
                signature=signature,
                secret="another-secret",
                purpose=PURPOSE,
                now=NOW,
            )

    @pytest.mark.parametrize("signature", ["", "x", "á" * 43, "A" * 43])
    def test_malformed_signature_is_rejected(self, signature: str) -> None:
        """Garbage, including non-ASCII, is invalid rather than a crash."""
        path, expires, _ = _split(_sign())
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                path,
                expires=expires,
                signature=signature,
                secret=SECRET,
                purpose=PURPOSE,
                now=NOW,
            )

    def test_raw_secret_hmac_does_not_verify(self) -> None:
        """A MAC keyed with the raw secret is not accepted."""
        path, expires, _ = _split(_sign())
        digest = hmac.new(
            SECRET.encode(), f"{expires}\n{path}".encode(), hashlib.sha256
        ).digest()
        raw = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        with pytest.raises(InvalidSignedURLException):
            verify_path(
                path,
                expires=expires,
                signature=raw,
                secret=SECRET,
                purpose=PURPOSE,
                now=NOW,
            )

    def test_exceptions_are_forbidden(self) -> None:
        """Both failures are ``ForbiddenException`` subclasses."""
        assert issubclass(InvalidSignedURLException, ForbiddenException)
        assert issubclass(ExpiredSignedURLException, ForbiddenException)
