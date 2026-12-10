"""Choose the locale an error response is localized in.

The exception handlers used to read the locale from ``Accept-Language``
alone. A service whose users pick a language inside the app (stored on the
user, or attached to ``request.state`` by a middleware) answered errors in
the device's language instead of the chosen one. :data:`LocaleResolver`
lets the service name that source; :func:`make_locale_resolver` builds the
usual one.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request

from tempest_fastapi_sdk.exceptions.i18n import MessageCatalog

LocaleResolver = Callable[[Request], str | None]
"""Callable resolving the locale tag for a request, or ``None`` to fall back.

When passed to :func:`~tempest_fastapi_sdk.register_exception_handlers` (or
to the individual ``make_*_exception_handler`` factories), a non-empty tag
it returns wins over the request's ``Accept-Language`` header whenever the
configured :class:`~tempest_fastapi_sdk.exceptions.MessageCatalog` supports it.
Returning ``None`` (or a blank tag, or one the catalog does not carry)
falls back to header negotiation and then to ``default_locale``.
"""


def _normalize_tag(raw: object) -> str | None:
    """Return ``raw`` as a hyphenated locale tag, or ``None`` when unusable.

    Args:
        raw (object): A value read from the request; anything but a
            non-blank string is unusable.

    Returns:
        str | None: The stripped tag with ``_`` replaced by ``-``
        (``"en_US"`` becomes ``"en-US"``), or ``None``.
    """
    if not isinstance(raw, str):
        return None
    candidate = raw.strip().replace("_", "-")
    return candidate or None


def _resolve_request_locale(
    request: Request,
    catalog: MessageCatalog,
    *,
    default_locale: str,
    locale_resolver: LocaleResolver | None,
) -> str:
    """Choose the locale for localizing an error response.

    Consults ``locale_resolver`` first when provided. A returned tag that is
    non-blank and supported by ``catalog`` wins over ``Accept-Language``;
    ``None``, a blank string, or a tag the catalog does not know falls back
    to :meth:`MessageCatalog.negotiate` with ``default_locale``. Falling back
    on an unsupported tag, instead of answering with it, keeps a stored
    ``fr-FR`` preference from turning every message into the literal
    English ``detail``.

    Args:
        request (Request): The incoming HTTP request.
        catalog (MessageCatalog): The active message catalog.
        default_locale (str): Fallback locale when neither the resolver nor
            ``Accept-Language`` matches the catalog.
        locale_resolver (LocaleResolver | None): Optional request-level
            locale resolver.

    Returns:
        str: The resolved locale tag.
    """
    if locale_resolver is not None:
        candidate = _normalize_tag(locale_resolver(request))
        if candidate is not None and catalog.supports(candidate):
            return candidate
    return catalog.negotiate(
        request.headers.get("accept-language"),
        default_locale=default_locale,
    )


def make_locale_resolver(
    *,
    state_attr: str | None = "locale",
    user_attr: str | None = "user",
    user_locale_attr: str = "locale",
    query_param: str | None = "lang",
    catalog: MessageCatalog | None = None,
) -> LocaleResolver:
    """Build a :data:`LocaleResolver` reading request signals in order.

    Follows the precedence of :func:`~tempest_fastapi_sdk.auth.resolve_locale`
    (query parameter, then the stored preference) without being locked to
    the two locales the auth templates ship, so a locale merged into a
    :class:`~tempest_fastapi_sdk.exceptions.MessageCatalog` works unchanged. First
    match wins:

    1. ``query_param`` — the query string (``?lang=en-US`` by default;
       ``None`` ignores the query string).
    2. ``request.state.<state_attr>`` — a locale attached by a middleware
       or dependency (``request.state.locale`` by default; ``None`` skips).
    3. ``request.state.<user_attr>.<user_locale_attr>`` — the preference
       stored on the authenticated user (``request.state.user.locale`` by
       default, the column :class:`~tempest_fastapi_sdk.db.LocaleColumnMixin`
       adds; ``user_attr=None`` skips).
    4. ``None`` — the handler then negotiates ``Accept-Language`` and
       falls back to its ``default_locale``.

    A value that is not a string, or is blank, is skipped. When ``catalog``
    is given, a signal naming a locale the catalog does not support is
    skipped too, so an unsupported ``?lang=fr-FR`` still reaches
    ``request.state.locale`` instead of short-circuiting the chain.

    Args:
        state_attr (str | None): Attribute of ``request.state`` holding a
            locale string. Defaults to ``"locale"``.
        user_attr (str | None): Attribute of ``request.state`` holding the
            user object. Defaults to ``"user"``.
        user_locale_attr (str): Attribute of the user object holding the
            locale. Defaults to ``"locale"``.
        query_param (str | None): Query parameter checked first. Defaults
            to ``"lang"``.
        catalog (MessageCatalog | None): Catalog used to skip unsupported
            signals instead of returning them.

    Returns:
        LocaleResolver: A ``(request) -> str | None`` callable ready for
        :func:`~tempest_fastapi_sdk.register_exception_handlers`.
    """

    def _accept(raw: object) -> str | None:
        """Return ``raw`` as a usable tag, or ``None`` to keep looking.

        Args:
            raw (object): A value read from the request.

        Returns:
            str | None: The normalized tag, or ``None`` when it is not a
            non-blank string or ``catalog`` does not support it.
        """
        candidate = _normalize_tag(raw)
        if candidate is None:
            return None
        if catalog is not None and not catalog.supports(candidate):
            return None
        return candidate

    def _resolve(request: Request) -> str | None:
        """Walk the configured signals and return the first usable one.

        Args:
            request (Request): The request whose error is being answered.

        Returns:
            str | None: The chosen tag, or ``None`` to fall back to
            ``Accept-Language``.
        """
        if query_param is not None:
            from_query = _accept(request.query_params.get(query_param))
            if from_query is not None:
                return from_query
        if state_attr is not None:
            from_state = _accept(getattr(request.state, state_attr, None))
            if from_state is not None:
                return from_state
        if user_attr is not None:
            user: object = getattr(request.state, user_attr, None)
            if user is not None:
                return _accept(getattr(user, user_locale_attr, None))
        return None

    return _resolve


__all__: list[str] = [
    "LocaleResolver",
    "make_locale_resolver",
]
