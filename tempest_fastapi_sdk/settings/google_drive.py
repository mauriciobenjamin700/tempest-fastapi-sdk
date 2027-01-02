"""Settings mixin for the Google Drive upload backend.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`,
which is already several thousand lines long. Re-exported from
:mod:`tempest_fastapi_sdk.settings` like every other mixin.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class GoogleDriveStorageKwargs(TypedDict, closed=True):
    """Keyword arguments for ``GoogleDriveUploadStorage.from_service_account``.

    Returned by :meth:`GoogleDriveSettings.google_drive_kwargs`, typed so the
    splat is checked against the factory's signature.

    Attributes:
        folder_id (str): ``GOOGLE_DRIVE_FOLDER_ID``.
        credentials_path (str | None): ``GOOGLE_DRIVE_CREDENTIALS_PATH``, or
            ``None`` when unset.
        credentials_json (str | None): ``GOOGLE_DRIVE_CREDENTIALS_JSON``, or
            ``None`` when unset.
        drive_id (str | None): ``GOOGLE_DRIVE_DRIVE_ID``, or ``None`` when
            unset.
    """

    folder_id: str
    credentials_path: str | None
    credentials_json: str | None
    drive_id: str | None


class GoogleDriveOAuthStorageKwargs(TypedDict, closed=True):
    """Keyword arguments for ``GoogleDriveUploadStorage.from_oauth``.

    Returned by :meth:`GoogleDriveSettings.google_drive_oauth_kwargs`, typed
    so the splat is checked against the factory's signature.

    Attributes:
        folder_id (str): ``GOOGLE_DRIVE_FOLDER_ID``.
        client_id (str): ``GOOGLE_DRIVE_OAUTH_CLIENT_ID``.
        client_secret (str): ``GOOGLE_DRIVE_OAUTH_CLIENT_SECRET``.
        refresh_token (str): ``GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN``.
        drive_id (str | None): ``GOOGLE_DRIVE_DRIVE_ID``, or ``None`` when
            unset.
    """

    folder_id: str
    client_id: str
    client_secret: str
    refresh_token: str
    drive_id: str | None


class GoogleDriveSettings(BaseAppSettings):
    """Service account and target folder of the Google Drive upload backend.

    Mirrors the arguments of
    :meth:`tempest_fastapi_sdk.integrations.storage.google_drive.GoogleDriveUploadStorage.from_service_account`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    ``GOOGLE_DRIVE_CREDENTIALS_JSON`` and ``GOOGLE_DRIVE_CREDENTIALS_PATH``
    describe the same service account through different channels, as in
    :class:`FirebaseSettings`: when both are set the inline JSON wins.

    Attributes:
        GOOGLE_DRIVE_AUTH (Literal["service_account", "oauth"]):
            Authentication mode. Defaults to ``"service_account"`` for
            backward compatibility.
        GOOGLE_DRIVE_CREDENTIALS_PATH (str): Path to the service-account JSON
            key file. Default: ``""``.
        GOOGLE_DRIVE_CREDENTIALS_JSON (SecretStr): The service-account JSON inline.
            Default: ``""``.
        GOOGLE_DRIVE_OAUTH_CLIENT_ID (str): OAuth 2.0 client ID for
            ``GOOGLE_DRIVE_AUTH="oauth"``. Default: ``""``.
        GOOGLE_DRIVE_OAUTH_CLIENT_SECRET (SecretStr): OAuth 2.0 client secret
            for ``GOOGLE_DRIVE_AUTH="oauth"``. Default: ``""``.
        GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN (SecretStr): Stored OAuth 2.0 refresh
            token for ``GOOGLE_DRIVE_AUTH="oauth"``. Default: ``""``.
        GOOGLE_DRIVE_FOLDER_ID (str): Id of the folder files are written
            into — the last path segment of the folder's URL. In
            ``service_account`` mode it must be shared with the account's
            ``client_email``. Default: ``""``.
        GOOGLE_DRIVE_DRIVE_ID (str): Id of the Shared Drive that holds the
            folder, when it lives in one. Optional: lookups then search that
            drive only instead of every drive the account can see.
            Default: ``""``.
    """

    GOOGLE_DRIVE_AUTH: Literal["service_account", "oauth"] = Field(
        default="service_account",
        title="Google Drive auth mode",
        description=(
            'Authentication mode: "service_account" (default) or "oauth" '
            "(user OAuth 2.0 refresh token for personal Gmail Drive)."
        ),
        examples=["service_account", "oauth"],
    )
    GOOGLE_DRIVE_CREDENTIALS_PATH: str = Field(
        default="",
        title="Google Drive service account file",
        description="Filesystem path to the service-account JSON key.",
        examples=["", "drive-sa.json", "/run/secrets/drive-sa.json"],
    )
    GOOGLE_DRIVE_CREDENTIALS_JSON: SecretStr = Field(
        default=SecretStr(""),
        title="Google Drive service account JSON (inline)",
        description=(
            "The service-account JSON key itself, for deployments that inject "
            "it as an environment variable instead of mounting a file. Wins "
            "over the file when both are set."
        ),
        examples=["", '{"type": "service_account", "client_email": "..."}'],
    )
    GOOGLE_DRIVE_OAUTH_CLIENT_ID: str = Field(
        default="",
        title="Google Drive OAuth client id",
        description="OAuth 2.0 client ID used when GOOGLE_DRIVE_AUTH is 'oauth'.",
        examples=["", "1234567890-abc.apps.googleusercontent.com"],
    )
    GOOGLE_DRIVE_OAUTH_CLIENT_SECRET: SecretStr = Field(
        default=SecretStr(""),
        title="Google Drive OAuth client secret",
        description="OAuth 2.0 client secret used when GOOGLE_DRIVE_AUTH is 'oauth'.",
        examples=["", "GOCSPX-..."],
    )
    GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN: SecretStr = Field(
        default=SecretStr(""),
        title="Google Drive OAuth refresh token",
        description=(
            "Stored OAuth 2.0 refresh token used when GOOGLE_DRIVE_AUTH is 'oauth'."
        ),
        examples=["", "1//0g..."],
    )
    GOOGLE_DRIVE_FOLDER_ID: str = Field(
        default="",
        title="Google Drive folder id",
        description=(
            "Folder uploads are written into, shared with the service "
            "account's client_email."
        ),
        examples=["", "1AbCdEfGhIjKlMnOpQrStUvWxYz"],
    )
    GOOGLE_DRIVE_DRIVE_ID: str = Field(
        default="",
        title="Google Drive Shared Drive id",
        description=(
            "Shared Drive that holds the folder, when it lives in one. Empty "
            "searches every drive the service account can see."
        ),
        examples=["", "0AbCdEfGhIjKlUk9PVA"],
    )

    @property
    def google_drive_configured(self) -> bool:
        """Whether the credentials of the selected ``GOOGLE_DRIVE_AUTH`` are set.

        ``oauth`` needs ``GOOGLE_DRIVE_OAUTH_CLIENT_ID``,
        ``GOOGLE_DRIVE_OAUTH_CLIENT_SECRET`` and
        ``GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN``; ``service_account`` needs
        ``GOOGLE_DRIVE_CREDENTIALS_PATH`` or ``GOOGLE_DRIVE_CREDENTIALS_JSON``.
        Lets a service turn the feature on only when it can authenticate,
        without repeating the rule that ``build_token_provider`` enforces by
        raising. It checks presence only: whether the values are valid shows
        up on the first token exchange. ``GOOGLE_DRIVE_FOLDER_ID`` is not
        part of it, because :meth:`GoogleDriveClient.from_settings` needs no
        folder.

        Returns:
            bool: ``True`` when the selected mode's credentials are filled.
        """
        if self.GOOGLE_DRIVE_AUTH == "oauth":
            return bool(
                self.GOOGLE_DRIVE_OAUTH_CLIENT_ID
                and self.GOOGLE_DRIVE_OAUTH_CLIENT_SECRET.get_secret_value()
                and self.GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN.get_secret_value()
            )
        return bool(
            self.GOOGLE_DRIVE_CREDENTIALS_PATH
            or self.GOOGLE_DRIVE_CREDENTIALS_JSON.get_secret_value()
        )

    def google_drive_kwargs(self) -> GoogleDriveStorageKwargs:
        """Map these settings onto ``GoogleDriveUploadStorage.from_service_account``.

        Empty strings become ``None`` so an unset variable leaves the
        factory's own handling in place::

            storage = GoogleDriveUploadStorage.from_service_account(
                **settings.google_drive_kwargs()
            )

        Returns:
            GoogleDriveStorageKwargs: ``folder_id``, ``credentials_path``,
            ``credentials_json`` and ``drive_id``.
        """
        return {
            "folder_id": self.GOOGLE_DRIVE_FOLDER_ID,
            "credentials_path": self.GOOGLE_DRIVE_CREDENTIALS_PATH or None,
            "credentials_json": (
                self.GOOGLE_DRIVE_CREDENTIALS_JSON.get_secret_value() or None
            ),
            "drive_id": self.GOOGLE_DRIVE_DRIVE_ID or None,
        }

    def google_drive_oauth_kwargs(self) -> GoogleDriveOAuthStorageKwargs:
        """Map these settings onto ``GoogleDriveUploadStorage.from_oauth``.

        Unwraps the ``SecretStr`` values so the splat works directly::

            storage = GoogleDriveUploadStorage.from_oauth(
                **settings.google_drive_oauth_kwargs()
            )

        Returns:
            GoogleDriveOAuthStorageKwargs: ``folder_id``, ``client_id``,
            ``client_secret``, ``refresh_token`` and ``drive_id``.
        """
        return {
            "folder_id": self.GOOGLE_DRIVE_FOLDER_ID,
            "client_id": self.GOOGLE_DRIVE_OAUTH_CLIENT_ID,
            "client_secret": (self.GOOGLE_DRIVE_OAUTH_CLIENT_SECRET.get_secret_value()),
            "refresh_token": (self.GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN.get_secret_value()),
            "drive_id": self.GOOGLE_DRIVE_DRIVE_ID or None,
        }


__all__: list[str] = [
    "GoogleDriveOAuthStorageKwargs",
    "GoogleDriveSettings",
    "GoogleDriveStorageKwargs",
]
