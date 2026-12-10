"""Input handling of ``TOTPHelper`` and ``verify_opaque_token``."""

from __future__ import annotations

import base64

import pytest

from tempest_fastapi_sdk.utils import TOTPHelper, verify_opaque_token

pytest.importorskip("pyotp")


class TestNonAsciiInput:
    """A non-ASCII code or hash is refused, not a ``TypeError`` (#984)."""

    @pytest.mark.parametrize(
        "code", ["١٢٣٤٥٦", "12345²", "\uff11\uff12\uff13\uff14\uff15\uff16"]
    )
    def test_non_ascii_digits_are_refused(self, code: str) -> None:
        helper = TOTPHelper(issuer="X")
        secret = helper.generate_secret()
        assert code.isdigit()
        assert helper.verify(secret, code) is False
        assert helper.matching_step(secret, code) is None

    def test_ascii_code_still_verifies(self) -> None:
        import pyotp

        helper = TOTPHelper(issuer="X")
        secret = helper.generate_secret()
        assert helper.verify(secret, pyotp.TOTP(secret).now()) is True

    def test_non_ascii_opaque_hash_is_refused(self) -> None:
        assert verify_opaque_token("abc", "é" * 64) is False


class TestGenerateSecret:
    """The secret is the size the docstring says (#986)."""

    def test_secret_is_32_chars_160_bits(self) -> None:
        secret = TOTPHelper(issuer="X").generate_secret()
        assert len(secret) == 32
        assert len(base64.b32decode(secret)) * 8 == 160

    def test_docstring_states_the_measured_size(self) -> None:
        doc = TOTPHelper.generate_secret.__doc__ or ""
        assert "32 characters, 160 bits" in doc
        assert "16 chars" not in doc
