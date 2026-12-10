"""A closing ``]`` or ``}`` inside a secret does not end its redaction (#989).

The ``key=value`` value group used to exclude ``]`` outright, so
``password=ab]cdef`` came out ``password=[REDACTED]]cdef`` and the rest of
the secret reached the log, Sentry and alerts in clear.
"""

import pytest

from tempest_fastapi_sdk.core import REDACTED, RedactionPolicy, make_sentry_before_send

MARKERS: tuple[str, ...] = (REDACTED, "***", "[secret]", "<hidden>", "[Filtered]")
"""Replacements the idempotence checks run under, bracketed or not."""


class TestClosingBracketInsideASecret:
    """The value runs to the real delimiter, not to the first ``]``."""

    @pytest.mark.parametrize(
        ("sample", "expected"),
        [
            ("password=ab]cdef", f"password={REDACTED}"),
            ("password=ab}cdef", f"password={REDACTED}"),
            ("password=ab]]cd next=1", f"password={REDACTED} next=1"),
            ("password=ab]cd&next=1", f"password={REDACTED}&next=1"),
            ("token=x[ab]cd, next=1", f"token={REDACTED}, next=1"),
        ],
    )
    def test_the_rest_of_the_secret_does_not_leak(
        self, sample: str, expected: str
    ) -> None:
        assert RedactionPolicy().redact_text(sample) == expected

    @pytest.mark.parametrize(
        ("sample", "expected"),
        [
            ("[token=abc]", f"[token={REDACTED}]"),
            ("cfg[token=abc] next", f"cfg[token={REDACTED}] next"),
            ("[token=[abc]]", f"[token={REDACTED}]"),
            ("{token: abc}", f"{{token: {REDACTED}}}"),
        ],
    )
    def test_a_bracket_that_closes_the_structure_is_kept(
        self, sample: str, expected: str
    ) -> None:
        assert RedactionPolicy().redact_text(sample) == expected

    @pytest.mark.parametrize("replacement", MARKERS)
    @pytest.mark.parametrize(
        "sample",
        [
            "password=ab]cdef",
            "password=ab}cdef",
            "password=[REDACTED]]cdef",
            "[token=abc]",
            "token=[REDACTED]",
            "token=[Filtered]",
            "password=ab]",
        ],
    )
    def test_a_second_pass_is_idempotent(self, sample: str, replacement: str) -> None:
        policy = RedactionPolicy(replacement=replacement)

        once = policy.redact_text(sample)

        assert "cdef" not in once
        assert policy.redact_text(once) == once


class TestSentryPath:
    """``make_sentry_before_send`` goes through the same pattern."""

    def test_the_rest_of_the_secret_does_not_reach_sentry(self) -> None:
        event = make_sentry_before_send()({"message": "password=ab]cdef"}, {})

        assert event == {"message": "password=[Filtered]"}

    def test_another_bracketed_marker_is_replaced_whole(self) -> None:
        event = make_sentry_before_send()({"message": "token=[REDACTED]"}, {})

        assert event == {"message": "token=[Filtered]"}

    def test_a_second_pass_is_idempotent(self) -> None:
        before_send = make_sentry_before_send()
        once = before_send({"message": "password=ab]cdef"}, {})["message"]

        assert before_send({"message": once}, {}) == {"message": once}
