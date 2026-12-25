"""Markers that tell a template stand-in from a secret somebody generated."""

from __future__ import annotations

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "change-me",
    "changeme",
    "change_me",
    "your-secret",
    "placeholder",
)
"""Substrings no generated secret carries by accident.

``tempest new`` writes ``JWT_SECRET=change-me-change-me-change-me-32``, which
is long enough to pass a length check. Every marker has at least eight
characters, so a random URL-safe key does not match one by chance.
"""


def is_placeholder(value: str) -> bool:
    """Tell whether a value is a stand-in copied from a template.

    Args:
        value (str): The value to look at.

    Returns:
        bool: ``True`` when it carries one of :data:`PLACEHOLDER_MARKERS`,
        compared without case.
    """
    lowered = value.lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


__all__: list[str] = ["PLACEHOLDER_MARKERS", "is_placeholder"]
