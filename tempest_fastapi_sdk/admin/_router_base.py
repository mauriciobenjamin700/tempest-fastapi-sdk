"""Constants and small helpers shared by the admin router modules.

Split out of ``admin/router.py`` (#1064). ``logger`` keeps the name
``tempest_fastapi_sdk.admin.router``, so the records the routes log stay
on the logger the docs name.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

if TYPE_CHECKING:
    pass


logger = logging.getLogger("tempest_fastapi_sdk.admin.router")

LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})

"""Hosts a browser treats as a secure context even over ``http://``.

The login page skips the plain-scheme warning on them: a ``Secure``
cookie works on ``http://localhost``, so local development is not the
proxy misconfiguration the warning names.
"""

ADMIN_MFA_THROTTLE_MAX_ATTEMPTS: int = 5

"""Wrong codes one admin principal may submit to ``/mfa`` per window.

The same budget ``make_auth_router`` applies to ``/auth/mfa/verify``.
"""

ADMIN_MFA_THROTTLE_WINDOW_SECONDS: int = 900

"""Length, in seconds, of the default admin ``/mfa`` failure window."""

ADMIN_LOGIN_THROTTLE_MAX_ATTEMPTS: int = 5

"""Password attempts one identifier may spend on ``/login`` per window.

The same budget ``make_auth_router`` applies to ``/auth/login``.
"""

ADMIN_LOGIN_IP_THROTTLE_MAX_ATTEMPTS: int = 20

"""Failed ``/login`` attempts one client IP may make per window.

Four identifiers' worth of the per-identifier budget: enough for a team
behind one office NAT to mistype, low enough that spraying one password
across a list of addresses stops after twenty.
"""

ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS: int = 900

"""Length, in seconds, of the default admin ``/login`` failure windows."""

ADMIN_SEARCH_MAX_QUERY_LENGTH: int = 200

"""Longest global-search term, in characters, that runs a query."""

ADMIN_SEARCH_MAX_TERMS: int = 8

"""Most words a global-search term may have and still run a query.

Every word becomes one escaped ``ILIKE`` per search field of every
searchable model, so the cap bounds the statement the search can build."""

ADMIN_SEARCH_RESULTS_PER_MODEL: int = 5

"""Rows the global search (``GET {prefix}/search``) lists per model.

The default of ``make_admin_router(search_results_per_model=...)``; the
model's own list, linked from each group, holds the rest."""

_TEMPLATES_DIR = Path(__file__).parent / "templates"

_STATIC_DIR = Path(__file__).parent / "static"

STYLESHEET_VERSION_LENGTH: int = 12

"""Hex characters of the stylesheet digest appended as ``?v=``."""


def _stylesheet_version() -> str:
    """Fingerprint the bundled ``admin.css`` for its URL.

    The stylesheet is served at a fixed path, so a browser that cached it
    kept the old rules after an SDK upgrade and drew the new markup with
    them. ``base.html`` appends this digest as ``?v=``; it changes exactly
    when the file does.

    Returns:
        str: The first :data:`STYLESHEET_VERSION_LENGTH` hex characters of
        the file's SHA-256.
    """
    digest = hashlib.sha256((_STATIC_DIR / "admin.css").read_bytes()).hexdigest()
    return digest[:STYLESHEET_VERSION_LENGTH]


_SCRIPTS_SUBPATH = "/_ssr"

"""Sub-path, under the admin prefix, where the bundled HTMX is served.

The admin mounts :func:`tempest_fastapi_sdk.ssr.assets.make_htmx_router`
here, so ``base.html`` loads ``{prefix}/_ssr/htmx.js`` from the
application itself instead of a CDN.
"""

# Max related rows loaded into a foreign-key <select>. Beyond this the
# dropdown would be unusable (Django switches to raw-id widgets); we cap
# and rely on the plain UUID input being acceptable for huge tables.
FK_OPTION_CAP = 1000


def _pluralize(value: int) -> str:
    """Return ``""`` when ``value`` is 1 and ``"s"`` otherwise.

    Args:
        value (int): The count.

    Returns:
        str: Plural suffix.
    """
    return "" if value == 1 else "s"


class _Pagination:
    """Tiny pagination payload exposed to templates."""

    def __init__(
        self,
        *,
        page: int,
        size: int,
        total: int | None,
        query_params: dict[str, str],
        estimated: bool = False,
        has_next: bool | None = None,
    ) -> None:
        """Initialize the pagination payload.

        Args:
            page (int): Current 1-indexed page.
            size (int): Page size.
            total (int | None): Total records; ``None`` when the list was
                not counted (``count_strategy="none"``).
            query_params (dict[str, str]): Other query parameters to
                preserve when rendering page links.
            estimated (bool): Whether ``total`` is PostgreSQL's estimate.
            has_next (bool | None): Whether a row exists past this page,
                known from fetching one row more than the page; ``None``
                derives it from an exact ``total``.
        """
        self.page: int = page
        self.size: int = size
        self.total: int | None = total
        self.estimated: bool = estimated
        self.pages: int = max(1, (total + size - 1) // size) if total else 1
        self.has_next: bool = page < self.pages if has_next is None else has_next
        self.show_nav: bool = (
            self.pages > 1 if has_next is None else page > 1 or has_next
        )
        self._query_params: dict[str, str] = query_params

    def query_for(self, page: int) -> str:
        """Encode the query string for ``page``.

        Args:
            page (int): The target page.

        Returns:
            str: An ``application/x-www-form-urlencoded`` query string.
        """
        params = {**self._query_params, "page": str(page)}
        return urlencode(params)
