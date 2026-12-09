---
description: "Object storage (MinIO, S3 ou disco local), upload resumível (tus) e os clientes de storage."
---

# `tempest_fastapi_sdk.storage`

Object storage (MinIO, S3 ou disco local), upload resumível (tus) e os clientes de storage.

[« Documentos e arquivos](../documents-files.md)

---

::: tempest_fastapi_sdk.storage.minio_client.AsyncMinIOClient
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
::: tempest_fastapi_sdk.storage.minio_client.ObjectStat
::: tempest_fastapi_sdk.storage.minio_client.ObjectDeleteError
::: tempest_fastapi_sdk.storage.bucket_router.BucketRoutedMinIOClient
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

::: tempest_fastapi_sdk.storage.minio_client.PutObjectItem
::: tempest_fastapi_sdk.storage.tus.router.TUS_CORS_ALLOW_HEADERS
::: tempest_fastapi_sdk.storage.tus.router.TUS_CORS_EXPOSE_HEADERS
