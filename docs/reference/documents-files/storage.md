---
description: "Object storage (S3 ou disco local), upload resumível (tus) e os clientes de storage."
---

# `tempest_fastapi_sdk.storage`

Object storage (S3 ou disco local), upload resumível (tus) e os clientes de storage.

[« Documentos e arquivos](../documents-files.md)

---

::: tempest_fastapi_sdk.storage.s3_client.AsyncS3Client
    options:
      inherited_members:
        - stream_object
        - download_response
        - accel_redirect_response
        - serve_object
        - presigned_get_url
        - presigned_put_url
        - presigned_post_policy
        - presigned_get_urls
        - put_objects
        - get_objects_bytes
::: tempest_fastapi_sdk.storage.s3_client.ObjectStat
::: tempest_fastapi_sdk.storage.ObjectStorageClient
::: tempest_fastapi_sdk.storage.ReadableObjectStore
::: tempest_fastapi_sdk.storage.ObjectUploadStorage
::: tempest_fastapi_sdk.storage.copy_storage
::: tempest_fastapi_sdk.storage.StorageCopyReport
::: tempest_fastapi_sdk.storage.DirectoryObjectSource
::: tempest_fastapi_sdk.storage.StoredPathLayout
::: tempest_fastapi_sdk.storage.StoredPathKind
::: tempest_fastapi_sdk.storage.check_object_key
::: tempest_fastapi_sdk.storage.s3_client.ObjectDeleteError
::: tempest_fastapi_sdk.storage.bucket_router.BucketRoutedS3Client
::: tempest_fastapi_sdk.storage.local_client.LocalObjectStorageClient
    options:
      inherited_members:
        - presigned_get_url
        - presigned_put_url
        - presigned_post_policy
        - verify_link
        - signature_dependency
        - stat_object
        - stream_object
        - download_response
        - list_objects
        - remove_object
        - remove_objects
        - encrypt_existing
        - reencrypt
        - list_buckets
::: tempest_fastapi_sdk.storage.visibility.verify_bucket_visibility
::: tempest_fastapi_sdk.storage.visibility.make_bucket_visibility_check
::: tempest_fastapi_sdk.storage.visibility.BucketVisibilityReport
::: tempest_fastapi_sdk.storage.visibility.BucketVisibilityOutcomeEnum
::: tempest_fastapi_sdk.storage.visibility.StorageVisibilityError
::: tempest_fastapi_sdk.storage.visibility.VISIBILITY_PROBE_PREFIX
::: tempest_fastapi_sdk.storage.local_client.bound_purpose
::: tempest_fastapi_sdk.storage.presign.PresignedPost
::: tempest_fastapi_sdk.storage.local_client.LocalObjectNotFoundError
::: tempest_fastapi_sdk.storage.local_crypto.LocalObjectCipher
::: tempest_fastapi_sdk.storage.local_router.make_local_storage_router
::: tempest_fastapi_sdk.storage.tus.router.make_tus_router
::: tempest_fastapi_sdk.storage.tus.router.TusCompleteCallback
::: tempest_fastapi_sdk.storage.tus.store.TusStore
::: tempest_fastapi_sdk.storage.tus.store.LocalTusStore
::: tempest_fastapi_sdk.storage.tus.s3_store.S3TusStore
::: tempest_fastapi_sdk.storage.tus.s3_store.TusObjectClient
::: tempest_fastapi_sdk.storage.tus.models.TusUpload

::: tempest_fastapi_sdk.storage.s3_client.PutObjectItem
::: tempest_fastapi_sdk.storage.tus.router.TUS_CORS_ALLOW_HEADERS
::: tempest_fastapi_sdk.storage.tus.router.TUS_CORS_EXPOSE_HEADERS
