"""Object storage settings mixin and its deprecated MinIO alias."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from tempest_fastapi_sdk.core.deprecation import find_deprecation, warn_deprecated
from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    LocalStorageKwargs,
    StorageKwargs,
)
from tempest_fastapi_sdk.settings.mixins._shared import (
    _MINIO_INSTANCE_STACKLEVEL,
    _MINIO_SUBCLASS_STACKLEVEL,
    _PRIVATE_STORAGE_NETWORKS,
    DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
    DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
    DEV_LOCAL_STORAGE_SIGNING_SECRET,
    _parse_ip_host,
    _settings_logger,
)
from tempest_fastapi_sdk.settings.storage_credential import StorageBucketCredential

if TYPE_CHECKING:
    from tempest_fastapi_sdk.storage import (
        AsyncMinIOClient,
        LocalObjectStorageClient,
    )


class StorageSettings(BaseAppSettings):
    """S3-compatible object storage configuration.

    Consumed by :class:`tempest_fastapi_sdk.storage.AsyncMinIOClient`, which
    speaks the S3 API to any compatible target (AWS S3, MinIO, Backblaze
    B2, Cloudflare R2, Wasabi, DigitalOcean Spaces) — the ``MinIO`` in
    the client's name is the library it uses, not a requirement on the
    server.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix). Every field that
    used to be ``MINIO_*`` (when this mixin was ``MinIOSettings``) still
    reads the old name as a fallback through :attr:`DEPRECATED_ENV_ALIASES`
    and :class:`~tempest_fastapi_sdk.settings.DeprecatedEnvAliasesSettingsSource`.
    Setting both names of a pair to different values refuses to build — see
    :func:`~tempest_fastapi_sdk.settings.reject_conflicting_env_aliases` —
    and reading from a ``MINIO_*`` variable emits a ``DeprecationWarning``
    and a structured boot log naming the replacement.

    The defaults are a local MinIO's (``minioadmin``/``minioadmin`` over
    plain HTTP). In ``ENV=production`` (see :class:`EnvironmentSettings`)
    those keys, ``STORAGE_SECURE=False`` and an explicit
    ``STORAGE_PUBLIC_SECURE=False`` are refused — except that
    ``STORAGE_SECURE=False`` is accepted for the split-endpoint shape
    described in :meth:`private_plain_http_allowed` (a private bucket
    behind an HTTPS public endpoint).

    Attributes:
        STORAGE_ENDPOINT (str): ``host[:port]`` without scheme. Old name
            ``MINIO_ENDPOINT``. Default: ``"localhost:9000"``.
        STORAGE_ACCESS_KEY (str): S3 access key / IAM user. Old name
            ``MINIO_ACCESS_KEY``. Default: ``"minioadmin"``.
        STORAGE_SECRET_KEY (SecretStr): S3 secret key. Old name
            ``MINIO_SECRET_KEY``. Default: ``"minioadmin"``.
        STORAGE_SECURE (bool): Use HTTPS when ``True``. Old name
            ``MINIO_SECURE``. Default: ``False``.
        STORAGE_REGION (str): S3 region. Old name ``MINIO_REGION``.
            Default: ``"us-east-1"``.
        STORAGE_DEFAULT_BUCKET (str): Bucket ensured and used as the
            implicit target. Old name ``MINIO_DEFAULT_BUCKET``.
            Default: ``"uploads"``.
        STORAGE_PUBLIC_ENDPOINT (str | None): Public host presigned URLs
            are signed against, when the browser can't reach
            ``STORAGE_ENDPOINT`` directly. ``None`` reuses
            ``STORAGE_ENDPOINT``. Old name ``MINIO_PUBLIC_ENDPOINT``.
            Default: ``None``.
        STORAGE_PUBLIC_SECURE (bool | None): HTTPS for the public
            endpoint; ``None`` falls back to ``STORAGE_SECURE``. Old name
            ``MINIO_PUBLIC_SECURE``. Default: ``None``.
        STORAGE_ACCEL_REDIRECT (bool): ``True`` makes
            ``AsyncMinIOClient.serve_object`` answer with
            ``X-Accel-Redirect`` for nginx instead of proxying the bytes.
            Default: ``False``.
        STORAGE_ACCEL_PREFIX (str): nginx ``internal`` location the
            ``X-Accel-Redirect`` points into. Default: ``"/_bucket/"``.
        STORAGE_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` skips the production checks above, lists
            ``"storage"`` in :meth:`disabled_integrations` and makes
            :meth:`storage_kwargs` build an ``AsyncMinIOClient`` whose
            every operation raises ``IntegrationDisabledException``
            (``503``). Default: ``True``.
        STORAGE_BACKEND (Literal["s3", "local"]): Where objects live.
            ``"s3"`` (default) is an S3-compatible store through
            :class:`AsyncMinIOClient`; ``"local"`` is a directory of the
            server through :class:`LocalObjectStorageClient`, with links
            signed to the app's own routes. :meth:`build_storage_client`
            picks the client from it.
        STORAGE_LOCAL_DIR (str): Root directory of the local store.
            Default: ``"var/storage"`` (relative to the working directory;
            production requires an absolute path).
        STORAGE_LOCAL_PUBLIC_URL (str): Scheme and host the browser reaches
            the app at; local links start with it. Default:
            ``"http://127.0.0.1:8000"``.
        STORAGE_LOCAL_ROUTE_PREFIX (str): Path the signed local routes are
            mounted at, as the app sees it. Default: ``"/storage"``.
        STORAGE_LOCAL_SIGNING_SECRET (SecretStr): Secret the local links are
            signed with. Default: a development placeholder, refused in
            production.
        STORAGE_LOCAL_MAX_UPLOAD_BYTES (int): Largest body the signed local
            ``PUT`` accepts. Default: 25 MiB.
        STORAGE_LOCAL_ENCRYPTION_KEYS (dict[str, SecretStr]): Key id to base64 of
            a 32-byte AES-256 key, as JSON. Set, the local store encrypts
            every object at rest with the **first** key and reads with any.
            Default: ``{}`` (plaintext). Needs the ``[storage-encryption]``
            extra.
        STORAGE_LOCAL_ALLOW_PLAINTEXT_READ (bool): With keys, serve a file
            written before encryption as plaintext until it is migrated.
            Default: ``False``.
        STORAGE_BUCKET_CREDENTIALS (dict[str, StorageBucketCredential]):
            Bucket name to ``{"access_key": ..., "secret_key": ...}``, as
            JSON, for a store that binds each key to one bucket. Set,
            :meth:`build_storage_client` returns a
            :class:`~tempest_fastapi_sdk.storage.BucketRoutedMinIOClient`
            that signs each call with the credential of the bucket it
            names, and ``STORAGE_ACCESS_KEY`` / ``STORAGE_SECRET_KEY``
            answer every other bucket. A credential missing either key, or
            with an empty one, refuses to build. The secrets are
            ``SecretStr``. Default: ``{}``.
    """

    DEPRECATED_ENV_ALIASES: ClassVar[Mapping[str, str]] = {
        "MINIO_ENDPOINT": "STORAGE_ENDPOINT",
        "MINIO_ACCESS_KEY": "STORAGE_ACCESS_KEY",
        "MINIO_SECRET_KEY": "STORAGE_SECRET_KEY",
        "MINIO_SECURE": "STORAGE_SECURE",
        "MINIO_REGION": "STORAGE_REGION",
        "MINIO_DEFAULT_BUCKET": "STORAGE_DEFAULT_BUCKET",
        "MINIO_PUBLIC_ENDPOINT": "STORAGE_PUBLIC_ENDPOINT",
        "MINIO_PUBLIC_SECURE": "STORAGE_PUBLIC_SECURE",
    }

    STORAGE_ENABLED: bool = Field(
        default=True,
        title="Storage integration enabled",
        description=(
            "Kill-switch for object storage. ``false`` skips the production "
            "checks of the ``STORAGE_*`` fields and makes every storage "
            "operation answer ``503 INTEGRATION_DISABLED`` — for a deployment "
            "that ships before the bucket exists."
        ),
        examples=[True, False],
    )
    STORAGE_ENDPOINT: str = Field(
        default="localhost:9000",
        title="Storage endpoint",
        description="``host[:port]`` without scheme.",
        examples=[
            "localhost:9000",
            "minio.internal:9000",
            "s3.amazonaws.com",
        ],
    )
    STORAGE_ACCESS_KEY: str = Field(
        default="minioadmin",
        title="Access key",
        description="S3 access key / IAM user.",
        examples=["minioadmin", "AKIAIOSFODNN7EXAMPLE"],
    )
    STORAGE_SECRET_KEY: SecretStr = Field(
        default=SecretStr("minioadmin"),
        title="Secret key",
        description="S3 secret key — keep out of source.",
        examples=["minioadmin", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"],
    )
    STORAGE_SECURE: bool = Field(
        default=False,
        title="Use HTTPS",
        description=(
            "Use HTTPS when ``True``. Default ``False`` because local "
            "MinIO ships plain HTTP; **always** enable in production."
        ),
        examples=[False, True],
    )
    STORAGE_REGION: str = Field(
        default="us-east-1",
        title="S3 region",
        description=(
            "S3 region. MinIO defaults to ``us-east-1``; AWS deployments "
            "should override."
        ),
        examples=["us-east-1", "us-west-2", "eu-west-1", "sa-east-1"],
    )
    STORAGE_DEFAULT_BUCKET: str = Field(
        default="uploads",
        title="Default bucket name",
        description=(
            "Bucket created by :meth:`AsyncMinIOClient.ensure_bucket` "
            "and used as the implicit target for object operations."
        ),
        examples=["uploads", "media", "user-content"],
    )
    STORAGE_PUBLIC_ENDPOINT: str | None = Field(
        default=None,
        title="Public endpoint for presigned URLs",
        description=(
            "Split-endpoint mode: when set, presigned upload/download "
            "URLs are signed against **this** host while every "
            "server-side operation keeps using ``STORAGE_ENDPOINT``. Use "
            "it when the backend reaches the storage over a fast private "
            "network (e.g. ``servus-storage:9000``) but the browser must "
            "hit a public, TLS-terminated host (e.g. "
            "``storage.example.com``). ``None`` (default) signs presigned "
            "URLs with ``STORAGE_ENDPOINT`` — unchanged single-endpoint "
            "behaviour."
        ),
        examples=[None, "storage.example.com", "https://storage.example.com"],
    )
    STORAGE_PUBLIC_SECURE: bool | None = Field(
        default=None,
        title="Use HTTPS for the public endpoint",
        description=(
            "Whether the public endpoint uses HTTPS. ``None`` (default) "
            "falls back to ``STORAGE_SECURE``. Set explicitly when the "
            "private endpoint is plain HTTP but the public one is HTTPS. "
            "A ``https://`` scheme on ``STORAGE_PUBLIC_ENDPOINT`` also "
            "implies HTTPS."
        ),
        examples=[None, True, False],
    )
    STORAGE_ACCEL_REDIRECT: bool = Field(
        default=False,
        title="Deliver objects through nginx X-Accel-Redirect",
        description=(
            "Delivery mode of ``AsyncMinIOClient.serve_object``. ``False`` "
            "(default) streams the bytes through the app "
            "(``download_response``); ``True`` answers with an empty "
            "response carrying ``X-Accel-Redirect`` so nginx fetches the "
            "object from the bucket over the internal network "
            "(``accel_redirect_response``). Only turn it on behind an nginx "
            "that has the matching ``internal`` location."
        ),
        examples=[False, True],
    )
    STORAGE_ACCEL_PREFIX: str = Field(
        default="/_bucket/",
        title="nginx internal location for X-Accel-Redirect",
        description=(
            "Prefix of the ``X-Accel-Redirect`` value — the nginx "
            "``location`` marked ``internal`` that proxies to "
            "``STORAGE_ENDPOINT``. Must start with ``/``."
        ),
        examples=["/_bucket/", "/_media/"],
    )
    STORAGE_BACKEND: Literal["s3", "local"] = Field(
        default="s3",
        title="Storage backend",
        description=(
            "``s3`` (default) stores objects in an S3-compatible service; "
            "``local`` stores them in ``STORAGE_LOCAL_DIR`` on this server "
            "and signs links to the app's own routes. Use ``local`` only for "
            "a single host: another machine never sees the files."
        ),
        examples=["s3", "local"],
    )
    STORAGE_LOCAL_DIR: str = Field(
        default="var/storage",
        title="Local storage directory",
        description=(
            "Root directory of the local store. Mount it on a persistent "
            "volume shared by every process that reads or writes objects "
            "(the API and the worker), and back it up."
        ),
        examples=["var/storage", "/var/lib/app/storage"],
    )
    STORAGE_LOCAL_PUBLIC_URL: str = Field(
        default="http://127.0.0.1:8000",
        title="Public URL of the app, for local links",
        description=(
            "Scheme and host the browser reaches the app at. Local download "
            "and upload links start with it; production requires https."
        ),
        examples=["http://127.0.0.1:8000", "https://api.example.com"],
    )
    STORAGE_LOCAL_ROUTE_PREFIX: str = Field(
        default=DEFAULT_LOCAL_STORAGE_ROUTE_PREFIX,
        title="Route prefix of the local links",
        description=(
            "Path the signed local routes are mounted at, as the app sees it "
            "in ``request.scope['path']`` — include a parent prefix such as "
            "``/api``. Must start with ``/``."
        ),
        examples=["/storage", "/api/storage"],
    )
    STORAGE_LOCAL_SIGNING_SECRET: SecretStr = Field(
        default=SecretStr(DEV_LOCAL_STORAGE_SIGNING_SECRET),
        title="Signing secret of the local links",
        description=(
            "Secret the local download and upload links are signed with. The "
            "default is a public development placeholder, refused in "
            "production; reusing ``JWT_SECRET`` is safe (the signature is "
            "domain-separated)."
        ),
        examples=["change-me-to-a-long-random-string"],
    )
    STORAGE_LOCAL_MAX_UPLOAD_BYTES: int = Field(
        default=DEFAULT_LOCAL_MAX_UPLOAD_BYTES,
        ge=1,
        title="Largest local upload, in bytes",
        description=(
            "Largest body the signed local ``PUT`` accepts; a bigger one is "
            "cut while it streams and answered ``413``."
        ),
        examples=[DEFAULT_LOCAL_MAX_UPLOAD_BYTES, 5 * 1024 * 1024],
    )
    STORAGE_LOCAL_ENCRYPTION_KEYS: dict[str, SecretStr] = Field(
        default_factory=dict,
        title="Encryption keys of the local store",
        description=(
            "JSON object of key id to the base64 of a 32-byte key. Set, every "
            "object the local store writes is encrypted at rest (AES-256-GCM) "
            "with the **first** key, and read with whichever key its header "
            "names. To rotate, put the new key first and keep the old one "
            "until ``tempest storage reencrypt-local`` ran. Keep it out of the "
            "volume and out of its backups."
        ),
        examples=[{}, {"k1": "C8MnsQiqOFRJoZgg4kT0gvXzknnci8XsEHs3+emnLJ4="}],
    )
    STORAGE_LOCAL_ALLOW_PLAINTEXT_READ: bool = Field(
        default=False,
        title="Read plaintext files of an encrypted local store",
        description=(
            "With ``STORAGE_LOCAL_ENCRYPTION_KEYS``, serve a file that has no "
            "encrypted header as plaintext — for the files written before "
            "encryption was switched on, until ``tempest storage "
            "encrypt-local`` converted them. Off, such a file is refused."
        ),
        examples=[False, True],
    )

    STORAGE_BUCKET_CREDENTIALS: dict[str, StorageBucketCredential] = Field(
        default_factory=dict,
        title="Credential of each bucket",
        description=(
            'JSON object of bucket name to ``{"access_key": ..., '
            '"secret_key": ...}``, for an S3-compatible store whose keys '
            "each reach one bucket only. A listed bucket is signed with its "
            "own credential; every other bucket keeps ``STORAGE_ACCESS_KEY`` "
            "/ ``STORAGE_SECRET_KEY``. Both keys are required and non-empty. "
            "The secret is held as ``SecretStr``, masked in ``repr``."
        ),
        examples=[
            {},
            {"documents": {"access_key": "DOCSKEY", "secret_key": "docs-secret"}},
        ],
    )

    @field_validator("STORAGE_BUCKET_CREDENTIALS")
    @classmethod
    def _check_bucket_credentials(
        cls, value: dict[str, StorageBucketCredential]
    ) -> dict[str, StorageBucketCredential]:
        """Refuse an empty bucket name.

        Each credential already refuses a missing or empty key on its own
        (:class:`~tempest_fastapi_sdk.storage.StorageBucketCredential`).

        Args:
            value (dict[str, StorageBucketCredential]): Bucket to credential.

        Returns:
            dict[str, StorageBucketCredential]: ``value`` unchanged.

        Raises:
            ValueError: When a bucket name is empty.
        """
        if any(not bucket.strip() for bucket in value):
            raise ValueError("STORAGE_BUCKET_CREDENTIALS has an empty bucket name")
        return value

    @field_validator("STORAGE_LOCAL_ENCRYPTION_KEYS")
    @classmethod
    def _check_local_encryption_keys(
        cls, value: dict[str, SecretStr]
    ) -> dict[str, SecretStr]:
        """Refuse a key that is not the base64 of 32 bytes.

        The message names the key id, never the key.

        Args:
            value (dict[str, SecretStr]): Key id to base64 key.

        Returns:
            dict[str, SecretStr]: ``value`` unchanged.

        Raises:
            ValueError: When a value is not base64, does not decode to 32
                bytes, or a key id is empty or too long.
        """
        from tempest_fastapi_sdk.storage.local_crypto import check_encryption_keys

        check_encryption_keys(cls.decode_local_encryption_keys(value))
        return value

    @staticmethod
    def decode_local_encryption_keys(
        value: Mapping[str, SecretStr] | Mapping[str, str],
    ) -> dict[str, bytes]:
        """Decode the base64 keys of ``STORAGE_LOCAL_ENCRYPTION_KEYS``.

        Args:
            value (Mapping[str, SecretStr] | Mapping[str, str]): Key id to
                base64 key, masked (as the field holds it) or plain.

        Returns:
            dict[str, bytes]: Key id to raw key, in the same order.

        Raises:
            ValueError: When a value is not valid base64; the message names
                the key id only.
        """
        decoded: dict[str, bytes] = {}
        for key_id, held in value.items():
            encoded: str = (
                held.get_secret_value() if isinstance(held, SecretStr) else held
            )
            try:
                decoded[key_id] = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError(
                    f"STORAGE_LOCAL_ENCRYPTION_KEYS[{key_id!r}] is not valid base64"
                ) from None
        return decoded

    def local_storage_kwargs(self) -> LocalStorageKwargs:
        """Map these settings onto :class:`LocalObjectStorageClient` kwargs.

        With ``STORAGE_ENABLED`` off the dictionary carries
        ``enabled=False``, as :meth:`storage_kwargs` does for S3. With
        ``STORAGE_LOCAL_ENCRYPTION_KEYS`` set it carries the decoded
        ``encryption_keys`` and ``allow_plaintext_read``; without keys
        neither key is present, so the dictionary is the one it always was.

        Returns:
            LocalStorageKwargs: Keyword arguments ready to splat into
            ``LocalObjectStorageClient(**settings.local_storage_kwargs())``.
        """
        kwargs: LocalStorageKwargs = {
            "base_dir": self.STORAGE_LOCAL_DIR,
            "public_url": self.STORAGE_LOCAL_PUBLIC_URL,
            "signing_secret": self.STORAGE_LOCAL_SIGNING_SECRET.get_secret_value(),
            "default_bucket": self.STORAGE_DEFAULT_BUCKET,
            "route_prefix": self.STORAGE_LOCAL_ROUTE_PREFIX,
            "max_upload_bytes": self.STORAGE_LOCAL_MAX_UPLOAD_BYTES,
        }
        if self.STORAGE_LOCAL_ENCRYPTION_KEYS:
            kwargs["encryption_keys"] = self.decode_local_encryption_keys(
                self.STORAGE_LOCAL_ENCRYPTION_KEYS
            )
            kwargs["allow_plaintext_read"] = self.STORAGE_LOCAL_ALLOW_PLAINTEXT_READ
        if not self.STORAGE_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def build_storage_client(self) -> AsyncMinIOClient | LocalObjectStorageClient:
        """Build the object-storage client ``STORAGE_BACKEND`` names.

        Both clients satisfy
        :class:`~tempest_fastapi_sdk.privacy.SubjectStorageClient`, so the
        rest of the service does not care which one it got. With ``local``,
        mount :func:`~tempest_fastapi_sdk.storage.make_local_storage_router`
        so the links it signs have a route to land on.

        With ``s3`` and ``STORAGE_BUCKET_CREDENTIALS`` set, the client is a
        :class:`~tempest_fastapi_sdk.storage.BucketRoutedMinIOClient` — a
        subclass of :class:`AsyncMinIOClient`, so the annotation and every
        call site stay the same — that signs each bucket with its own key.

        Returns:
            AsyncMinIOClient | LocalObjectStorageClient: The client, built
            from :meth:`storage_kwargs` or :meth:`local_storage_kwargs`.

        Raises:
            ImportError: For ``s3`` without the ``[minio]`` extra.
        """
        from tempest_fastapi_sdk.storage import (
            AsyncMinIOClient,
            BucketRoutedMinIOClient,
            LocalObjectStorageClient,
        )

        if self.STORAGE_BACKEND == "local":
            return LocalObjectStorageClient(**self.local_storage_kwargs())
        if self.STORAGE_BUCKET_CREDENTIALS:
            return BucketRoutedMinIOClient(
                **self.storage_kwargs(),
                bucket_credentials=self.STORAGE_BUCKET_CREDENTIALS,
            )
        return AsyncMinIOClient(**self.storage_kwargs())

    def storage_kwargs(self) -> StorageKwargs:
        """Map these settings onto :class:`AsyncMinIOClient` kwargs.

        With ``STORAGE_ENABLED`` off the dictionary also carries
        ``enabled=False``, so the same construction line builds a client
        that refuses every operation with ``IntegrationDisabledException``
        instead of reaching the development endpoint. The key is absent
        while the integration is on, so the dictionary of a deployment
        that never touches the flag is unchanged.

        Returns:
            StorageKwargs: Keyword arguments ready to splat into
            ``AsyncMinIOClient(**settings.storage_kwargs())``.
        """
        kwargs: StorageKwargs = {
            "endpoint": self.STORAGE_ENDPOINT,
            "access_key": self.STORAGE_ACCESS_KEY,
            "secret_key": self.STORAGE_SECRET_KEY.get_secret_value(),
            "default_bucket": self.STORAGE_DEFAULT_BUCKET,
            "secure": self.STORAGE_SECURE,
            "region": self.STORAGE_REGION,
            "public_endpoint": self.STORAGE_PUBLIC_ENDPOINT,
            "public_secure": self.STORAGE_PUBLIC_SECURE,
            "accel_redirect": self.STORAGE_ACCEL_REDIRECT,
            "accel_prefix": self.STORAGE_ACCEL_PREFIX,
        }
        if not self.STORAGE_ENABLED:
            kwargs["enabled"] = False
        return kwargs

    def minio_kwargs(self) -> StorageKwargs:
        """Return :meth:`storage_kwargs` under its pre-rename name.

        Kept so code written against ``MinIOSettings`` keeps working
        after composing :class:`StorageSettings`; the output is the same
        dictionary.

        Returns:
            StorageKwargs: Same as :meth:`storage_kwargs`.
        """
        return self.storage_kwargs()

    def production_violations(self) -> list[str]:
        """Refuse the local MinIO credentials and plain HTTP in production.

        The defaults compared against are read from
        ``StorageSettings.model_fields``, so they follow the declared
        default instead of a copied literal. ``STORAGE_PUBLIC_SECURE``
        is only refused when explicitly ``False``: ``None`` inherits
        ``STORAGE_SECURE``, which is checked on its own.

        Skipped entirely when ``STORAGE_ENABLED`` is off. With
        ``STORAGE_BACKEND=local`` the S3 fields are not checked — nothing
        reads them — and :meth:`local_storage_violations` runs instead.

        Each ``STORAGE_BUCKET_CREDENTIALS`` entry whose secret is still the
        MinIO default is refused like ``STORAGE_SECRET_KEY``; with
        ``STORAGE_BACKEND=local`` a non-empty ``STORAGE_BUCKET_CREDENTIALS``
        is refused, because nothing would read it.

        A local store without ``STORAGE_LOCAL_ENCRYPTION_KEYS`` is **not** a
        violation: refusing it would stop, on upgrade and without notice,
        every service that already runs the local backend in production. It
        logs a ``WARNING`` on the ``tempest_fastapi_sdk.settings`` logger
        instead, each time the production guard runs.

        Returns:
            list[str]: The parent's entries plus one per offending field.
        """
        violations: list[str] = super().production_violations()
        if not self.STORAGE_ENABLED:
            return violations
        if self.STORAGE_BACKEND == "local":
            violations.extend(self.local_storage_violations())
            if self.STORAGE_BUCKET_CREDENTIALS:
                violations.append(
                    "STORAGE_BUCKET_CREDENTIALS: set, but STORAGE_BACKEND=local "
                    "never reads it"
                )
            if not self.STORAGE_LOCAL_ENCRYPTION_KEYS:
                _settings_logger.warning(
                    "STORAGE_BACKEND=local in production without "
                    "STORAGE_LOCAL_ENCRYPTION_KEYS: stored files stay in "
                    "plaintext on the disk, its snapshots and its backups"
                )
            return violations
        fields = StorageSettings.model_fields
        if fields["STORAGE_ACCESS_KEY"].default == self.STORAGE_ACCESS_KEY:
            violations.append("STORAGE_ACCESS_KEY: still the MinIO default credential")
        if fields["STORAGE_SECRET_KEY"].default == self.STORAGE_SECRET_KEY:
            violations.append("STORAGE_SECRET_KEY: still the MinIO default credential")
        for bucket, credential in self.STORAGE_BUCKET_CREDENTIALS.items():
            if credential.secret_key == fields["STORAGE_SECRET_KEY"].default:
                violations.append(
                    f"STORAGE_BUCKET_CREDENTIALS[{bucket!r}]: still the MinIO "
                    "default credential"
                )
        if not self.STORAGE_SECURE and not self.private_plain_http_allowed():
            violations.append(
                "STORAGE_SECURE: storage traffic over plain HTTP (allowed only "
                "for a private STORAGE_ENDPOINT behind an HTTPS "
                "STORAGE_PUBLIC_ENDPOINT)"
            )
        if self.STORAGE_PUBLIC_SECURE is False:
            violations.append("STORAGE_PUBLIC_SECURE: presigned URLs over plain HTTP")
        return violations

    def local_storage_violations(self) -> list[str]:
        """List what the local backend cannot ship to production with.

        * ``STORAGE_LOCAL_SIGNING_SECRET`` still the development placeholder
          (anyone could forge a link) or empty;
        * ``STORAGE_LOCAL_PUBLIC_URL`` not ``https`` (the signed link travels
          in the clear);
        * ``STORAGE_LOCAL_DIR`` relative (it would follow the working
          directory, which differs between the API and the worker).

        Returns:
            list[str]: One entry per offending field; empty when none.
        """
        violations: list[str] = []
        if self.STORAGE_LOCAL_SIGNING_SECRET.get_secret_value() in {
            "",
            DEV_LOCAL_STORAGE_SIGNING_SECRET,
        }:
            violations.append(
                "STORAGE_LOCAL_SIGNING_SECRET: empty or still the development "
                "placeholder"
            )
        if urlsplit(self.STORAGE_LOCAL_PUBLIC_URL).scheme != "https":
            violations.append("STORAGE_LOCAL_PUBLIC_URL: local links over plain HTTP")
        if not self.STORAGE_LOCAL_DIR.startswith("/"):
            violations.append("STORAGE_LOCAL_DIR: relative path (use an absolute one)")
        return violations

    @staticmethod
    def is_private_endpoint(endpoint: str) -> bool:
        """Tell whether a ``host[:port]`` endpoint is reachable only privately.

        Private means a single-label hostname (a Docker service name such
        as ``bucket``, or ``localhost``), or an IP in
        :data:`_PRIVATE_STORAGE_NETWORKS` (RFC 1918, loopback, link-local,
        IPv6 ULA), including the shorthand IPv4 forms
        :func:`_parse_ip_host` reads (``10.1``, ``127.1``). A scheme and a
        path, if present, are ignored; an IPv6 address may come bracketed
        (``[fd00::1]:9000``). More than one ``:`` outside brackets is read
        as a bare IPv6 address, and anything that is not one
        (``bucket:9000:1``) is not private.

        Args:
            endpoint (str): The endpoint, as ``STORAGE_ENDPOINT`` holds it.

        Returns:
            bool: ``True`` for a private host, ``False`` for anything with
            a dot that is not a private IP (a public DNS name).
        """
        value = endpoint.strip().lower().split("://", 1)[-1].split("/", 1)[0]
        bare_ipv6: bool = False
        if value.startswith("["):
            host = value[1:].split("]", 1)[0]
        elif value.count(":") == 1:
            host = value.split(":", 1)[0]
        else:
            host = value
            bare_ipv6 = ":" in value
        address = _parse_ip_host(host)
        if address is None:
            return not bare_ipv6 and bool(host) and "." not in host
        return any(address in network for network in _PRIVATE_STORAGE_NETWORKS)

    def private_plain_http_allowed(self) -> bool:
        """Whether ``STORAGE_SECURE=False`` is the split-endpoint shape.

        Plain HTTP between the app and the bucket is a legitimate
        production setup when the bucket is only reachable on a private
        network (``STORAGE_ENDPOINT=bucket:9000`` inside a compose
        network) and clients only ever see presigned URLs signed for an
        HTTPS public host. All three must hold:

        * ``STORAGE_ENDPOINT`` is private (:meth:`is_private_endpoint`);
        * ``STORAGE_PUBLIC_ENDPOINT`` is set;
        * the public scheme is HTTPS — ``STORAGE_PUBLIC_SECURE=True``, or
          ``None`` with an ``https://`` public endpoint (what
          ``AsyncMinIOClient`` resolves the same way).

        Returns:
            bool: ``True`` when plain HTTP is confined to the private hop.
        """
        public = self.STORAGE_PUBLIC_ENDPOINT
        if not public or not self.is_private_endpoint(self.STORAGE_ENDPOINT):
            return False
        if self.STORAGE_PUBLIC_SECURE is not None:
            return self.STORAGE_PUBLIC_SECURE
        return public.strip().lower().startswith("https://")

    def disabled_integrations(self) -> list[str]:
        """Append ``"storage"`` when ``STORAGE_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"storage"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.STORAGE_ENABLED:
            disabled.append("storage")
        return disabled


class MinIOSettings(StorageSettings):
    """Deprecated name of :class:`StorageSettings`.

    Composing it (or instantiating it directly) emits a
    :class:`~tempest_fastapi_sdk.core.deprecation.TempestDeprecationWarning`
    naming the release that removes it; switch the base to
    :class:`StorageSettings`.
    The environment variables need no change — ``MINIO_*`` keeps working
    on both classes — and the ``MINIO_*`` attributes below keep code that
    reads ``settings.MINIO_ENDPOINT`` working until it moves to the
    ``STORAGE_*`` attributes.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Warn when a class lists ``MinIOSettings`` as a direct base.

        Only direct bases warn, so a subclass of an already-composed
        ``Settings`` does not repeat the warning.

        Args:
            **kwargs (Any): Class-creation keyword arguments, forwarded
                to the parent hook.
        """
        super().__init_subclass__(**kwargs)
        if MinIOSettings in cls.__bases__:
            warn_deprecated(
                find_deprecation("tempest_fastapi_sdk.settings", "MinIOSettings"),
                stacklevel=_MINIO_SUBCLASS_STACKLEVEL,
                detail=(
                    f"{cls.__name__}: compose StorageSettings instead. "
                    f"MINIO_* environment variables keep working."
                ),
            )

    def model_post_init(self, context: object, /) -> None:
        """Warn when ``MinIOSettings`` itself is instantiated.

        Args:
            context (object): Pydantic's post-init context, forwarded.
        """
        super().model_post_init(context)
        if type(self) is MinIOSettings:
            warn_deprecated(
                find_deprecation("tempest_fastapi_sdk.settings", "MinIOSettings"),
                stacklevel=_MINIO_INSTANCE_STACKLEVEL,
                detail="MINIO_* environment variables keep working.",
            )

    @property
    def MINIO_ENDPOINT(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_ENDPOINT`.

        Returns:
            str: The storage endpoint.
        """
        return self.STORAGE_ENDPOINT

    @property
    def MINIO_ACCESS_KEY(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_ACCESS_KEY`.

        Returns:
            str: The access key.
        """
        return self.STORAGE_ACCESS_KEY

    @property
    def MINIO_SECRET_KEY(self) -> SecretStr:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_SECRET_KEY`.

        Returns:
            SecretStr: The secret key, masked like the field it reads.
        """
        return self.STORAGE_SECRET_KEY

    @property
    def MINIO_SECURE(self) -> bool:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_SECURE`.

        Returns:
            bool: Whether the endpoint uses HTTPS.
        """
        return self.STORAGE_SECURE

    @property
    def MINIO_REGION(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_REGION`.

        Returns:
            str: The S3 region.
        """
        return self.STORAGE_REGION

    @property
    def MINIO_DEFAULT_BUCKET(self) -> str:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_DEFAULT_BUCKET`.

        Returns:
            str: The default bucket.
        """
        return self.STORAGE_DEFAULT_BUCKET

    @property
    def MINIO_PUBLIC_ENDPOINT(self) -> str | None:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_PUBLIC_ENDPOINT`.

        Returns:
            str | None: The public endpoint, or ``None``.
        """
        return self.STORAGE_PUBLIC_ENDPOINT

    @property
    def MINIO_PUBLIC_SECURE(self) -> bool | None:  # noqa: N802
        """Deprecated read of :attr:`StorageSettings.STORAGE_PUBLIC_SECURE`.

        Returns:
            bool | None: HTTPS for the public endpoint, or ``None``.
        """
        return self.STORAGE_PUBLIC_SECURE
