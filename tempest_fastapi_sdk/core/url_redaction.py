"""Hide every credential the SDK's own routes carry in a request URL.

:func:`~tempest_fastapi_sdk.core.redaction.redact_capability_url` (from
``tempest-common``) hides the token segment of the capability routes and the
``signature=`` / ``*token=`` query values. The OAuth callback
(``GET /auth/oauth/{provider}/callback?code=...&state=...``) carries two more:
the authorization code and the ``state`` the unsigned state cookie is compared
against. A reader who holds both can replay a callback that was refused before
the code exchange and log in as the victim, so they are credentials too.

:func:`redact_request_url` is the one function every SDK writer of a request
path or query runs: the access log, the exception handlers, the latency
exemplar, the slow-request sample, the OpenTelemetry server span and the
Sentry span.
"""

from __future__ import annotations

import re
from typing import Final

from tempest_fastapi_sdk.core.redaction import REDACTED, redact_capability_url

OAUTH_CALLBACK_QUERY_KEYS: Final[tuple[str, ...]] = ("code", "state")
"""Query keys of an OAuth 2.0 authorization response (RFC 6749 §4.1.2)."""

OAUTH_CALLBACK_QUERY_PATTERN: Final[re.Pattern[str]] = re.compile(
    "(?:"
    + "|".join(f"(?<=[?&]{key}=)|(?<=^{key}=)" for key in OAUTH_CALLBACK_QUERY_KEYS)
    + r")[^&#\s\"']+",
    re.IGNORECASE,
)
"""The value of a ``code=`` or ``state=`` query parameter.

Only the value matches, so ``code=abc&state=xyz`` reads
``code=[REDACTED]&state=[REDACTED]`` and the line still says what was hidden.
The key must start the string or follow ``?`` / ``&``: ``country_code=BR`` is
left alone. It also works as a
:class:`~tempest_fastapi_sdk.core.redaction.RedactionPolicy` ``extra_patterns``
entry, which is how :func:`~tempest_fastapi_sdk.core.init_sentry` uses it.
"""


def redact_request_url(value: str, *, replacement: str = REDACTED) -> str:
    """Hide the credentials the SDK's routes put in a request path or query.

    Runs :func:`~tempest_fastapi_sdk.core.redaction.redact_capability_url`
    (capability path tokens, ``signature=`` and ``*token=`` values) and then
    :data:`OAUTH_CALLBACK_QUERY_PATTERN` (OAuth ``code=`` and ``state=``
    values). Apply it to a path and to a query string separately, or to a
    full URL.

    Args:
        value (str): A request path, a raw query string (no leading ``?``
            needed) or a full URL.
        replacement (str): What a hidden value is written as.

    Returns:
        str: ``value`` with those credentials replaced.

    Examples:
        >>> redact_request_url("/auth/password-reset/abc123")
        '/auth/password-reset/[REDACTED]'
        >>> redact_request_url("code=4/0Ab&state=xyz")
        'code=[REDACTED]&state=[REDACTED]'
    """
    value = redact_capability_url(value, replacement=replacement)
    return OAUTH_CALLBACK_QUERY_PATTERN.sub(lambda _match: replacement, value)


__all__: list[str] = [
    "OAUTH_CALLBACK_QUERY_KEYS",
    "OAUTH_CALLBACK_QUERY_PATTERN",
    "redact_request_url",
]
