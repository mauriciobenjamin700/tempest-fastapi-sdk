"""Local object storage client with FastAPI/Starlette helpers (#1104).

The framework-free implementation lives in
:class:`tempest_common.storage.LocalObjectStorageClient`. This thin subclass
adds only ``download_response``, ``verify_link`` and
``signature_dependency``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from tempest_common.storage.local_client import (
    DEFAULT_LOCAL_MAX_UPLOAD_BYTES as DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
)
from tempest_common.storage.local_client import (
    DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX as DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
)
from tempest_common.storage.local_client import (
    LOCAL_GET_LINK_PARAMS as LOCAL_GET_LINK_PARAMS,
)
from tempest_common.storage.local_client import (
    LOCAL_META_SUFFIX as LOCAL_META_SUFFIX,
)
from tempest_common.storage.local_client import (
    LOCAL_POST_LINK_PARAMS as LOCAL_POST_LINK_PARAMS,
)
from tempest_common.storage.local_client import (
    LOCAL_PRESIGN_MAX_EXPIRES as LOCAL_PRESIGN_MAX_EXPIRES,
)
from tempest_common.storage.local_client import (
    LOCAL_STORAGE_CHUNK_SIZE as LOCAL_STORAGE_CHUNK_SIZE,
)
from tempest_common.storage.local_client import (
    LOCAL_STORAGE_GET_PURPOSE as LOCAL_STORAGE_GET_PURPOSE,
)
from tempest_common.storage.local_client import (
    LOCAL_STORAGE_POST_PURPOSE as LOCAL_STORAGE_POST_PURPOSE,
)
from tempest_common.storage.local_client import (
    LOCAL_STORAGE_PUT_PURPOSE as LOCAL_STORAGE_PUT_PURPOSE,
)
from tempest_common.storage.local_client import (
    LocalObjectNotFoundError as LocalObjectNotFoundError,
)
from tempest_common.storage.local_client import (
    LocalObjectStorageClient as CommonLocalObjectStorageClient,
)
from tempest_common.storage.local_client import (
    bound_purpose as bound_purpose,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import StreamingResponse

register_common_error_classes()


class LocalObjectStorageClient(CommonLocalObjectStorageClient):
    """Local object store with FastAPI/Starlette download and link helpers.

    Inherits all disk I/O, encryption, maintenance and signing operations
    from :class:`tempest_common.storage.LocalObjectStorageClient` and adds
    :meth:`download_response`, :meth:`verify_link` and
    :meth:`signature_dependency`.
    """

    def __init__(
        self,
        base_dir: Path | str,
        *,
        public_url: str,
        signing_secret: str,
        default_bucket: str = "uploads",
        route_prefix: str = DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
        max_upload_bytes: int = DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
        enabled: bool = True,
        encryption_keys: Mapping[str, bytes] | None = None,
        allow_plaintext_read: bool = False,
        public_buckets: Collection[str] = (),
    ) -> None:
        """Create the store and remember which buckets are public.

        Args:
            base_dir (Path | str): Root directory of the store.
            public_url (str): Scheme and host where the app is reached.
            signing_secret (str): Secret used to sign URLs.
            default_bucket (str): Default bucket name.
            route_prefix (str): Sub-path where signed routes are mounted.
            max_upload_bytes (int): Maximum body size for signed uploads.
            enabled (bool): ``False`` skips creating directories and raises
                :class:`IntegrationDisabledError` on every operation.
            encryption_keys (Mapping[str, bytes] | None): Optional AES-256
                key ring for encryption at rest.
            allow_plaintext_read (bool): Whether plaintext objects may be
                read when ``encryption_keys`` is set.
            public_buckets (Collection[str]): Buckets whose files
                :meth:`download_response` serves with
                ``Cross-Origin-Resource-Policy: cross-origin``. It changes
                response headers only, never who may read the bucket.
        """
        super().__init__(
            base_dir,
            public_url=public_url,
            signing_secret=signing_secret,
            default_bucket=default_bucket,
            route_prefix=route_prefix,
            max_upload_bytes=max_upload_bytes,
            enabled=enabled,
            encryption_keys=encryption_keys,
            allow_plaintext_read=allow_plaintext_read,
        )
        self.public_buckets: frozenset[str] = frozenset(public_buckets)

    async def download_response(
        self,
        key: str,
        *,
        request: Request | None = None,
        bucket: str | None = None,
        filename: str | None = None,
        media_type: str | None = None,
        as_attachment: bool = True,
        chunk_size: int = LOCAL_STORAGE_CHUNK_SIZE,
        cache_control: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> StreamingResponse:
        """Stream an object as a download response, ``Range`` included.

        Args:
            key (str): Object key.
            request (Request | None): Incoming request for validator/range
                headers.
            bucket (str | None): Source bucket.
            filename (str | None): Name presented to the client.
            media_type (str | None): Content type override.
            as_attachment (bool): ``True`` forces download; ``False`` asks
                for ``inline`` when safe.
            chunk_size (int): Bytes per streamed chunk.
            cache_control (str | None): ``Cache-Control`` value.
            headers (dict[str, str] | None): Extra response headers.

        Returns:
            StreamingResponse: ``200``, ``206``, ``304`` or ``416``.
        """
        from tempest_fastapi_sdk.storage._download import object_download_response

        return await object_download_response(
            self,
            key,
            request=request,
            bucket=bucket,
            filename=filename,
            media_type=media_type,
            as_attachment=as_attachment,
            chunk_size=chunk_size,
            cache_control=cache_control,
            headers=headers,
        )

    def verify_link(
        self,
        request: Request,
        *,
        purpose: str,
        names: tuple[str, ...] = (),
    ) -> dict[str, str]:
        """Verify a signed link whose extra query parameters are bound to it.

        Args:
            request (Request): Incoming request.
            purpose (str): Route base purpose.
            names (tuple[str, ...]): Query parameter names bound into the
                signature.

        Returns:
            dict[str, str]: The bound parameters the link carried.

        Raises:
            InvalidSignedURLException: ``403`` when missing, malformed or
                invalid.
            ExpiredSignedURLException: ``403`` when the link expired.
        """
        from tempest_fastapi_sdk.exceptions.signed_url import (
            InvalidSignedURLException,
        )
        from tempest_fastapi_sdk.utils.signed_url import (
            SIGNED_URL_EXPIRES_PARAM,
            SIGNED_URL_SIGNATURE_PARAM,
            verify_path,
        )

        query = request.query_params
        expires = query.get(SIGNED_URL_EXPIRES_PARAM, "")
        signature = query.get(SIGNED_URL_SIGNATURE_PARAM, "")
        if not (expires.isascii() and expires.isdigit()) or not signature:
            raise InvalidSignedURLException()
        try:
            expires_at = int(expires)
        except ValueError:
            raise InvalidSignedURLException() from None
        params = {name: query[name] for name in names if name in query}
        verify_path(
            request.scope["path"],
            expires=expires_at,
            signature=signature,
            secret=self._secret,
            purpose=bound_purpose(purpose, params),
        )
        return params

    def signature_dependency(
        self,
        purpose: str,
    ) -> Callable[..., Awaitable[None]]:
        """Build the FastAPI dependency that verifies this store's links.

        Args:
            purpose (str): :data:`LOCAL_STORAGE_GET_PURPOSE` or
                :data:`LOCAL_STORAGE_PUT_PURPOSE`.

        Returns:
            Callable[..., Awaitable[None]]: The FastAPI dependency.
        """
        from tempest_fastapi_sdk.api.dependencies.signed_url import (
            make_signed_path_dependency,
        )

        return make_signed_path_dependency(secret=self._secret, purpose=purpose)


__all__: list[str] = [
    "DEFAULT_LOCAL_MAX_UPLOAD_BYTES",
    "DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX",
    "LOCAL_GET_LINK_PARAMS",
    "LOCAL_META_SUFFIX",
    "LOCAL_POST_LINK_PARAMS",
    "LOCAL_PRESIGN_MAX_EXPIRES",
    "LOCAL_STORAGE_CHUNK_SIZE",
    "LOCAL_STORAGE_GET_PURPOSE",
    "LOCAL_STORAGE_POST_PURPOSE",
    "LOCAL_STORAGE_PUT_PURPOSE",
    "LocalObjectNotFoundError",
    "LocalObjectStorageClient",
    "bound_purpose",
]
