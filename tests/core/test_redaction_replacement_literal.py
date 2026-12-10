"""Issue #963: the redaction marker is written verbatim, never as a template.

``re.sub`` reads a string replacement as a substitution template, so a
backslash in :attr:`RedactionPolicy.replacement` (or in the ``replacement=``
of :func:`redact_capability_url`) raised ``re.error``, expanded into a
different marker, or echoed the secret back through ``\\g<0>``.
"""

import logging

import pytest

from tempest_fastapi_sdk.core import RedactionFilter, RedactionPolicy
from tempest_fastapi_sdk.core.redaction import redact_capability_url

EMAIL: str = "ana.souza@example.com.br"

BACKSLASH_MARKERS: tuple[str, ...] = (r"\o/", "x\\ny", r"\g<0>", "\\", r"\1")
"""Markers that ``re.sub`` would read as a template: an invalid escape, a
newline escape, a whole-match backreference, a lone backslash and a group
reference."""


@pytest.mark.parametrize("replacement", BACKSLASH_MARKERS)
class TestReplacementIsLiteral:
    """The marker lands byte for byte on every redaction path."""

    def test_pattern_and_pair_use_the_same_marker(self, replacement: str) -> None:
        policy = RedactionPolicy(replacement=replacement)

        result = policy.redact_text(f"mail {EMAIL} password=hunter2")

        assert result == f"mail {replacement} password={replacement}"
        assert EMAIL not in result
        assert "hunter2" not in result

    def test_redacting_twice_is_idempotent(self, replacement: str) -> None:
        policy = RedactionPolicy(replacement=replacement)

        once = policy.redact_text(f"mail {EMAIL} password=hunter2")

        assert policy.redact_text(once) == once

    def test_already_redacted_pair_is_kept(self, replacement: str) -> None:
        policy = RedactionPolicy(replacement=replacement)
        sample = f"token={replacement}"

        assert policy.redact_text(sample) == sample

    def test_capability_url_path_and_query(self, replacement: str) -> None:
        assert (
            redact_capability_url(
                "/auth/password-reset/abc123", replacement=replacement
            )
            == f"/auth/password-reset/{replacement}"
        )
        assert (
            redact_capability_url("expires=60&signature=dead", replacement=replacement)
            == f"expires=60&signature={replacement}"
        )

    def test_logging_filter_does_not_raise(self, replacement: str) -> None:
        record = logging.LogRecord(
            name="t",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="login %s password=%s",
            args=(EMAIL, "hunter2"),
            exc_info=None,
        )

        assert RedactionFilter(RedactionPolicy(replacement=replacement)).filter(record)

        assert record.getMessage() == f"login {replacement} password={replacement}"
