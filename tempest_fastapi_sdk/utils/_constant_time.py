"""Constant-time comparison of text that may come from a client.

:func:`hmac.compare_digest` accepts two ``str`` only when both are ASCII:
with any other character it raises ``TypeError: comparing strings with
non-ASCII characters is not supported``. Starlette decodes headers and
cookies as latin-1, so one byte above ``0x7f`` sent by a client turned a
refused token into a ``500`` (#977, #984). Comparing the UTF-8 bytes keeps
the comparison constant-time for every input and gives the answer ``==``
would give on the two strings.
"""

from __future__ import annotations

import hmac


def constant_time_equal(left: str, right: str) -> bool:
    """Compare two strings in constant time, whatever characters they hold.

    Both sides are encoded as UTF-8 with ``surrogatepass``, so a lone
    surrogate (which strict UTF-8 refuses) is compared instead of raising.
    The encoding is injective, so the result is ``left == right``.

    Args:
        left (str): One side, usually the value the client presented.
        right (str): The other side, usually the expected secret.

    Returns:
        bool: ``True`` when the two strings are equal.
    """
    return hmac.compare_digest(
        left.encode("utf-8", "surrogatepass"),
        right.encode("utf-8", "surrogatepass"),
    )


__all__: list[str] = ["constant_time_equal"]
