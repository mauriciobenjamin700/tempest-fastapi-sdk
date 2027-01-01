"""Object-storage primitives — S3-compatible, or the local disk.

The S3 client wraps the official ``minio`` package via
``asyncio.to_thread`` so it slots into the SDK's async-first
conventions without forking the wire protocol. Install with the
``[s3]`` extra.

:class:`LocalObjectStorageClient` answers the same calls from a directory
of the server and signs links to the app's own routes, which
:func:`make_local_storage_router` serves. It needs no extra, except
``[storage-encryption]`` to encrypt the files at rest (``encryption_keys``).

:class:`BucketRoutedS3Client` is the S3 client for a store that binds each
access key to one bucket: every call is signed with the credential of the
bucket it names.

:class:`ObjectStorageClient` is the protocol the three clients satisfy, for code
that runs over a directory and over S3. :class:`ObjectUploadStorage`,
:func:`copy_storage` and :class:`StoredPathLayout` work over any of them; they
come from ``tempest-common``.
"""

from tempest_common.storage.client import (
    ObjectStorageClient as ObjectStorageClient,
)
from tempest_common.storage.client import (
    ReadableObjectStore as ReadableObjectStore,
)
from tempest_common.storage.copying import (
    DirectoryObjectSource as DirectoryObjectSource,
)
from tempest_common.storage.copying import (
    StorageCopyReport as StorageCopyReport,
)
from tempest_common.storage.copying import (
    copy_storage as copy_storage,
)
from tempest_common.storage.object_upload import (
    ObjectUploadStorage as ObjectUploadStorage,
)
from tempest_common.storage.path_layout import (
    StoredPathKind as StoredPathKind,
)
from tempest_common.storage.path_layout import (
    StoredPathLayout as StoredPathLayout,
)
from tempest_common.storage.path_layout import (
    check_object_key as check_object_key,
)

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors
from tempest_fastapi_sdk.settings.storage_credential import (
    StorageBucketCredential as StorageBucketCredential,
)
from tempest_fastapi_sdk.storage._download import (
    DownloadableStore as DownloadableStore,
)
from tempest_fastapi_sdk.storage._download import (
    object_download_response as object_download_response,
)
from tempest_fastapi_sdk.storage.bucket_router import (
    BucketRoutedS3Client as BucketRoutedS3Client,
)
from tempest_fastapi_sdk.storage.local_client import (
    DEFAULT_LOCAL_MAX_UPLOAD_BYTES as DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
)
from tempest_fastapi_sdk.storage.local_client import (
    DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX as DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_META_SUFFIX as LOCAL_META_SUFFIX,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_PRESIGN_MAX_EXPIRES as LOCAL_PRESIGN_MAX_EXPIRES,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_STORAGE_CHUNK_SIZE as LOCAL_STORAGE_CHUNK_SIZE,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_STORAGE_GET_PURPOSE as LOCAL_STORAGE_GET_PURPOSE,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_STORAGE_POST_PURPOSE as LOCAL_STORAGE_POST_PURPOSE,
)
from tempest_fastapi_sdk.storage.local_client import (
    LOCAL_STORAGE_PUT_PURPOSE as LOCAL_STORAGE_PUT_PURPOSE,
)
from tempest_fastapi_sdk.storage.local_client import (
    LocalObjectNotFoundError as LocalObjectNotFoundError,
)
from tempest_fastapi_sdk.storage.local_client import (
    LocalObjectStorageClient as LocalObjectStorageClient,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    LOCAL_ENCRYPTION_BLOCK_SIZE as LOCAL_ENCRYPTION_BLOCK_SIZE,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    LOCAL_ENCRYPTION_FORMAT_VERSION as LOCAL_ENCRYPTION_FORMAT_VERSION,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    LOCAL_ENCRYPTION_KEY_BYTES as LOCAL_ENCRYPTION_KEY_BYTES,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    LOCAL_ENCRYPTION_MAGIC as LOCAL_ENCRYPTION_MAGIC,
)
from tempest_fastapi_sdk.storage.local_crypto import (
    LocalObjectCipher as LocalObjectCipher,
)
from tempest_fastapi_sdk.storage.local_router import (
    make_local_storage_router as make_local_storage_router,
)
from tempest_fastapi_sdk.storage.presign import (
    POST_FILE_FIELD as POST_FILE_FIELD,
)
from tempest_fastapi_sdk.storage.presign import (
    PresignedPost as PresignedPost,
)
from tempest_fastapi_sdk.storage.s3_client import (
    AsyncS3Client as AsyncS3Client,
)
from tempest_fastapi_sdk.storage.s3_client import (
    ObjectDeleteError as ObjectDeleteError,
)
from tempest_fastapi_sdk.storage.s3_client import (
    ObjectStat as ObjectStat,
)
from tempest_fastapi_sdk.storage.s3_client import (
    PutObjectItem as PutObjectItem,
)
from tempest_fastapi_sdk.storage.tus import (
    TUS_CORS_ALLOW_HEADERS as TUS_CORS_ALLOW_HEADERS,
)
from tempest_fastapi_sdk.storage.tus import (
    TUS_CORS_EXPOSE_HEADERS as TUS_CORS_EXPOSE_HEADERS,
)
from tempest_fastapi_sdk.storage.tus import (
    LocalTusStore as LocalTusStore,
)
from tempest_fastapi_sdk.storage.tus import (
    S3TusStore as S3TusStore,
)
from tempest_fastapi_sdk.storage.tus import (
    TusCompleteCallback as TusCompleteCallback,
)
from tempest_fastapi_sdk.storage.tus import (
    TusObjectClient as TusObjectClient,
)
from tempest_fastapi_sdk.storage.tus import (
    TusStore as TusStore,
)
from tempest_fastapi_sdk.storage.tus import (
    TusUpload as TusUpload,
)
from tempest_fastapi_sdk.storage.tus import (
    make_tus_router as make_tus_router,
)
from tempest_fastapi_sdk.storage.visibility import (
    VISIBILITY_PROBE_PREFIX as VISIBILITY_PROBE_PREFIX,
)
from tempest_fastapi_sdk.storage.visibility import (
    BucketVisibilityOutcomeEnum as BucketVisibilityOutcomeEnum,
)
from tempest_fastapi_sdk.storage.visibility import (
    BucketVisibilityReport as BucketVisibilityReport,
)
from tempest_fastapi_sdk.storage.visibility import (
    StorageVisibilityError as StorageVisibilityError,
)
from tempest_fastapi_sdk.storage.visibility import (
    make_bucket_visibility_check as make_bucket_visibility_check,
)
from tempest_fastapi_sdk.storage.visibility import (
    verify_bucket_visibility as verify_bucket_visibility,
)

register_extracted_errors(
    "tempest_common.media", "tempest_common.storage", "tempest_common.security"
)

__all__: list[str] = [
    "DEFAULT_LOCAL_MAX_UPLOAD_BYTES",
    "DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX",
    "LOCAL_ENCRYPTION_BLOCK_SIZE",
    "LOCAL_ENCRYPTION_FORMAT_VERSION",
    "LOCAL_ENCRYPTION_KEY_BYTES",
    "LOCAL_ENCRYPTION_MAGIC",
    "LOCAL_META_SUFFIX",
    "LOCAL_PRESIGN_MAX_EXPIRES",
    "LOCAL_STORAGE_CHUNK_SIZE",
    "LOCAL_STORAGE_GET_PURPOSE",
    "LOCAL_STORAGE_POST_PURPOSE",
    "LOCAL_STORAGE_PUT_PURPOSE",
    "POST_FILE_FIELD",
    "TUS_CORS_ALLOW_HEADERS",
    "TUS_CORS_EXPOSE_HEADERS",
    "VISIBILITY_PROBE_PREFIX",
    "AsyncS3Client",
    "BucketRoutedS3Client",
    "BucketVisibilityOutcomeEnum",
    "BucketVisibilityReport",
    "DirectoryObjectSource",
    "DownloadableStore",
    "LocalObjectCipher",
    "LocalObjectNotFoundError",
    "LocalObjectStorageClient",
    "LocalTusStore",
    "ObjectDeleteError",
    "ObjectStat",
    "ObjectStorageClient",
    "ObjectUploadStorage",
    "PresignedPost",
    "PutObjectItem",
    "ReadableObjectStore",
    "S3TusStore",
    "StorageBucketCredential",
    "StorageCopyReport",
    "StorageVisibilityError",
    "StoredPathKind",
    "StoredPathLayout",
    "TusCompleteCallback",
    "TusObjectClient",
    "TusStore",
    "TusUpload",
    "check_object_key",
    "copy_storage",
    "make_bucket_visibility_check",
    "make_local_storage_router",
    "make_tus_router",
    "object_download_response",
    "verify_bucket_visibility",
]
