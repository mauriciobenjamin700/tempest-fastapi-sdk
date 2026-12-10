"""Web push, Firebase and combined push settings mixins."""

from __future__ import annotations

from typing import Self

from pydantic import Field, SecretStr, model_validator

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    FirebaseKwargs,
    WebPushKwargs,
)
from tempest_fastapi_sdk.utils.vapid import check_vapid_subject


class WebPushSettings(BaseAppSettings):
    """Web Push / VAPID configuration.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.webpush.WebPushDispatcher`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        VAPID_PUBLIC_KEY (str): URL-safe base64 VAPID public key.
            Default: ``""``.
        VAPID_PRIVATE_KEY (SecretStr): URL-safe base64 VAPID private key.
            Default: ``""``.
        VAPID_SUBJECT (str): ``mailto:`` / ``https://`` contact in the VAPID
            JWT. Default: ``"mailto:admin@example.com"``. Checked when
            ``VAPID_PRIVATE_KEY`` is set (see :meth:`_check_vapid_subject`).
        WEBPUSH_DEFAULT_TTL_SECONDS (int): Default TTL for outgoing
            notifications. Default: ``86400``.
    """

    VAPID_PUBLIC_KEY: str = Field(
        default="",
        title="VAPID public key",
        description="URL-safe base64 VAPID public key.",
        examples=["", "BNc8R7r2…"],
    )
    VAPID_PRIVATE_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="VAPID private key",
        description="URL-safe base64 VAPID private key.",
        examples=["", "kQ9p3F…"],
    )
    VAPID_SUBJECT: str = Field(
        default="mailto:admin@example.com",
        title="VAPID subject (`sub` claim)",
        description=(
            "``mailto:`` or ``https://`` contact URL advertised in the VAPID JWT."
        ),
        examples=["mailto:admin@example.com", "https://example.com/contact"],
    )
    WEBPUSH_DEFAULT_TTL_SECONDS: int = Field(
        default=86_400,
        ge=0,
        title="Default push TTL (seconds)",
        description=(
            "Default TTL applied to outgoing notifications when the "
            "caller doesn't override."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )

    @model_validator(mode="after")
    def _check_vapid_subject(self) -> Self:
        """Refuse a ``VAPID_SUBJECT`` the push signature would reject.

        Checked only when ``VAPID_PRIVATE_KEY`` is set, which is when push is
        on (:attr:`webpush_enabled`); with no key nothing is signed. Without
        this check an e-mail missing its ``mailto:`` prefix loads fine and
        every push fails later with ``py_vapid``'s ``Missing 'sub' from
        claims``, a message about an absent setting (#791).

        Returns:
            Self: The settings, unchanged.

        Raises:
            ValueError: When the subject is not ``mailto:<email>`` nor
                ``https://<host>``; the settings fail to load.
        """
        if self.VAPID_PRIVATE_KEY.get_secret_value():
            check_vapid_subject(self.VAPID_SUBJECT)
        return self

    def webpush_kwargs(self) -> WebPushKwargs:
        """Map these settings onto :class:`WebPushDispatcher` kwargs.

        The **public** key is advertised to browser clients, not passed
        to the dispatcher, so it is intentionally omitted here.

        Returns:
            WebPushKwargs: Keyword arguments ready to splat into
            ``WebPushDispatcher(**settings.webpush_kwargs())``.
        """
        return {
            "vapid_private_key": self.VAPID_PRIVATE_KEY.get_secret_value(),
            "vapid_subject": self.VAPID_SUBJECT,
            "ttl_seconds": self.WEBPUSH_DEFAULT_TTL_SECONDS,
        }

    @property
    def webpush_enabled(self) -> bool:
        """Whether Web Push dispatch is configured.

        Dispatch needs a signing key; with an empty ``VAPID_PRIVATE_KEY``
        (the dev default) subscribe/unsubscribe still work but sending is
        skipped. Use this to gate notify calls.

        Named for its channel: up to 0.352.0 it was ``enabled``, the same
        name :class:`FirebaseSettings` used for FCM, and a service composing
        both mixins without :class:`PushSettings` read whichever came first
        in the MRO (#742).

        Returns:
            bool: ``True`` when a VAPID private key is set.
        """
        return bool(self.VAPID_PRIVATE_KEY.get_secret_value())


class FirebaseSettings(BaseAppSettings):
    """Firebase Admin credentials for ID token verification.

    Mirrors the constructor arguments of
    :class:`tempest_fastapi_sdk.auth.FirebaseAuth`.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    ``FIREBASE_CREDENTIALS_JSON`` and ``FIREBASE_CREDENTIALS_PATH``
    describe the same service account through different channels: the
    file is the usual local shape, the inline JSON is what a deployment
    without a mounted volume injects. When both are set the inline JSON
    wins, matching :class:`~tempest_fastapi_sdk.auth.FirebaseAuth`.
    Leaving both empty falls back to the environment's
    application-default credential.

    Attributes:
        FIREBASE_PROJECT_ID (str): Firebase project id. Optional when the
            service account already carries it. Default: ``""``.
        FIREBASE_CREDENTIALS_PATH (str): Path to a service-account JSON
            file. Default: ``""``.
        FIREBASE_CREDENTIALS_JSON (SecretStr): The service-account JSON inline.
            Default: ``""``.
        FIREBASE_ENABLED (bool): Kill-switch for the whole integration.
            ``False`` makes :attr:`enabled` answer ``False`` whatever the
            credentials say (so push wiring gated on it builds no FCM
            transport), lists ``"firebase"`` in
            :meth:`disabled_integrations`, and makes
            :meth:`firebase_kwargs` build a ``FirebaseAuth`` that never
            initializes an app and refuses every verification with
            ``IntegrationDisabledException`` (``503``). Default: ``True``.
    """

    FIREBASE_ENABLED: bool = Field(
        default=True,
        title="Firebase integration enabled",
        description=(
            "Kill-switch for Firebase (ID token verification and FCM push). "
            "``false`` reports the integration as off even with credentials "
            "set: push is discarded and verification answers ``503 "
            "INTEGRATION_DISABLED``."
        ),
        examples=[True, False],
    )
    FIREBASE_PROJECT_ID: str = Field(
        default="",
        title="Firebase project id",
        description=(
            "Firebase project the ID tokens are issued for. Optional when "
            "the service account already carries it."
        ),
        examples=["", "my-app-3f21c"],
    )
    FIREBASE_CREDENTIALS_PATH: str = Field(
        default="",
        title="Service account file",
        description="Filesystem path to the service-account JSON file.",
        examples=["", "credentials.json", "/run/secrets/firebase.json"],
    )
    FIREBASE_CREDENTIALS_JSON: SecretStr = Field(
        default=SecretStr(""),
        title="Service account JSON (inline)",
        description=(
            "The service-account JSON itself, for deployments that inject "
            "it as an environment variable instead of mounting a file."
        ),
        examples=["", '{"type": "service_account", "project_id": "..."}'],
    )

    def firebase_kwargs(self) -> FirebaseKwargs:
        """Map these settings onto :class:`FirebaseAuth` kwargs.

        Empty strings are dropped rather than forwarded, so an unset
        variable leaves the corresponding constructor default in place
        instead of configuring an empty path.

        With ``FIREBASE_ENABLED`` off the result is ``{"enabled": False}``
        and nothing else: the credentials are not forwarded, so the
        ``FirebaseAuth`` it builds never initializes an app (nor falls
        back to an application-default credential) and refuses every
        verification with ``IntegrationDisabledException``.

        Returns:
            FirebaseKwargs: Keyword arguments ready to splat into
            ``FirebaseAuth(**settings.firebase_kwargs())``.
        """
        if not self.FIREBASE_ENABLED:
            return {"enabled": False}
        kwargs: FirebaseKwargs = {}
        credentials_json: str = self.FIREBASE_CREDENTIALS_JSON.get_secret_value()
        if credentials_json:
            kwargs["credentials_json"] = credentials_json
        if self.FIREBASE_CREDENTIALS_PATH:
            kwargs["credentials_path"] = self.FIREBASE_CREDENTIALS_PATH
        if self.FIREBASE_PROJECT_ID:
            kwargs["project_id"] = self.FIREBASE_PROJECT_ID
        return kwargs

    @property
    def firebase_enabled(self) -> bool:
        """Whether Firebase is switched on and has an explicit service account.

        ``False`` when ``FIREBASE_ENABLED`` is off, whatever the
        credentials say. With the flag on, ``False`` does **not** mean
        verification is impossible: an application-default credential
        (``GOOGLE_APPLICATION_CREDENTIALS`` or the metadata server on
        Google infrastructure) still works. Use this to gate wiring in
        projects that must run without Firebase at all.

        Named for its channel: up to 0.352.0 it was ``enabled``, shared with
        :class:`WebPushSettings` (#742).

        Returns:
            bool: ``True`` when ``FIREBASE_ENABLED`` is on and a
            credentials path or inline JSON is set.
        """
        return self.FIREBASE_ENABLED and bool(
            self.FIREBASE_CREDENTIALS_JSON.get_secret_value()
            or self.FIREBASE_CREDENTIALS_PATH
        )

    def disabled_integrations(self) -> list[str]:
        """Append ``"firebase"`` when ``FIREBASE_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"firebase"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.FIREBASE_ENABLED:
            disabled.append("firebase")
        return disabled


class PushSettings(WebPushSettings, FirebaseSettings):
    """Every variable a service delivering to browsers *and* phones needs.

    Composing :class:`WebPushSettings` and :class:`FirebaseSettings` by
    hand works too: each half answers through its own name
    (:attr:`~WebPushSettings.webpush_enabled`,
    :attr:`~FirebaseSettings.firebase_enabled`). This class adds the
    question neither half can answer — ``enabled``, "can this service push
    at all" — plus :attr:`web_enabled` / :attr:`mobile_enabled`, the
    platform names the push recipe uses.

    Attributes:
        VAPID_PUBLIC_KEY (str): Inherited from :class:`WebPushSettings`.
        VAPID_PRIVATE_KEY (SecretStr): Inherited from :class:`WebPushSettings`.
        VAPID_SUBJECT (str): Inherited from :class:`WebPushSettings`.
        WEBPUSH_DEFAULT_TTL_SECONDS (int): Inherited from
            :class:`WebPushSettings`.
        FIREBASE_PROJECT_ID (str): Inherited from
            :class:`FirebaseSettings`.
        FIREBASE_CREDENTIALS_PATH (str): Inherited from
            :class:`FirebaseSettings`.
        FIREBASE_CREDENTIALS_JSON (SecretStr): Inherited from
            :class:`FirebaseSettings`.
    """

    @property
    def web_enabled(self) -> bool:
        """Whether Web Push dispatch is configured.

        Returns:
            bool: ``True`` when a VAPID private key is set.
        """
        return self.webpush_enabled

    @property
    def mobile_enabled(self) -> bool:
        """Whether Firebase is switched on and has an explicit service account.

        ``False`` when ``FIREBASE_ENABLED`` is off. With the flag on,
        ``False`` does not mean FCM is impossible — an
        application-default credential still works. It means this process
        was not handed one explicitly.

        Returns:
            bool: ``True`` when ``FIREBASE_ENABLED`` is on and a
            credentials path or inline JSON is set.
        """
        return self.firebase_enabled

    @property
    def enabled(self) -> bool:
        """Whether the service can push to at least one platform.

        Returns:
            bool: ``True`` when either half is configured.
        """
        return self.web_enabled or self.mobile_enabled
