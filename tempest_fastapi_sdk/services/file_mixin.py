"""Reusable service mixin for single-key stored-file fields.

A great many entities carry exactly one object-storage key — an avatar,
a banner, a cover, a document — and every service that owns one rewrites
the same orchestration by hand:

1. resolve the entity (detach-safe),
2. upload the new file and delete the one it replaces,
3. write the new key back onto the model,
4. commit, and
5. hand out a presigned download URL.

:class:`StoredFileServiceMixin` encodes that flow once, parameterized by
the **field name**, so a single service can manage several file fields
without duplication. It deliberately covers only the common
"one key column → presigned URL" case; resize/thumbnail pipelines,
multi-variant assets and gallery (one-to-many) uploads are out of scope —
compose :class:`UploadUtils` directly for those.

The mixin is storage-agnostic by structural typing: it reads two
collaborators off ``self`` — ``upload_utils`` and ``storage`` — described
by the :class:`SupportsUpload` and :class:`SupportsPresign` protocols, so
importing it never pulls the optional ``[upload]`` / ``[minio]`` extras.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Protocol
from uuid import UUID

from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.repository import RepositoryModelProtocol

if TYPE_CHECKING:
    from fastapi import UploadFile

ModelType = TypeVar("ModelType", bound=RepositoryModelProtocol)
PrimaryKeyT = TypeVar("PrimaryKeyT", default=UUID)

# One hour matches AsyncMinIOClient.presigned_get_url's own default.
_DEFAULT_URL_TTL = timedelta(hours=1)


class SupportsUpload(Protocol):
    """Structural type for the upload helper the mixin needs.

    Satisfied by :class:`tempest_fastapi_sdk.utils.UploadUtils`.
    """

    async def replace(
        self,
        old_key: Path | str | None,
        file: UploadFile,
        *,
        subdir: str = ...,
        filename: str | None = ...,
        keep_original_name: bool = ...,
    ) -> Path:
        """Persist ``file`` and delete the object at ``old_key``.

        Args:
            old_key (Path | str | None): Previous object to delete after a
                successful write.
            file (UploadFile): The uploaded file.
            subdir (str): Destination subdirectory.
            filename (str | None): Override the stored name; ``None`` derives
                one.
            keep_original_name (bool): Whether to keep the client-provided
                name.

        Returns:
            Path: The local path written.
        """
        ...

    async def delete(self, key: Path | str) -> bool:
        """Delete the object at ``key``; return whether it existed.

        Args:
            key (Path | str): Stored object key.

        Returns:
            bool: Whether the object was removed.
        """
        ...


class SupportsPresign(Protocol):
    """Structural type for the storage client the mixin needs.

    Satisfied by :class:`tempest_fastapi_sdk.storage.AsyncMinIOClient`.
    """

    async def presigned_get_url(
        self,
        key: str,
        *,
        expires: timedelta = ...,
    ) -> str:
        """Return a temporary download URL for ``key``.

        Args:
            key (str): Stored object key.
            expires (timedelta): How long the signed URL stays valid.

        Returns:
            str: The signed URL.
        """
        ...

    async def presigned_get_urls(
        self,
        keys: Iterable[str],
        *,
        expires: timedelta = ...,
        max_concurrency: int = ...,
    ) -> dict[str, str]:
        """Return presigned download URLs for many keys, keyed by key.

        Args:
            keys (Iterable[str]): Stored object keys.
            expires (timedelta): How long the signed URL stays valid.
            max_concurrency (int): How many operations to run at once.

        Returns:
            dict[str, str]: One signed URL per requested key.
        """
        ...


class StoredFileServiceMixin(Generic[ModelType, PrimaryKeyT]):
    """Manage a single object-storage key field on a service's model.

    Mix into a service that already owns a ``repository`` (e.g. a
    :class:`tempest_fastapi_sdk.BaseService` subclass) and exposes an
    ``upload_utils`` and a ``storage`` collaborator::

        class UserService(
            BaseService[UserRepository, UserResponseSchema],
            StoredFileServiceMixin[UserModel],
        ):
            def __init__(self, repository, storage, upload_utils):
                super().__init__(repository)
                self.storage = storage
                self.upload_utils = upload_utils

        user = await service.set_file(
            user, image, field="profile_picture", subdir="profiles"
        )
        url = await service.file_url(user.profile_picture)

    The mixin does not construct its collaborators — it reads them off
    ``self`` so the owning service stays in charge of configuration
    (size limits, allowed types, bucket).

    Generic parameters:
        ModelType: The ORM model whose field is managed
            (:class:`~tempest_fastapi_sdk.db.RepositoryModelProtocol`).
        PrimaryKeyT: Optional primary-key type accepted by :meth:`set_file`
            and :meth:`clear_file` alongside ``ModelType``. Defaults to
            ``UUID``, so ``StoredFileServiceMixin[UserModel]`` stays
            compatible; pass ``StoredFileServiceMixin[OrderModel, int]``
            for an integer-keyed model.

    Attributes:
        repository (BaseRepository[ModelType, Any, PrimaryKeyT]): Supplied
            by the service.
        upload_utils (SupportsUpload): Supplied by the service.
        storage (SupportsPresign): Supplied by the service.
    """

    # ``repository`` is provided by the host service (typically
    # :class:`BaseService`, which types it as its own ``RepositoryT``).
    # Annotated ``Any`` so combining the mixin with that base does not trip
    # mypy's multiple-inheritance check on a conflicting ``repository``
    # declaration; the public methods stay precisely typed via ``ModelType``.
    repository: Any
    upload_utils: SupportsUpload
    storage: SupportsPresign

    async def set_file(
        self,
        ref: PrimaryKeyT | ModelType,
        file: UploadFile,
        *,
        field: str,
        subdir: str = "",
        filename: str | None = None,
        keep_original_name: bool = False,
    ) -> ModelType:
        """Upload ``file`` and store its key on ``field``, replacing any old one.

        The new object is written **before** the old one is deleted (via
        :meth:`SupportsUpload.replace`), so a failed upload leaves the
        existing file untouched. The entity is re-resolved on the
        repository's session first, so a detached instance (e.g. the
        authenticated user) is safely re-attached before the write.

        Args:
            ref (PrimaryKeyT | ModelType): The entity to update, by id or
                instance.
            file (UploadFile): The uploaded file.
            field (str): Name of the model attribute holding the storage key.
            subdir (str): Optional key prefix / sub-directory.
            filename (str | None): Explicit final filename. When omitted the
                upload helper derives one.
            keep_original_name (bool): Preserve the upload's original
                filename when ``filename`` is not given.

        Returns:
            ModelType: The persisted entity with the new key on ``field``.

        Raises:
            AppException: ``repository.not_found_exception`` when ``ref`` is
                an id with no matching row.
        """
        entity: ModelType = await self.repository.resolve(ref)
        old_key: Any = getattr(entity, field)
        new_key = await self.upload_utils.replace(
            old_key,
            file,
            subdir=subdir,
            filename=filename,
            keep_original_name=keep_original_name,
        )
        setattr(entity, field, str(new_key))
        updated: ModelType = await self.repository.update(entity)
        return updated

    async def clear_file(
        self,
        ref: PrimaryKeyT | ModelType,
        *,
        field: str,
    ) -> ModelType:
        """Delete the stored object (if any) and null ``field``.

        A no-op write is avoided when the field is already empty: the
        resolved entity is returned without a commit.

        Args:
            ref (PrimaryKeyT | ModelType): The entity to update, by id or
                instance.
            field (str): Name of the model attribute holding the storage key.

        Returns:
            ModelType: The entity with ``field`` set to ``None`` (persisted
            only when there was a key to clear).

        Raises:
            AppException: ``repository.not_found_exception`` when ``ref`` is
                an id with no matching row.
        """
        entity: ModelType = await self.repository.resolve(ref)
        old_key: Any = getattr(entity, field)
        if not old_key:
            return entity
        await self.upload_utils.delete(old_key)
        setattr(entity, field, None)
        updated: ModelType = await self.repository.update(entity)
        return updated

    async def file_url(
        self,
        key: str | None,
        *,
        expires: timedelta = _DEFAULT_URL_TTL,
    ) -> str | None:
        """Return a presigned download URL for ``key``, or ``None`` when empty.

        Args:
            key (str | None): The stored object key (typically the field
                value). ``None`` / empty returns ``None`` so callers can
                forward the result straight into a response schema.
            expires (timedelta): URL lifetime. Defaults to one hour.

        Returns:
            str | None: A temporary download URL, or ``None`` when there is
            no key.
        """
        if not key:
            return None
        return await self.storage.presigned_get_url(key, expires=expires)

    async def file_urls(
        self,
        keys: Iterable[str | None],
        *,
        expires: timedelta = _DEFAULT_URL_TTL,
        max_concurrency: int = 16,
    ) -> dict[str, str]:
        """Return presigned download URLs for many keys at once.

        The batch counterpart of :meth:`file_url` for list endpoints that
        must resolve one stored key per row (e.g. a page of profiles).
        Presigning is dispatched concurrently by the storage client, so a
        page of N rows costs one bounded fan-out instead of N sequential
        round-trips. Empty / ``None`` keys are dropped and duplicates are
        collapsed, so the result holds one entry per distinct non-empty
        key — look each row's URL up with ``result.get(row.key)``, which
        yields ``None`` for a row whose key was empty.

        Args:
            keys (Iterable[str | None]): The stored object keys, typically
                one field value per row. ``None`` / empty entries are
                skipped.
            expires (timedelta): URL lifetime for every key. Defaults to
                one hour.
            max_concurrency (int): Maximum signings awaited at once.

        Returns:
            dict[str, str]: Mapping of each distinct non-empty key to its
            presigned download URL.
        """
        valid = [key for key in keys if key]
        if not valid:
            return {}
        return await self.storage.presigned_get_urls(
            valid, expires=expires, max_concurrency=max_concurrency
        )
