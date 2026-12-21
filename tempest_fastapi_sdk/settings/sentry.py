"""Settings mixin for the Sentry error and performance monitoring client.

Kept in its own module, as :mod:`tempest_fastapi_sdk.settings.alerts` is, and
re-exported from :mod:`tempest_fastapi_sdk.settings` like every other mixin.
:func:`tempest_fastapi_sdk.core.init_sentry` reads it.
"""

from __future__ import annotations

from pydantic import Field

from tempest_fastapi_sdk.settings.base import BaseAppSettings


class SentrySettings(BaseAppSettings):
    """Where the Sentry events go and how much of the traffic is sampled.

    One mixin shared by the API and its workers, so every process of a
    service reports with the same DSN, environment and sample rates. Each
    attribute below is also the name of the environment variable that sets
    it (matched case-sensitively, no prefix) — the same names ``sentry-sdk``
    itself reads for the DSN and the environment.

    An empty ``SENTRY_DSN`` leaves Sentry off:
    :func:`~tempest_fastapi_sdk.core.init_sentry` returns without importing
    ``sentry-sdk``, so development needs neither the package nor a project.

    Attributes:
        SENTRY_DSN (str): Project DSN. Empty turns Sentry off.
            Default: ``""``.
        SENTRY_ENVIRONMENT (str): Environment name shown in the Sentry
            panel. Empty leaves ``sentry-sdk``'s own default in place.
            Default: ``""``.
        SENTRY_TRACES_SAMPLE_RATE (float | None): Share of transactions
            traced, from ``0.0`` to ``1.0``. ``None`` leaves tracing off.
            Default: ``None``.
        SENTRY_PROFILES_SAMPLE_RATE (float | None): Profiling sample rate,
            from ``0.0`` to ``1.0``. ``None`` leaves profiling off.
            Default: ``None``.
    """

    SENTRY_DSN: str = Field(
        default="",
        title="Sentry DSN",
        description="Project DSN. Empty leaves Sentry off in this process.",
        examples=["", "https://public@o0.ingest.sentry.io/0"],
    )
    SENTRY_ENVIRONMENT: str = Field(
        default="",
        title="Sentry environment",
        description=(
            "Environment name attached to every event. Empty keeps the "
            "sentry-sdk default."
        ),
        examples=["", "production", "staging"],
    )
    SENTRY_TRACES_SAMPLE_RATE: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        title="Sentry traces sample rate",
        description=(
            "Share of transactions traced, from 0.0 to 1.0. Unset leaves tracing off."
        ),
        examples=[None, 0.1, 1.0],
    )
    SENTRY_PROFILES_SAMPLE_RATE: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        title="Sentry profiles sample rate",
        description=(
            "Profiling sample rate, from 0.0 to 1.0. Unset leaves profiling off."
        ),
        examples=[None, 0.1, 1.0],
    )

    @property
    def sentry_configured(self) -> bool:
        """Whether a DSN is set, so :func:`init_sentry` turns Sentry on.

        Returns:
            bool: ``True`` when ``SENTRY_DSN`` is not empty.
        """
        return bool(self.SENTRY_DSN)


__all__: list[str] = ["SentrySettings"]
