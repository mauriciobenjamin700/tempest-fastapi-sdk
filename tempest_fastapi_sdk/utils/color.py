"""Pick a readable text color for a background, from its luminance.

A configurable brand color is only safe to paint text on when the text
color follows it: white on a pale yellow button is unreadable. The admin
theme and the auth emails both let a project set a background, so both
derive the text from the background's WCAG relative luminance here.
"""

from __future__ import annotations

import re

HEX_COLOR_PATTERN: re.Pattern[str] = re.compile(r"#(?:[0-9a-fA-F]{3}){1,2}")
"""``#rgb`` or ``#rrggbb``."""

LIGHT_BACKGROUND_THRESHOLD: float = 0.5
"""Relative luminance above which a background takes dark text."""


def relative_luminance(color: str) -> float | None:
    """Return the WCAG relative luminance of a hex color.

    The formula is :func:`tempest_core.relative_luminance`, the single WCAG
    implementation shared by the Tempest packages. ``tempest_core`` is imported
    on the first hex color, not with this module: loading it costs about 150 ms,
    and the settings import this module only for :data:`HEX_COLOR_PATTERN`.

    Args:
        color (str): ``#rgb`` or ``#rrggbb``.

    Returns:
        float | None: ``0.0`` (black) to ``1.0`` (white), or ``None`` when
        ``color`` is not a hex color (``"rebeccapurple"``, ``rgb(...)``).
    """
    value = color.strip()
    if not HEX_COLOR_PATTERN.fullmatch(value):
        return None
    from tempest_core import Color
    from tempest_core import relative_luminance as core_relative_luminance

    return core_relative_luminance(Color.from_hex(value))


def is_light(color: str) -> bool:
    """Tell whether a background needs dark text.

    Args:
        color (str): The background.

    Returns:
        bool: ``True`` for a hex color above
        :data:`LIGHT_BACKGROUND_THRESHOLD`. A color that is not hex is
        assumed dark, the case a named brand color usually is.
    """
    luminance = relative_luminance(color)
    return luminance is not None and luminance > LIGHT_BACKGROUND_THRESHOLD


__all__: list[str] = [
    "HEX_COLOR_PATTERN",
    "LIGHT_BACKGROUND_THRESHOLD",
    "is_light",
    "relative_luminance",
]
