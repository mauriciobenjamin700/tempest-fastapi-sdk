"""Settings mixin for the Google Places API (New) v1 integration.

Kept in its own module rather than in :mod:`tempest_fastapi_sdk.settings.mixins`,
which is already several thousand lines long. Re-exported from
:mod:`tempest_fastapi_sdk.settings` and from the package root like every other
mixin.
"""

from __future__ import annotations

from typing import Final

from pydantic import Field, SecretStr
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings

DEFAULT_GOOGLE_PLACES_BASE_URL: Final[str] = "https://places.googleapis.com"
"""Default base URL of the Google Places API (New) v1."""


class GooglePlacesHTTPKwargs(TypedDict, closed=True):
    """Keyword arguments for ``google_places_http_client``.

    Returned by :meth:`GooglePlacesSettings.google_places_http_kwargs`, typed
    so the splat is checked against
    :func:`~tempest_fastapi_sdk.integrations.places.google_places.google_places_http_client`.

    Attributes:
        api_key (str): Google Cloud API key sent in ``X-Goog-Api-Key``
            (``GOOGLE_PLACES_API_KEY``).
        base_url (str): Google Places API root URL
            (``GOOGLE_PLACES_BASE_URL``).
        timeout (float): Per-request timeout in seconds
            (``GOOGLE_PLACES_TIMEOUT``).
    """

    api_key: str
    base_url: str
    timeout: float


class GooglePlacesSettings(BaseAppSettings):
    """Credentials, endpoint and kill-switch for Google Places API (New) v1.

    Mirrors the arguments of
    :func:`tempest_fastapi_sdk.integrations.places.google_places.google_places_http_client`.

    Each attribute below is also the name of the environment variable that
    sets it (matched case-sensitively, no prefix).

    Attributes:
        GOOGLE_PLACES_ENABLED (bool): Kill-switch for the Google Places
            integration. Setting it to ``False`` skips the production checks
            below and appends ``"google_places"`` to
            :meth:`disabled_integrations`. Default: ``True``.
        GOOGLE_PLACES_API_KEY (SecretStr): Google Cloud API key sent in the
            ``X-Goog-Api-Key`` header. Default: ``""``.
        GOOGLE_PLACES_BASE_URL (str): Root URL of the Google Places API (New)
            v1. Default: ``"https://places.googleapis.com"``.
        GOOGLE_PLACES_TIMEOUT (float): Per-request HTTP timeout in seconds.
            Must be positive and finite. Default: ``10.0``.
    """

    GOOGLE_PLACES_ENABLED: bool = Field(
        default=True,
        title="Google Places integration enabled",
        description=(
            "Kill-switch for Google Places. Setting false skips the production "
            "check that refuses an empty API key and lists 'google_places' in "
            "disabled_integrations()."
        ),
        examples=[True, False],
    )
    GOOGLE_PLACES_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Google Places API key",
        description=("Google Cloud API key sent in the X-Goog-Api-Key request header."),
        examples=["", "AIza..."],
    )
    GOOGLE_PLACES_BASE_URL: str = Field(
        default=DEFAULT_GOOGLE_PLACES_BASE_URL,
        title="Google Places API base URL",
        description=(
            "Root URL of the Google Places API (New) v1. Override only for a "
            "proxy or a local fixture server."
        ),
        examples=[DEFAULT_GOOGLE_PLACES_BASE_URL],
    )
    GOOGLE_PLACES_TIMEOUT: float = Field(
        default=10.0,
        gt=0.0,
        allow_inf_nan=False,
        title="Google Places request timeout (seconds)",
        description="Per-request timeout in seconds for Google Places calls.",
        examples=[10.0, 20.0],
    )

    def google_places_http_kwargs(self) -> GooglePlacesHTTPKwargs:
        """Map these settings onto :func:`google_places_http_client`.

        Intended to be splatted directly inside the application ``lifespan``::

            async with google_places_http_client(
                **settings.google_places_http_kwargs()
            ) as http:
                app.state.places = GooglePlacesClient(http)
                yield

        Returns:
            GooglePlacesHTTPKwargs: ``api_key``, ``base_url`` and ``timeout``.
        """
        return {
            "api_key": self.GOOGLE_PLACES_API_KEY.get_secret_value(),
            "base_url": self.GOOGLE_PLACES_BASE_URL,
            "timeout": self.GOOGLE_PLACES_TIMEOUT,
        }

    def production_violations(self) -> list[str]:
        """Refuse a production boot when Google Places is enabled without a key.

        Skipped when ``GOOGLE_PLACES_ENABLED`` is ``False``.

        Returns:
            list[str]: The parent's entries, plus violations when
            ``GOOGLE_PLACES_API_KEY`` or ``GOOGLE_PLACES_BASE_URL`` is empty
            while ``GOOGLE_PLACES_ENABLED`` is ``True``.
        """
        violations: list[str] = super().production_violations()
        if not self.GOOGLE_PLACES_ENABLED:
            return violations
        if not self.GOOGLE_PLACES_API_KEY.get_secret_value():
            violations.append(
                "GOOGLE_PLACES_API_KEY: empty while GOOGLE_PLACES_ENABLED is true"
            )
        if not self.GOOGLE_PLACES_BASE_URL:
            violations.append(
                "GOOGLE_PLACES_BASE_URL: empty while GOOGLE_PLACES_ENABLED is true"
            )
        return violations

    def disabled_integrations(self) -> list[str]:
        """Append ``"google_places"`` when ``GOOGLE_PLACES_ENABLED`` is off.

        Returns:
            list[str]: The parent's entries, plus ``"google_places"`` when off.
        """
        disabled: list[str] = super().disabled_integrations()
        if not self.GOOGLE_PLACES_ENABLED:
            disabled.append("google_places")
        return disabled


__all__: list[str] = [
    "DEFAULT_GOOGLE_PLACES_BASE_URL",
    "GooglePlacesHTTPKwargs",
    "GooglePlacesSettings",
]
