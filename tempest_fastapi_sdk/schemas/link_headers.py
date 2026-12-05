"""RFC 5988 / RFC 8288 ``Link`` header builder for paginated responses."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


def build_pagination_link_header(
    base_url: str,
    *,
    page: int,
    page_size: int,
    pages: int,
    extra_params: dict[str, str] | None = None,
    page_param: str = "page",
    size_param: str = "page_size",
) -> str:
    """Build a ``Link`` header for offset-based pagination.

    Includes the ``first`` / ``prev`` / ``next`` / ``last`` rel values
    expected by GitHub-style clients. ``prev`` / ``next`` are omitted
    when they don't exist (first / last page).

    Args:
        base_url (str): Absolute or relative URL of the collection
            endpoint (e.g. ``"https://api.example.com/api/users"`` or
            ``"/api/users"``). Existing query parameters are preserved
            in order, repeated keys included, and decoded before being
            re-encoded so a percent-encoded value (``str(request.url)``)
            is not encoded twice. An existing ``page_param`` /
            ``size_param`` is replaced in place, never duplicated.
        page (int): Current page number (1-based).
        page_size (int): Page size. Field name matches
            :class:`BasePaginationFilterSchema.page_size` and the
            ``BaseRepository.paginate`` keyword argument.
        pages (int): Total number of pages.
        extra_params (dict[str, str] | None): Extra query parameters
            that must be preserved on every link (filters, sort,
            etc.). Existing values on ``base_url`` win.
        page_param (str): Query parameter name for the page index.
            Defaults to ``"page"``.
        size_param (str): Query parameter name for the page size.
            Defaults to ``"page_size"``.

    Returns:
        str: A ``Link`` header value ready to assign to
        ``response.headers["Link"]``. Empty string when there's
        nothing to link to (single page, ``pages <= 0``).
    """
    if pages <= 0:
        return ""

    parsed = urlparse(base_url)
    existing_pairs: list[tuple[str, str]] = parse_qsl(
        parsed.query,
        keep_blank_values=True,
    )
    existing_keys: set[str] = {key for key, _ in existing_pairs}
    base_pairs: list[tuple[str, str]] = existing_pairs + [
        (key, value)
        for key, value in (extra_params or {}).items()
        if key not in existing_keys
    ]

    def _url_for(target_page: int) -> str:
        overrides: dict[str, str] = {
            page_param: str(target_page),
            size_param: str(page_size),
        }
        params: list[tuple[str, str]] = []
        placed: set[str] = set()
        for key, value in base_pairs:
            if key in overrides:
                if key not in placed:
                    params.append((key, overrides[key]))
                    placed.add(key)
                continue
            params.append((key, value))
        params.extend(
            (key, value) for key, value in overrides.items() if key not in placed
        )
        query = urlencode(params)
        return urlunparse(
            (
                parsed.scheme,
                parsed.netloc,
                parsed.path,
                parsed.params,
                query,
                parsed.fragment,
            ),
        )

    parts: list[str] = []
    if page > 1:
        parts.append(f'<{_url_for(1)}>; rel="first"')
        parts.append(f'<{_url_for(page - 1)}>; rel="prev"')
    if page < pages:
        parts.append(f'<{_url_for(page + 1)}>; rel="next"')
        parts.append(f'<{_url_for(pages)}>; rel="last"')

    return ", ".join(parts)


__all__: list[str] = [
    "build_pagination_link_header",
]
