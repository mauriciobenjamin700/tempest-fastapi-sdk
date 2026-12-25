"""Pick the upload backend for an object-storage client.

Shared by :class:`~tempest_fastapi_sdk.utils.UploadUtils` and
:class:`~tempest_fastapi_sdk.utils.FileStoreUtils`, so both write through the
same backend for the same client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing_extensions import TypeIs

    from tempest_fastapi_sdk.storage import AsyncS3Client, ObjectStorageClient
    from tempest_fastapi_sdk.utils.storage_backends import UploadStorage


def is_s3_client(client: ObjectStorageClient) -> TypeIs[AsyncS3Client]:
    """Tell whether a client is used as an ``AsyncS3Client``.

    An object whose class defines no ``write_stream`` counts too: it is a test
    double written when ``AsyncS3Client`` was the only client accepted, and
    ``S3UploadStorage`` calls ``put_object`` on it as it always did.

    Args:
        client (ObjectStorageClient): The client a store was built with.

    Returns:
        bool: ``True`` for an ``AsyncS3Client`` or such a double.
    """
    from tempest_fastapi_sdk.storage import AsyncS3Client

    return isinstance(client, AsyncS3Client) or not hasattr(
        type(client), "write_stream"
    )


def upload_backend_for(client: ObjectStorageClient) -> UploadStorage:
    """Build the backend that persists uploads through ``client``.

    Args:
        client (ObjectStorageClient): The object-storage client.

    Returns:
        UploadStorage: ``S3UploadStorage`` for an ``AsyncS3Client``;
        ``ObjectUploadStorage``, which streams, for any other client.
    """
    from tempest_fastapi_sdk.storage import ObjectUploadStorage
    from tempest_fastapi_sdk.utils.storage_backends import S3UploadStorage

    if is_s3_client(client):
        return S3UploadStorage(client)
    return ObjectUploadStorage(client)


__all__: list[str] = ["is_s3_client", "upload_backend_for"]
