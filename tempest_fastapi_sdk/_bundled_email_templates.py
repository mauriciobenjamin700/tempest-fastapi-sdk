"""Make every mailer of the process find the e-mail templates the SDK ships.

``EmailUtils`` lives in ``tempest-common``, which ships no template. The
activation and password-reset e-mails stay here, under ``auth/templates``, and
importing this module adds that directory to the lookup of
:meth:`tempest_common.email.EmailUtils.render_template`, after the project's own
``template_dir``.

Two imports reach it, so the registration holds whichever comes first:
:mod:`tempest_fastapi_sdk.utils.email` (the mailer) and
:mod:`tempest_fastapi_sdk.auth.locale` (the auth flow, which may receive a
mailer imported straight from ``tempest_common.email``). It loads neither a web
framework nor ``aiosmtplib`` nor Jinja2, which is why the default locale is
defined here and not in the ``auth`` package.
"""

from pathlib import Path

from tempest_common.email import register_bundled_templates

DEFAULT_AUTH_LOCALE: str = "pt-BR"
"""Locale used when no value is configured and nothing is negotiated."""

BUNDLED_EMAIL_TEMPLATES: Path = Path(__file__).resolve().parent / "auth" / "templates"
"""Root of the SDK's e-mail templates, one subdirectory per locale."""

register_bundled_templates(BUNDLED_EMAIL_TEMPLATES, default_locale=DEFAULT_AUTH_LOCALE)

__all__: list[str] = [
    "BUNDLED_EMAIL_TEMPLATES",
    "DEFAULT_AUTH_LOCALE",
]
