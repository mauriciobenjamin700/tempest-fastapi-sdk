"""Fuse a detector and a classifier into one ``.onnx`` graph.

Resolved on access from :mod:`tempest_modelops.compose`
(``tempest-modelops``), which takes the function from ``ort-vision-sdk``: the
name below is the upstream object, not a wrapper, so its signature follows the
``ort-vision-sdk`` you installed. Fusing is a build step and needs
``[modelops-compose]``; the service that serves the fused graph needs only
``[vision]``, and never imports ``onnx``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tempest_modelops.compose import (
        fuse_detect_classify as fuse_detect_classify,
    )

_LAZY_EXPORTS: frozenset[str] = frozenset({"fuse_detect_classify"})


def __getattr__(name: str) -> Any:
    """Lazily resolve the graph-composition helpers.

    Args:
        name (str): The attribute requested.

    Returns:
        Any: The ``tempest_modelops.compose`` symbol when ``name`` is one of
        :data:`_LAZY_EXPORTS`.

    Raises:
        ImportError: When the ``[modelops-compose]`` extra is not installed.
        AttributeError: For any other attribute name.
    """
    if name in _LAZY_EXPORTS:
        from tempest_modelops import compose

        return getattr(compose, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__: list[str] = ["fuse_detect_classify"]
