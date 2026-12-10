"""Guard: the root package exports no new name.

Until 0.390.0 every public symbol was re-exported from ``tempest_fastapi_sdk``
(#494), so every feature grew the root ``__init__.py``: 913 names in
``__all__``, a 4635-line module that the file-size ratchet
(``tests/test_file_size_guard.py``) had to be bumped by hand for each one.

From 0.390.0 the root is frozen. A new public name is exported from the
subpackage of its domain (``tempest_fastapi_sdk.storage``,
``tempest_fastapi_sdk.queue``...) and imported from there; the names already
at the root keep working, because removing them breaks consumers and waits
for 1.0.0.

From 0.392.0 ``__all__`` holds only the core the root keeps in 1.0.0
(``tempest_fastapi_sdk._root_exports.CORE_NAMES``) plus ``__version__``;
every other root name still resolves but warns, and left ``__all__`` so
``import *`` under ``-W error`` does not raise (#1085).

The check is a ratchet over ``len(tempest_fastapi_sdk.__all__)``: it fails
when the root gains a name, and when it loses one without the ceiling coming
down with it, so the number always states the current size.

Blind spot: swapping one root name for another keeps the count. That is a
rename, and a rename of a public name goes through the deprecation registry
(``tests/test_deprecation_registry_guard.py``), which review checks.
"""

from __future__ import annotations

import tempest_fastapi_sdk

ROOT_EXPORT_CEILING: int = 17
"""How many names ``tempest_fastapi_sdk.__all__`` holds; it only comes down.

The 16 core names and ``__version__``.
"""


def ratchet_problems(exported: int, ceiling: int) -> list[str]:
    """Compare the root's export count with the recorded ceiling.

    Args:
        exported (int): ``len(tempest_fastapi_sdk.__all__)``.
        ceiling (int): The recorded :data:`ROOT_EXPORT_CEILING`.

    Returns:
        list[str]: One message when the count differs from the ceiling;
        empty when they match.
    """
    if exported > ceiling:
        return [
            f"the root exports {exported} names, {exported - ceiling} past the "
            f"frozen {ceiling}; export the new name from its subpackage instead"
        ]
    if exported < ceiling:
        return [
            f"the root exports {exported} names; lower ROOT_EXPORT_CEILING "
            f"from {ceiling} to {exported}"
        ]
    return []


class TestRootExports:
    def test_the_root_does_not_grow(self) -> None:
        exported = len(tempest_fastapi_sdk.__all__)
        assert ratchet_problems(exported, ROOT_EXPORT_CEILING) == []

    def test_the_root_exports_exactly_the_core(self) -> None:
        from tempest_fastapi_sdk._root_exports import CORE_NAMES

        assert set(tempest_fastapi_sdk.__all__) == {*CORE_NAMES, "__version__"}


class TestGuardFires:
    def test_a_new_root_name_fails(self) -> None:
        assert "subpackage" in ratchet_problems(18, 17)[0]

    def test_a_removed_root_name_asks_to_lower_the_ceiling(self) -> None:
        assert "lower ROOT_EXPORT_CEILING" in ratchet_problems(16, 17)[0]

    def test_the_recorded_size_passes(self) -> None:
        assert ratchet_problems(17, 17) == []
