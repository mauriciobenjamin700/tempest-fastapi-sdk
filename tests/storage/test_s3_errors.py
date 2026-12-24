"""``AsyncS3Client`` never lets a ``minio``/``urllib3`` error escape (#852).

Before #852 every method let ``minio.error.S3Error`` through, so a rejected
credential on ``put_object`` reached the app as an ``Unhandled exception``
``500`` and each service imported ``minio`` to catch it. These tests drive
every public method against a ``Minio`` stand-in that raises on any call, pin
the S3-code-to-status table, and check the HTTP envelope a route answers.

The same table was measured against a real MinIO server (``pgsty/minio``,
2026-12-07): ``InvalidAccessKeyId`` on ``put_object`` and
``SignatureDoesNotMatch`` on ``get_object_bytes`` gave ``502``; ``NoSuchKey`` on
``get_object_bytes``/``stat_object``/``stream_object`` gave ``404``;
``NoSuchBucket`` on ``put_object``/``get_object_bytes`` gave ``502``; an
endpoint that does not answer gave ``503`` with ``MaxRetryError`` as the cause.
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from typing import NoReturn

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from minio.error import InvalidResponseError, S3Error, ServerError
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.admin.storage import _is_missing
from tempest_fastapi_sdk.exceptions import (
    StorageException,
    StorageObjectNotFoundException,
    StorageUnavailableException,
)
from tempest_fastapi_sdk.storage import AsyncS3Client, PutObjectItem
from tempest_fastapi_sdk.storage._errors import translate_storage_error

BUCKET: str = "secret-bucket-name"
KEY: str = "users/42/avatar.png"
ENDPOINT: str = "minio.internal.example:9000"


def s3_error(code: str) -> S3Error:
    """Build the ``S3Error`` the ``minio`` client raises for ``code``.

    Args:
        code (str): The S3 error code.

    Returns:
        S3Error: An error naming the bucket, the key and a request id, as
        the real one does.
    """
    return S3Error(
        None,  # type: ignore[arg-type]
        code,
        f"{code} message from the store",
        f"/{BUCKET}/{KEY}",
        "REQ-123",
        "HOST-456",
        bucket_name=BUCKET,
        object_name=KEY,
    )


class RaisingMinio:
    """A ``Minio`` stand-in whose every method raises the same error."""

    def __init__(self, error: Exception) -> None:
        """Keep the error.

        Args:
            error (Exception): What every call raises.
        """
        self.error: Exception = error

    def __getattr__(self, name: str) -> Callable[..., NoReturn]:
        """Return a callable that raises :attr:`error`.

        Args:
            name (str): The attribute asked for.

        Returns:
            Callable[..., NoReturn]: The raising callable.
        """

        def _raise(*args: object, **kwargs: object) -> NoReturn:
            raise self.error

        return _raise


def client_raising(error: Exception, monkeypatch: pytest.MonkeyPatch) -> AsyncS3Client:
    """Build a client whose ``Minio`` raises ``error`` on every call.

    Args:
        error (Exception): The upstream error.
        monkeypatch (pytest.MonkeyPatch): Patches ``minio.Minio``.

    Returns:
        AsyncS3Client: The client under test.
    """
    monkeypatch.setattr("minio.Minio", lambda *args, **kwargs: RaisingMinio(error))
    return AsyncS3Client(
        endpoint=ENDPOINT,
        access_key="ak",
        secret_key="sk",
        default_bucket=BUCKET,
        accel_redirect=True,
    )


Call = Callable[[AsyncS3Client, Path], Awaitable[object]]


async def _stream(client: AsyncS3Client, tmp: Path) -> object:
    """Open a stream, the call that reaches the store.

    Args:
        client (AsyncS3Client): The client.
        tmp (Path): Unused.

    Returns:
        object: The iterator.
    """
    return await client.stream_object(KEY)


async def _fput(client: AsyncS3Client, tmp: Path) -> object:
    """Upload a file that exists.

    Args:
        client (AsyncS3Client): The client.
        tmp (Path): Where the file is written.

    Returns:
        object: The ETag.
    """
    source = tmp / "f.bin"
    source.write_bytes(b"x")
    return await client.fput_object(KEY, source)


async def _one_chunk() -> AsyncIterator[bytes]:
    """Stream one byte.

    Yields:
        bytes: The payload.
    """
    yield b"x"


CALLS: dict[str, Call] = {
    "accel_redirect_response": lambda c, t: c.accel_redirect_response(KEY),
    "bucket_exists": lambda c, t: c.bucket_exists(),
    "copy_object": lambda c, t: c.copy_object(KEY, "other.png"),
    "download_response": lambda c, t: c.download_response(KEY),
    "ensure_bucket": lambda c, t: c.ensure_bucket(),
    "fget_object": lambda c, t: c.fget_object(KEY, t / "out.bin"),
    "fput_object": _fput,
    "get_object_bytes": lambda c, t: c.get_object_bytes(KEY),
    "get_objects_bytes": lambda c, t: c.get_objects_bytes([KEY]),
    "list_buckets": lambda c, t: c.list_buckets(),
    "list_objects": lambda c, t: c.list_objects("users/"),
    "presigned_get_url": lambda c, t: c.presigned_get_url(KEY),
    "presigned_get_urls": lambda c, t: c.presigned_get_urls([KEY]),
    "presigned_post_policy": lambda c, t: c.presigned_post_policy(
        KEY, max_bytes=10, expires=timedelta(minutes=5)
    ),
    "presigned_put_url": lambda c, t: c.presigned_put_url(KEY),
    "put_object": lambda c, t: c.put_object(KEY, b"x"),
    "put_objects": lambda c, t: c.put_objects([PutObjectItem(key=KEY, data=b"x")]),
    "remove_bucket": lambda c, t: c.remove_bucket(),
    "remove_object": lambda c, t: c.remove_object(KEY),
    "remove_objects": lambda c, t: c.remove_objects([KEY]),
    "serve_object": lambda c, t: c.serve_object(KEY),
    "stat_object": lambda c, t: c.stat_object(KEY),
    "stream_object": _stream,
    "write_stream": lambda c, t: c.write_stream(KEY, _one_chunk()),
}
"""One call per public coroutine of :class:`AsyncS3Client`."""


class TestEveryMethodTranslates:
    def test_the_table_lists_every_public_coroutine(self) -> None:
        """Cenário: um método público novo no client.

        Esperado: ele precisa entrar em ``CALLS`` — senão o teste abaixo
        não o exercita e um ``S3Error`` dele voltaria a vazar.
        """
        public = {
            name
            for name, member in inspect.getmembers(AsyncS3Client)
            if not name.startswith("_") and inspect.iscoroutinefunction(member)
        }
        assert public == set(CALLS)

    @pytest.mark.parametrize("name", sorted(CALLS))
    async def test_a_rejected_credential_is_a_502(
        self, name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Cenário: a chave de acesso não existe no store (o log do #852).

        Esperado: ``StorageException`` (502) com ``s3_code`` e o
        ``S3Error`` original como ``__cause__``, em todo método.
        """
        upstream = s3_error("InvalidAccessKeyId")
        client = client_raising(upstream, monkeypatch)
        with pytest.raises(StorageException) as caught:
            await CALLS[name](client, tmp_path)
        assert type(caught.value) is StorageException
        assert caught.value.status_code == 502
        assert caught.value.s3_code == "InvalidAccessKeyId"
        assert caught.value.__cause__ is upstream

    @pytest.mark.parametrize("name", sorted(CALLS))
    async def test_an_unreachable_store_is_a_503(
        self, name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Cenário: o ``urllib3`` desiste de conectar depois dos retries.

        Esperado: ``StorageUnavailableException`` (503), sem ``s3_code``.
        """
        upstream = MaxRetryError(None, "/", reason=None)  # type: ignore[arg-type]
        client = client_raising(upstream, monkeypatch)
        with pytest.raises(StorageUnavailableException) as caught:
            await CALLS[name](client, tmp_path)
        assert caught.value.status_code == 503
        assert caught.value.s3_code is None
        assert caught.value.__cause__ is upstream

    async def test_a_read_that_breaks_mid_stream_is_translated(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cenário: a conexão cai no meio do ``stream_object``.

        Esperado: o chunk que falha levanta ``StorageUnavailableException``
        durante a iteração, e a conexão ainda é liberada.
        """

        class BrokenBody:
            released: bool = False

            def read(self, amount: int) -> bytes:
                raise ProtocolError("Connection broken")

            def close(self) -> None:
                return None

            def release_conn(self) -> None:
                BrokenBody.released = True

        class StreamingMinio:
            def get_object(self, *args: object, **kwargs: object) -> BrokenBody:
                return BrokenBody()

        monkeypatch.setattr("minio.Minio", lambda *args, **kwargs: StreamingMinio())
        client = AsyncS3Client(endpoint=ENDPOINT, access_key="ak", secret_key="sk")
        stream = await client.stream_object(KEY)
        with pytest.raises(StorageUnavailableException):
            async for _ in stream:
                pass
        assert BrokenBody.released is True


class TestTranslationTable:
    @pytest.mark.parametrize(
        ("code", "expected", "status"),
        [
            ("InvalidAccessKeyId", StorageException, 502),
            ("SignatureDoesNotMatch", StorageException, 502),
            ("AccessDenied", StorageException, 502),
            ("NoSuchBucket", StorageException, 502),
            ("EntityTooLarge", StorageException, 502),
            ("NoSuchKey", StorageObjectNotFoundException, 404),
            ("NoSuchObject", StorageObjectNotFoundException, 404),
            ("NoSuchVersion", StorageObjectNotFoundException, 404),
            ("ServiceUnavailable", StorageUnavailableException, 503),
            ("SlowDown", StorageUnavailableException, 503),
            ("InternalError", StorageUnavailableException, 503),
            ("RequestTimeout", StorageUnavailableException, 503),
            ("XMinioServerNotInitialized", StorageUnavailableException, 503),
        ],
    )
    def test_s3_codes(
        self, code: str, expected: type[StorageException], status: int
    ) -> None:
        """Cenário: cada código S3 que o mapeamento decide.

        Esperado: a classe e o status documentados, com o código guardado.
        """
        translated = translate_storage_error(s3_error(code))
        assert type(translated) is expected
        assert translated.status_code == status
        assert translated.s3_code == code

    @pytest.mark.parametrize(
        ("error", "status"),
        [
            (ServerError("server failed with HTTP status code 503", 503), 503),
            (ServerError("server failed with HTTP status code 304", 304), 502),
            (InvalidResponseError(502, "text/html", "<html>Bad Gateway</html>"), 503),
            (InvalidResponseError(504, "text/html", None), 503),
            (InvalidResponseError(403, "text/html", "<html>Forbidden</html>"), 502),
            (NewConnectionError(None, "Connection refused"), 503),  # type: ignore[arg-type]
            (ProtocolError("Connection aborted"), 503),
        ],
    )
    def test_answers_that_are_not_s3_documents(
        self, error: Exception, status: int
    ) -> None:
        """Cenário: proxy na frente do store, ou falha de transporte.

        Esperado: 503 quando dá para tentar de novo, 502 no resto.
        """
        translated = translate_storage_error(error)
        assert translated is not None
        assert translated.status_code == status
        assert translated.s3_code is None

    @pytest.mark.parametrize(
        "error",
        [
            ValueError("offset must be zero or positive"),
            StorageException(),
            KeyError("x"),
        ],
    )
    def test_other_errors_pass_through(self, error: Exception) -> None:
        """Cenário: erro nosso, ou já traduzido.

        Esperado: nada a traduzir — ``run_s3`` relança o original.
        """
        assert translate_storage_error(error) is None

    async def test_our_value_errors_are_not_wrapped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cenário: argumento inválido, recusado antes de falar com o store.

        Esperado: o ``ValueError`` de sempre.
        """
        client = client_raising(s3_error("NoSuchKey"), monkeypatch)
        with pytest.raises(ValueError, match="offset"):
            await client.stream_object(KEY, offset=-1)


class TestNotFoundIsAFileNotFoundError:
    async def test_except_file_not_found_still_catches_a_missing_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cenário: código escrito contra o store local/fake
        (``except FileNotFoundError``) roda contra o MinIO.

        Esperado: a chave ausente cai no mesmo ``except``.
        """
        client = client_raising(s3_error("NoSuchKey"), monkeypatch)
        with pytest.raises(FileNotFoundError) as caught:
            await client.get_object_bytes(KEY)
        assert isinstance(caught.value, StorageObjectNotFoundException)
        assert caught.value.status_code == 404

    def test_the_admin_browser_still_reads_a_missing_bucket_as_missing(self) -> None:
        """Cenário: o navegador de storage do admin recebe o erro traduzido.

        Esperado: ``NoSuchKey`` e ``NoSuchBucket`` contam como "não existe"
        pelo ``s3_code``; credencial recusada não.
        """
        assert _is_missing(StorageObjectNotFoundException(s3_code="NoSuchKey"))
        assert _is_missing(StorageException(s3_code="NoSuchBucket"))
        assert not _is_missing(StorageException(s3_code="InvalidAccessKeyId"))


class TestTheHttpAnswer:
    @pytest.mark.parametrize(
        ("error", "status", "code"),
        [
            (s3_error("InvalidAccessKeyId"), 502, "STORAGE_ERROR"),
            (s3_error("NoSuchBucket"), 502, "STORAGE_ERROR"),
            (s3_error("NoSuchKey"), 404, "STORAGE_OBJECT_NOT_FOUND"),
            (MaxRetryError(None, "/", reason=None), 503, "STORAGE_UNAVAILABLE"),  # type: ignore[arg-type]
        ],
    )
    def test_the_route_answers_a_clean_envelope(
        self,
        error: Exception,
        status: int,
        code: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Cenário: a rota de upload do #852, sem ``except`` nenhum.

        Esperado: o status do mapeamento e um envelope sem bucket, chave,
        endpoint, request id nem mensagem do S3.
        """
        client = client_raising(error, monkeypatch)
        app = FastAPI()
        register_exception_handlers(app)

        @app.put("/api/users/image")
        async def upload() -> dict[str, str]:
            return {"etag": await client.put_object(KEY, BytesIO(b"x"), length=1)}

        with TestClient(app) as http:
            response = http.put("/api/users/image")

        assert response.status_code == status
        body = response.json()
        assert body["code"] == code
        assert body["details"] == {}
        for leak in (BUCKET, KEY, ENDPOINT, "REQ-123", "message from the store", "S3"):
            assert leak not in response.text
