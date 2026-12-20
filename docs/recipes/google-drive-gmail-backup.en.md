---
description: "Use to store backups in folders on a personal Gmail Google Drive via OAuth 2.0 (`OAuthRefreshTokenProvider` and `make_google_drive_connect_router`)."
---

# Backup to Google Drive with Gmail

Your service needs to store backups (for example, `<machine>/<target>/<date>.tar.gz`)
in the Google Drive of a **personal Gmail** account. The
[Google Drive (uploads)](google-drive.md) recipe uses a service account, which
does not fit here: according to the
[Drive API error-handling guide](https://developers.google.com/workspace/drive/api/guides/handle-errors)
and the [Shared drives overview](https://developers.google.com/workspace/drive/api/guides/about-shareddrives),
service accounts have no storage quota and cannot own files on My Drive, and
rely on a Shared Drive (a Google Workspace feature). On a personal Gmail
account the upload is therefore expected to fail for lack of quota — this comes
from Google's documentation and was **not measured** in this repository.

The path for Gmail is **user OAuth 2.0**: the account owner authorizes once,
your service stores the refresh token encrypted wherever it prefers, and
`OAuthRefreshTokenProvider` refreshes the access token automatically.

```bash
uv add "tempest-fastapi-sdk[upload,google-drive]>=1.4.0"
```

## What this recipe uses

| Piece | What it solves |
| --- | --- |
| `OAuthRefreshTokenProvider` | Exchanges the refresh token for an access token, caches it with a refresh margin and serializes concurrent calls |
| `GoogleDriveAuthRevokedException` | Maps `invalid_grant` (revoked or expired token) to `status_code = 502` and `code = "GOOGLE_DRIVE_AUTH_REVOKED"` |
| `build_google_drive_authorize_url` | Builds the URL with `access_type=offline`, `prompt=consent` and the default `drive.file` scope |
| `exchange_google_drive_code` | Exchanges the callback `code` for `OAuthTokens` with PKCE (`code_verifier`) support and redacted errors |
| `make_google_drive_connect_router` | Optional `GET /connect` → Google → `GET /callback` router with `state` validation and PKCE |
| `create_folder`, `find_folder`, `ensure_folder_path`, `list_children`, `upload(..., parent_id=...)` | Creates and traverses backup folders on `GoogleDriveClient` |

## Step 1 — Set up the Google Cloud project

1. Open the [Google Cloud Console](https://console.cloud.google.com/), create
   or select a project and note its **project ID**.
2. Under **APIs & Services → Library**, search for **Google Drive API** and
   click **Enable**.
3. Configure the **OAuth consent screen** following the official
   [Configure OAuth consent](https://developers.google.com/workspace/guides/configure-oauth-consent)
   guide:
   - Choose user type **External** (required for `@gmail.com` accounts).
   - Fill in app name, support email and developer contact email.
   - Add the minimal scope `https://www.googleapis.com/auth/drive.file`, which
     limits access to files created or opened by the app as described in
     [Drive API-specific authorization](https://developers.google.com/workspace/drive/api/guides/api-specific-auth).
4. Under **APIs & Services → Credentials → Create credentials → OAuth client
   ID**:
   - Choose **Web application**.
   - Under **Authorized redirect URIs**, register your exact callback URL, for
     example `https://panel.example.com/api/drive/callback` (or
     `http://127.0.0.1:8000/api/drive/callback` in local development).
   - Copy the **Client ID** and **Client Secret**.

!!! warning "Publish the app so the refresh token does not expire in 7 days"
    Google's official [OAuth 2.0 documentation](https://developers.google.com/identity/protocols/oauth2)
    states that projects with publishing status **Testing** issue refresh tokens
    that expire after **7 days**. For an ongoing backup service, switch the
    consent screen publishing status to **In production**. This rule comes from
    Google's documentation and was **not measured** against a real account in
    this repository.


## Step 2 — Expose the connect flow (`GET /connect` and `GET /callback`)

The SDK **does not persist** the refresh token. The optional
`make_google_drive_connect_router` handles CSRF `state` (in an `HttpOnly`
cookie verified in constant time), PKCE `S256` (`code_challenge` /
`code_verifier`) and the `access_type=offline` / `prompt=consent` parameters
documented in Google's
[OAuth 2.0 for Web Server Applications](https://developers.google.com/identity/protocols/oauth2/web-server)
guide. Once Google returns the tokens, the router calls your
`on_tokens(tokens)` callback so your service can store `tokens.refresh_token`
encrypted.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api.oauth import OAuthTokens
from tempest_fastapi_sdk.integrations.storage.google_drive import (
    make_google_drive_connect_router,
)

app: FastAPI = FastAPI()
register_exception_handlers(app)


async def save_drive_tokens(tokens: OAuthTokens) -> None:
    """Persist tokens.refresh_token encrypted in your vault or database."""
    if tokens.refresh_token is None:
        raise RuntimeError("Refresh token missing from Google's response.")
    print("Drive connected; granted scope:", tokens.scope)


drive_connect_router = make_google_drive_connect_router(
    client_id="YOUR_CLIENT_ID.apps.googleusercontent.com",
    client_secret="YOUR_CLIENT_SECRET",
    redirect_uri="https://panel.example.com/api/drive/callback",
    on_tokens=save_drive_tokens,
    prefix="/api/drive",
)
app.include_router(drive_connect_router)
```

Piece by piece:

- **Default `drive.file` scope:** the router requests only
  `https://www.googleapis.com/auth/drive.file`. To ask for a broader scope,
  pass `scopes=(DRIVE_SCOPE,)` explicitly.
- **Protect the route in your service:** mount the router behind your app's
  admin authentication (`app.include_router(..., dependencies=[...])`).
- **No tokens in the HTTP response:** without `success_redirect_url`,
  `GET /callback` returns `{"connected": true, "scope": "..."}`. With
  `success_redirect_url`, it redirects with `303`.
- **Local HTTP development:** `cookie_secure` defaults to `True`; set
  `cookie_secure=False` only on `http://127.0.0.1` during local testing.
- **Re-consent without `refresh_token`:** if Google omits `refresh_token`, the
  router raises `GoogleDriveException` (`reason="missing_refresh_token"`).
  Revoke the app's previous access in the Google account and reconnect.

??? tip "Build the URL and exchange `code` without the router"
    If your service already owns the callback routes, call the helpers directly:

    ```python
    import httpx

    from tempest_fastapi_sdk.api.oauth import OAuthTokens, generate_oauth_state
    from tempest_fastapi_sdk.integrations.storage.google_drive import (
        build_google_drive_authorize_url,
        exchange_google_drive_code,
        generate_pkce_pair,
    )


    def start_connect() -> tuple[str, str, str]:
        """Return (url, state, code_verifier) to begin the consent flow."""
        state: str = generate_oauth_state()
        pkce = generate_pkce_pair()
        url: str = build_google_drive_authorize_url(
            client_id="YOUR_CLIENT_ID.apps.googleusercontent.com",
            redirect_uri="https://panel.example.com/api/drive/callback",
            state=state,
            code_challenge=pkce.challenge,
        )
        return url, state, pkce.verifier


    async def finish_connect(code: str, code_verifier: str) -> OAuthTokens:
        """Exchange the authorization code for OAuthTokens with PKCE."""
        async with httpx.AsyncClient(timeout=30.0) as http:
            return await exchange_google_drive_code(
                code=code,
                client_id="YOUR_CLIENT_ID.apps.googleusercontent.com",
                client_secret="YOUR_CLIENT_SECRET",
                redirect_uri="https://panel.example.com/api/drive/callback",
                http_client=http,
                code_verifier=code_verifier,
            )
    ```

## Step 3 — Configure the settings

`GoogleDriveSettings` supports both modes without renaming any existing
environment variable. The default stays `"service_account"`.

| Variable | What it is |
| --- | --- |
| `GOOGLE_DRIVE_AUTH` | `"service_account"` (default) or `"oauth"` |
| `GOOGLE_DRIVE_OAUTH_CLIENT_ID` | Web application Client ID from Google Cloud |
| `GOOGLE_DRIVE_OAUTH_CLIENT_SECRET` | Client Secret (`SecretStr`, masked in `repr` and `model_dump`) |
| `GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN` | Refresh token obtained in Step 2 (`SecretStr`) |
| `GOOGLE_DRIVE_FOLDER_ID` | ID of a root folder **created by the app itself** (see the warning below) |

```bash
GOOGLE_DRIVE_AUTH=oauth
GOOGLE_DRIVE_OAUTH_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
GOOGLE_DRIVE_OAUTH_CLIENT_SECRET=GOCSPX-...
GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN=1//0g...
GOOGLE_DRIVE_FOLDER_ID=1AbCdEfGhIjKlMnOp
```

!!! warning "With `drive.file`, the app must create the backup root"
    The `drive.file` scope grants **per-file** access: only to what the app
    itself created or opened, according to the
    [Drive scopes documentation](https://developers.google.com/workspace/drive/api/guides/api-specific-auth).
    A folder created by hand in Drive is therefore not expected to be visible
    to the app, and listing or writing into it is expected to fail — an
    expectation from the docs, **not measured** in this repository. Create the
    root from the app: `ensure_folder_path` without `root_id` creates the folder
    at the root of My Drive, and the `id` it returns is what goes into
    `GOOGLE_DRIVE_FOLDER_ID`. To use a folder that already exists, request the
    broader `https://www.googleapis.com/auth/drive` scope by explicit parameter
    (`scopes=`).

## Step 4 — Write backups into folders (`<machine>/<target>/<file>`)

Use `ensure_folder_path` to ensure the folder hierarchy idempotently (the
second call performs zero `POST` creation requests) and pass `parent_id=` to
`GoogleDriveClient.upload`. Folder creation and search follow Google's official
guides on [creating folders](https://developers.google.com/workspace/drive/api/guides/folder),
[search query terms](https://developers.google.com/workspace/drive/api/guides/ref-search-terms)
and the [`files` REST reference](https://developers.google.com/workspace/drive/api/reference/rest/v3/files).

```python
import asyncio
from collections.abc import AsyncIterator

import httpx

from tempest_fastapi_sdk.exceptions import GoogleDriveAuthRevokedException
from tempest_fastapi_sdk.integrations.storage.google_drive import (
    GoogleDriveClient,
    GoogleDriveFile,
    GoogleDriveUploadStorage,
    OAuthRefreshTokenProvider,
)
from tempest_fastapi_sdk.settings import GoogleDriveSettings


async def backup_stream() -> AsyncIterator[bytes]:
    """Yield the backup payload bytes."""
    yield b"backup-payload"


async def upload_backup(
    settings: GoogleDriveSettings,
    machine: str,
    target: str,
    filename: str,
) -> GoogleDriveFile:
    """Ensure tempest-backups/<machine>/<target>, created by the app, and upload the file."""
    async with httpx.AsyncClient(timeout=60.0) as http:
        provider = OAuthRefreshTokenProvider(
            client_id=settings.GOOGLE_DRIVE_OAUTH_CLIENT_ID,
            client_secret=settings.GOOGLE_DRIVE_OAUTH_CLIENT_SECRET.get_secret_value(),
            refresh_token=settings.GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN.get_secret_value(),
            http_client=http,
        )
        client = GoogleDriveClient(token_provider=provider, http_client=http)
        folder: GoogleDriveFile = await client.ensure_folder_path(
            ["tempest-backups", machine, target],
        )
        return await client.upload(
            backup_stream(),
            metadata={"name": filename},
            content_type="application/gzip",
            parent_id=folder.id,
        )


async def upload_with_settings_factory(settings: GoogleDriveSettings) -> None:
    """Alternative that builds the UploadUtils-compatible backend."""
    storage: GoogleDriveUploadStorage = GoogleDriveUploadStorage.from_settings(settings)
    try:
        children: list[GoogleDriveFile] = await storage.client.list_children(
            settings.GOOGLE_DRIVE_FOLDER_ID
        )
        print("items in root:", len(children))
    except GoogleDriveAuthRevokedException:
        print("Authorization expired or revoked: reconnect Google Drive.")
    finally:
        await storage.aclose()


async def main() -> None:
    """Example entrypoint."""
    settings = GoogleDriveSettings()
    uploaded = await upload_backup(settings, "srv-01", "postgres", "2026-12-20.tar.gz")
    print("backup saved:", uploaded.id, uploaded.web_view_link)


if __name__ == "__main__":
    asyncio.run(main())
```

When the refresh token is revoked or expired (`invalid_grant`), the provider
raises `GoogleDriveAuthRevokedException` (`502`,
`code="GOOGLE_DRIVE_AUTH_REVOKED"`), a subclass of `GoogleDriveException`, with
an actionable message instructing you to reconnect Google Drive. Neither
`client_secret`, `refresh_token` nor `access_token` ever appears in `repr`,
logs or exception messages.

## Manual test checklist against real Google

This repository's automated tests use `httpx.MockTransport` with no network
access. The checklist below was **not executed** against real Google in this
repository; use it when validating a real Gmail account:

1. In the Google Cloud Console, enable the **Google Drive API**, configure the
   OAuth consent screen as **External** with the `drive.file` scope, publish
   the app (**In production**) and create a **Web application** OAuth client
   with redirect URI `http://127.0.0.1:8000/api/drive/callback`.
2. Run a local FastAPI app with `make_google_drive_connect_router(..., cookie_secure=False)`
   and an `on_tokens` callback that saves the `refresh_token` locally.
3. Visit `http://127.0.0.1:8000/api/drive/connect`, consent with your Gmail
   account and confirm `on_tokens` received a non-empty `refresh_token`.
4. Set `GOOGLE_DRIVE_AUTH=oauth` with the other variables and create the root
   from the app: `ensure_folder_path(["test-backups"])`; the returned `id` goes
   into `GOOGLE_DRIVE_FOLDER_ID`. Also check that a folder created by hand in
   Drive is not visible to the app (the Step 3 warning).
5. Call `ensure_folder_path(["test-backups", "test-machine", "test-target"])`
   twice in a row and confirm in Drive that only one folder tree exists.
6. Upload a small file with `upload(..., parent_id=folder.id)` and verify via
   `list_children(folder.id)` that it sits inside the subfolder.
7. Optional: revoke the app's access at `https://myaccount.google.com/permissions`
   and run a call with a fresh `OAuthRefreshTokenProvider` to confirm
   `invalid_grant` raises `GoogleDriveAuthRevokedException`.

## Recap

- According to Google's docs, service accounts have no storage quota on a
  personal Gmail account's My Drive; use user OAuth 2.0 (`GOOGLE_DRIVE_AUTH=oauth`).
- With `drive.file`, create the backup root from the app itself.
- Publish the app (**In production**) on the consent screen so refresh tokens
  do not expire after 7 days in *Testing* mode.
- The default scope is `https://www.googleapis.com/auth/drive.file`; broader
  scopes must be passed explicitly.
- `make_google_drive_connect_router` delivers tokens to `on_tokens` with CSRF
  `state` and PKCE checks; the SDK does not persist the token.
- `ensure_folder_path` is idempotent and `upload(..., parent_id=...)` writes
  directly into the subfolder.
- `invalid_grant` becomes `GoogleDriveAuthRevokedException` (`502`,
  `code="GOOGLE_DRIVE_AUTH_REVOKED"`).
