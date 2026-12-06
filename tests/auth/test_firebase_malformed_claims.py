"""A correctly signed Firebase ID token with non-numeric time claims.

Nothing on the verification path is patched except where Google's signing
certificates come from: the token is signed with a local RSA key, and
``google.oauth2.id_token._fetch_certs`` returns that key's public half,
so ``firebase_admin`` and ``google-auth`` verify the signature for real.
With a valid signature, an ``exp`` or ``iat`` that is not a number makes
``google.auth.jwt`` raise ``TypeError`` while comparing it with the
clock; the SDK must answer that as an invalid token (``401``, or
anonymous on the soft dependency), never as a ``500``.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.api.handlers import register_exception_handlers
from tempest_fastapi_sdk.auth import (
    FirebaseAuth,
    FirebaseIdentity,
    FirebaseTokenInvalidError,
)

firebase_admin = pytest.importorskip(
    "firebase_admin", reason="needs the optional [firebase] extra"
)
google_id_token = pytest.importorskip("google.oauth2.id_token")
google_crypt = pytest.importorskip("google.auth.crypt")
google_jwt = pytest.importorskip("google.auth.jwt")

PROJECT_ID: str = "tempest-test"
KEY_ID: str = "local-key"


@pytest.fixture(scope="module")
def key_pair() -> tuple[str, str]:
    """Generate the RSA key that signs the tokens.

    Returns:
        tuple[str, str]: The PKCS#8 private key and the public key, both PEM.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )
    return private_pem, public_pem


@pytest.fixture
def auth(
    key_pair: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Iterator[FirebaseAuth]:
    """Build an authenticator whose certificate source is the local key.

    Args:
        key_pair (tuple[str, str]): The signing key pair.
        tmp_path (Path): Where the service-account file is written.
        monkeypatch (pytest.MonkeyPatch): Replaces the certificate fetch.
        request (pytest.FixtureRequest): Names this test's Firebase app.

    Yields:
        FirebaseAuth: The authenticator under test.
    """
    private_pem, public_pem = key_pair
    service_account = tmp_path / "service-account.json"
    service_account.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": PROJECT_ID,
                "private_key_id": KEY_ID,
                "private_key": private_pem,
                "client_email": f"svc@{PROJECT_ID}.iam.gserviceaccount.com",
                "client_id": "1",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        )
    )

    def fetch_certs(request: object, certs_url: str) -> dict[str, str]:
        """Serve the local public key in place of Google's certificates.

        Args:
            request (object): The transport ``google-auth`` would use.
            certs_url (str): The certificate URL it would fetch.

        Returns:
            dict[str, str]: The key id mapped to the public key PEM.
        """
        return {KEY_ID: public_pem}

    monkeypatch.setattr(google_id_token, "_fetch_certs", fetch_certs)
    app_name = f"tempest-malformed-{request.node.name}"
    yield FirebaseAuth(credentials_path=service_account, app_name=app_name)
    with contextlib.suppress(ValueError):
        firebase_admin.delete_app(firebase_admin.get_app(app_name))


def _sign(private_pem: str, **overrides: object) -> str:
    """Sign an ID token for :data:`PROJECT_ID` with some claims replaced.

    Args:
        private_pem (str): The signing key.
        **overrides (object): Claims to replace in the valid payload.

    Returns:
        str: The signed JWT.
    """
    now = int(time.time())
    payload: dict[str, Any] = {
        "aud": PROJECT_ID,
        "iss": f"https://securetoken.google.com/{PROJECT_ID}",
        "sub": "uid-123",
        "iat": now,
        "exp": now + 600,
        "auth_time": now,
        **overrides,
    }
    signer = google_crypt.RSASigner.from_string(private_pem, key_id=KEY_ID)
    token: bytes = google_jwt.encode(signer, payload)
    return token.decode()


async def test_well_formed_token_verifies(
    auth: FirebaseAuth, key_pair: tuple[str, str]
) -> None:
    """Control: the same plumbing accepts a token with numeric claims."""
    identity = await auth.verify(_sign(key_pair[0]))

    assert identity.uid == "uid-123"


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": "soon"},
        {"iat": "now"},
        {"exp": None},
        {"exp": [1]},
        {"exp": {"at": 1}},
    ],
    ids=["exp-text", "iat-text", "exp-null", "exp-list", "exp-object"],
)
async def test_non_numeric_time_claim_is_an_invalid_token(
    auth: FirebaseAuth, key_pair: tuple[str, str], overrides: dict[str, object]
) -> None:
    """The ``TypeError`` from ``google-auth`` becomes ``FIREBASE_TOKEN_INVALID``."""
    with pytest.raises(FirebaseTokenInvalidError) as error:
        await auth.verify(_sign(key_pair[0], **overrides))

    assert isinstance(error.value.__cause__, TypeError)


def test_routes_answer_401_and_anonymous_not_500(
    auth: FirebaseAuth, key_pair: tuple[str, str]
) -> None:
    """Through FastAPI: strict route is ``401``, soft route is anonymous."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/identity")
    async def identity(
        caller: FirebaseIdentity = Depends(auth.get_identity),
    ) -> dict[str, str]:
        """Echo the verified caller.

        Args:
            caller (FirebaseIdentity): The verified caller.

        Returns:
            dict[str, str]: The caller's uid.
        """
        return {"uid": caller.uid}

    @app.get("/optional")
    async def optional(
        caller: FirebaseIdentity | None = Depends(auth.get_optional_identity),
    ) -> dict[str, str | None]:
        """Echo the caller, or ``None`` when anonymous.

        Args:
            caller (FirebaseIdentity | None): The caller, if any.

        Returns:
            dict[str, str | None]: The caller's uid, or ``None``.
        """
        return {"uid": caller.uid if caller else None}

    client = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": f"Bearer {_sign(key_pair[0], exp='soon')}"}

    strict = client.get("/identity", headers=headers)
    assert strict.status_code == 401
    assert strict.json()["code"] == "FIREBASE_TOKEN_INVALID"

    soft = client.get("/optional", headers=headers)
    assert soft.status_code == 200
    assert soft.json() == {"uid": None}
