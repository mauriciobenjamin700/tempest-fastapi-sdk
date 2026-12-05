"""Input handling of ``TOTPHelper`` and ``verify_opaque_token``."""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk import TOTPHelper, verify_opaque_token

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

