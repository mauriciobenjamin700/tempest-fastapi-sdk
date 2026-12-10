"""Tests for tempest_fastapi_sdk.utils.password.

Two halves. :class:`TestPasswordUtils` covers the bcrypt wrapper.
Everything below covers :func:`generate_password`, whose whole reason
to exist is that the obvious implementation — draw from one flat
alphabet, hope the character classes land — fails a quarter of the time
under ``AUTH_PASSWORD_REQUIRE_COMPLEXITY``. That failure is
intermittent, happens inside an OAuth callback, and is about a password
the user never typed, so it has to be caught here rather than in
production.

Every generator assertion runs the value through the **real**
``UserAuthService._enforce_password_policy``, not a re-implementation
of it, so a future policy change the generator cannot satisfy fails
here.
"""

from __future__ import annotations

import secrets

import bcrypt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.exceptions import PasswordTooLongException, ValidationException
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import PasswordUtils, generate_password
from tempest_fastapi_sdk.utils.password import DEFAULT_GENERATED_PASSWORD_LENGTH


class TestPasswordUtils:
    """Behavior of the bcrypt-backed :class:`PasswordUtils` helper."""

    def test_hash_returns_string(self) -> None:
        """Return a hashed string distinct from the plaintext input."""
        utils = PasswordUtils(rounds=4)
        result = utils.hash("hunter2")
        assert isinstance(result, str)
        assert result != "hunter2"

    def test_hash_is_non_deterministic(self) -> None:
        """Generate a fresh salt on every :meth:`PasswordUtils.hash` call."""
        utils = PasswordUtils(rounds=4)
        a = utils.hash("hunter2")
        b = utils.hash("hunter2")
        assert a != b

    def test_verify_accepts_correct_password(self) -> None:
        """Return ``True`` when the plaintext matches the stored hash."""
        utils = PasswordUtils(rounds=4)
        hashed = utils.hash("hunter2")
        assert utils.verify("hunter2", hashed) is True

    def test_verify_rejects_wrong_password(self) -> None:
        """Return ``False`` when the plaintext does not match."""
        utils = PasswordUtils(rounds=4)
        hashed = utils.hash("hunter2")
        assert utils.verify("wrong", hashed) is False

    def test_verify_handles_malformed_hash(self) -> None:
        """Return ``False`` rather than raising on garbage hash input."""
        utils = PasswordUtils(rounds=4)
        assert utils.verify("plain", "not-a-bcrypt-hash") is False

    def test_rounds_is_exposed(self) -> None:
        """Expose the configured cost factor on :attr:`PasswordUtils.rounds`."""
        utils = PasswordUtils(rounds=6)
        assert utils.rounds == 6

    def test_truncate_legacy_bcrypt_attribute_is_exposed(self) -> None:
        """Default ``truncate_legacy_bcrypt`` to ``True`` and honor overrides."""
        assert PasswordUtils(rounds=4).truncate_legacy_bcrypt is True
        assert (
            PasswordUtils(rounds=4, truncate_legacy_bcrypt=False).truncate_legacy_bcrypt
            is False
        )

    def test_verify_accepts_legacy_hash_for_password_over_72_bytes(self) -> None:
        """Verify an 80-byte password against a legacy 72-byte-truncated hash.

        Simulates a hash produced by ``passlib`` or ``bcrypt < 5``, which
        silently truncated inputs to 72 UTF-8 bytes before hashing. Under
        ``bcrypt >= 5.0.0``, calling ``bcrypt.checkpw`` directly with the
        80-byte password raises ``ValueError``; :meth:`PasswordUtils.verify`
        truncates to 72 bytes by default so legacy accounts still log in.
        """
        utils = PasswordUtils(rounds=4)
        long_password = "a" * 72 + "EXTRA123"
        assert len(long_password.encode("utf-8")) == 80
        legacy_hash = bcrypt.hashpw(
            long_password.encode("utf-8")[:72],
            bcrypt.gensalt(rounds=4),
        ).decode("utf-8")

        with pytest.raises(ValueError, match="72 bytes"):
            bcrypt.checkpw(long_password.encode("utf-8"), legacy_hash.encode("utf-8"))

        assert utils.verify(long_password, legacy_hash) is True

    def test_verify_rejects_wrong_password_over_72_bytes(self) -> None:
        """Reject an 80-byte password whose first 72 bytes do not match."""
        utils = PasswordUtils(rounds=4)
        long_password = "a" * 72 + "EXTRA123"
        wrong_long_password = "b" + "a" * 71 + "EXTRA123"
        legacy_hash = bcrypt.hashpw(
            long_password.encode("utf-8")[:72],
            bcrypt.gensalt(rounds=4),
        ).decode("utf-8")

        assert utils.verify(wrong_long_password, legacy_hash) is False

    def test_verify_truncates_utf8_multibyte_at_byte_boundary(self) -> None:
        """Truncate in UTF-8 bytes so mid-character cuts match ``bcrypt < 5``.

        Measured on ``bcrypt 4.3.0``, ``hashpw`` truncated the raw UTF-8 byte
        sequence at byte 72 even when byte 72 fell inside a multibyte
        character. Truncating ``plain.encode("utf-8")[:72]`` reproduces that
        exact prefix without raising a decode error.
        """
        utils = PasswordUtils(rounds=4)
        multibyte_password = "a" * 71 + "é" + "tail"
        raw_bytes = multibyte_password.encode("utf-8")
        assert len(raw_bytes) == 77
        legacy_hash = bcrypt.hashpw(
            raw_bytes[:72],
            bcrypt.gensalt(rounds=4),
        ).decode("utf-8")

        assert utils.verify(multibyte_password, legacy_hash) is True
        assert utils.verify("b" + multibyte_password[1:], legacy_hash) is False

    def test_verify_rejects_over_72_bytes_when_legacy_truncation_disabled(
        self,
    ) -> None:
        """Return ``False`` past 72 bytes when ``truncate_legacy_bcrypt=False``."""
        utils = PasswordUtils(rounds=4, truncate_legacy_bcrypt=False)
        exact_72 = "a" * 72
        long_password = exact_72 + "EXTRA123"
        hashed = utils.hash(exact_72)

        assert utils.verify(exact_72, hashed) is True
        assert utils.verify(long_password, hashed) is False

    def test_hash_still_rejects_password_over_72_bytes(self) -> None:
        """Keep refusing inputs over 72 UTF-8 bytes when creating new hashes.

        The refusal is the 422 ``PasswordTooLongException`` (#967), which
        still subclasses ``ValueError`` so an ``except ValueError`` written
        against the old bcrypt error keeps catching it.
        """
        utils = PasswordUtils(rounds=4, truncate_legacy_bcrypt=True)
        with pytest.raises(PasswordTooLongException) as info:
            utils.hash("a" * 80)
        assert isinstance(info.value, ValueError)
        assert isinstance(info.value, ValidationException)
        assert info.value.status_code == 422
        assert info.value.message_key == "PASSWORD_TOO_LONG"
        assert info.value.details == {"max_bytes": 72, "length_bytes": 80}

    def test_hash_measures_the_limit_in_bytes(self) -> None:
        """36 two-byte letters hash; 37 of them are 74 bytes and refuse."""
        utils = PasswordUtils(rounds=4)
        assert utils.verify("é" * 36, utils.hash("é" * 36))
        with pytest.raises(PasswordTooLongException) as info:
            utils.hash("é" * 37)
        assert info.value.details == {"max_bytes": 72, "length_bytes": 74}

    def test_hash_over_72_bytes_is_a_422_not_a_500(self) -> None:
        """Under the SDK handlers the refusal answers like ``UserAuthService``.

        Before #967 bcrypt's ``ValueError`` escaped ``hash`` and the route
        answered 500 for user input.
        """
        app = FastAPI()
        register_exception_handlers(app)

        @app.post("/hash")
        async def do_hash() -> dict[str, str]:
            return {"hash": PasswordUtils(rounds=4).hash("a" * 73)}

        response = TestClient(app, raise_server_exceptions=False).post("/hash")
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "VALIDATION_ERROR"
        assert body["details"] == {"max_bytes": 72, "length_bytes": 73}

    def test_dummy_verify_fails_at_the_instance_cost(self) -> None:
        """Spend one bcrypt check against a cached throwaway hash."""
        utils = PasswordUtils(rounds=5)
        assert utils.dummy_verify("hunter2") is False
        first = utils._dummy_hash
        assert first is not None
        assert first.startswith("$2b$05$")
        assert utils.dummy_verify("hunter2") is False
        assert utils._dummy_hash == first

    def test_dummy_verify_handles_password_over_72_bytes(self) -> None:
        """Return ``False`` cleanly when ``dummy_verify`` receives >72 bytes."""
        utils = PasswordUtils(rounds=4)
        assert utils.dummy_verify("a" * 80) is False


class _PolicyUser(BaseUserModel):
    __tablename__ = "password_policy_users"


_PolicyUserToken = make_user_token_model(
    user_table="password_policy_users",
    tablename="password_policy_user_tokens",
    class_name="_PolicyUserToken",
)

SAMPLES: int = 500
"""Draws per policy combination.

Enough that a generator failing even 1% of the time is caught with
probability above 99%, and small enough that the whole module stays
under a second.
"""


def _service(**overrides: object) -> UserAuthService:
    """Build a service carrying the policy under test.

    Args:
        **overrides (object): ``AuthSettings`` field overrides.

    Returns:
        UserAuthService: A service whose ``_enforce_password_policy``
        applies exactly the requested policy.
    """
    return UserAuthService(
        user_model=_PolicyUser,
        token_model=_PolicyUserToken,  # type: ignore[arg-type]
        auth_settings=AuthSettings(_env_file=None, **overrides),  # type: ignore[arg-type]
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),  # type: ignore[arg-type]
    )


class TestGeneratedPasswordsSatisfyTheRealPolicy:
    """The generator's output is accepted by the policy that produced it."""

    @pytest.mark.parametrize("complexity", [True, False])
    @pytest.mark.parametrize("min_length", [1, 8, 12, 20, 64, 72])
    def test_every_draw_is_accepted(self, complexity: bool, min_length: int) -> None:
        service = _service(
            AUTH_PASSWORD_REQUIRE_COMPLEXITY=complexity,
            AUTH_PASSWORD_MIN_LENGTH=min_length,
        )
        for _ in range(SAMPLES):
            password = generate_password(
                min_length=min_length,
                max_bytes=72,
                require_complexity=complexity,
            )
            service._enforce_password_policy(password)

    def test_length_respects_both_bounds(self) -> None:
        password = generate_password(min_length=40, max_bytes=48)
        assert 40 <= len(password) <= 48

    def test_defaults_to_the_declared_length(self) -> None:
        assert len(generate_password()) == DEFAULT_GENERATED_PASSWORD_LENGTH

    def test_ascii_only_so_length_equals_byte_count(self) -> None:
        for _ in range(SAMPLES):
            password = generate_password()
            assert len(password.encode("utf-8")) == len(password)

    def test_draws_differ(self) -> None:
        drawn = {generate_password() for _ in range(SAMPLES)}
        assert len(drawn) == SAMPLES

    def test_unsatisfiable_policy_is_refused_loudly(self) -> None:
        with pytest.raises(ValueError, match="unsatisfiable"):
            generate_password(min_length=32, max_bytes=16)


class TestTheDefectThisGuardExistsFor:
    """A flat-alphabet generator fails the same policy, often."""

    def test_token_urlsafe_is_rejected_by_the_complexity_policy(self) -> None:
        """``secrets.token_urlsafe`` is not a compliant password source.

        Measured at 200 000 draws, ``token_urlsafe(32)`` was rejected
        26.54% of the time. This asserts only that *some* draw in a
        much smaller sample is rejected, because the point is the
        failure mode, not the rate: a generator that is usually fine is
        the defect.
        """
        service = _service(AUTH_PASSWORD_REQUIRE_COMPLEXITY=True)
        rejected = 0
        for _ in range(SAMPLES):
            try:
                service._enforce_password_policy(secrets.token_urlsafe(32))
            except ValidationException:
                rejected += 1
        assert rejected > 0

    def test_token_hex_never_satisfies_the_complexity_policy(self) -> None:
        """``token_hex`` has no uppercase and no special character."""
        service = _service(AUTH_PASSWORD_REQUIRE_COMPLEXITY=True)
        for _ in range(50):
            with pytest.raises(ValidationException):
                service._enforce_password_policy(secrets.token_hex(32))
