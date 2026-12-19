"""The provisioning QR helpers name the SDK's ``[mfa]`` extra when ``segno`` is missing.

The drawing itself is tested in ``tempest-common``
(``tests/security/test_totp_qr.py``), whose objects the SDK re-exports since
#1104. What stays here proves that a consumer of ``tempest-fastapi-sdk`` still
reads the extra it installs in the ``ImportError``.
"""

from __future__ import annotations

import sys

import pytest

from tempest_fastapi_sdk.utils import (
    provisioning_qr_data_uri,
    provisioning_qr_terminal,
)

URI: str = (
    "otpauth://totp/Tempest:ana%40example.com"
    "?secret=5XSTSGJNLYDCI7I2MDN5XMV477Q5J47Y&issuer=Tempest"
)
"""A 95-character URI, the shape ``TOTPHelper`` emits for a 32-char secret."""


class TestTerminal:
    def test_missing_segno_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "segno", None)

        with pytest.raises(ImportError, match=r"\[mfa\]"):
            provisioning_qr_terminal(URI)


class TestDataUri:
    def test_missing_segno_raises_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "segno", None)

        with pytest.raises(ImportError, match=r"\[mfa\]"):
            provisioning_qr_data_uri(URI)
