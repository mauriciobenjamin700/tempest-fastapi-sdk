"""Tests for :mod:`tempest_fastapi_sdk.core.url_redaction`."""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.core import (
    OAUTH_CALLBACK_QUERY_PATTERN,
    REDACTED,
    RedactionPolicy,
    redact_request_url,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/auth/password-reset/abc123", f"/auth/password-reset/{REDACTED}"),
        ("/auth/password-reset/request", "/auth/password-reset/request"),
        ("expires=60&signature=dead", f"expires=60&signature={REDACTED}"),
        ("code=4/0Ab&state=xyz", f"code={REDACTED}&state={REDACTED}"),
        (
            "/auth/oauth/google/callback?state=s1&code=c2",
            f"/auth/oauth/google/callback?state={REDACTED}&code={REDACTED}",
        ),
        ("STATE=s1&Code=c2#frag", f"STATE={REDACTED}&Code={REDACTED}#frag"),
        ("country_code=BR&zipcode=1&page=2", "country_code=BR&zipcode=1&page=2"),
        ("code=&state=", "code=&state="),
        ("/auth/oauth/google/callback", "/auth/oauth/google/callback"),
    ],
)
def test_redact_request_url(value: str, expected: str) -> None:
    assert redact_request_url(value) == expected


def test_replacement_is_used_verbatim() -> None:
    assert redact_request_url("code=abc", replacement="***") == "code=***"


def test_pattern_works_as_a_policy_extra_pattern() -> None:
    policy = RedactionPolicy(extra_patterns=(OAUTH_CALLBACK_QUERY_PATTERN,))
    text = "GET /auth/oauth/github/callback?code=LIVECODE&state=LIVESTATE"
    redacted = policy.redact_text(text)
    assert "LIVECODE" not in redacted
    assert "LIVESTATE" not in redacted
    assert "code=" in redacted
