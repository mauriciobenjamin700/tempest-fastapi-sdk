"""Behaviour of the deprecation helpers in ``tempest_fastapi_sdk.core.deprecation``.

The registry guard (``tests/test_deprecation_registry_guard.py``) checks the
entries; this module checks what a consumer sees when one is used: the
category, the message, the line the warning points at and how many times
it fires.
"""

from __future__ import annotations

import sys
import types
import warnings

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk.core import TempestDeprecationWarning
from tempest_fastapi_sdk.core.deprecation import (
    Deprecation,
    deprecated_module_getattr,
    find_deprecation,
    renamed_parameter,
    warn_deprecated,
)

FAKE_MODULE: str = "tempest_fake_deprecated_pkg"
"""Name of the throwaway package the module-``__getattr__`` tests install."""

MODULE_REGISTRY: tuple[Deprecation, ...] = (
    Deprecation(
        module=FAKE_MODULE,
        old="OldThing",
        new="NewThing",
        since="0.390.0",
        removed_in="0.400.0",
    ),
)
"""A registry holding one module-attribute rename inside :data:`FAKE_MODULE`."""


class NewThing:
    """The replacement object the fake package exposes."""


@pytest.fixture
def fake_package(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Install a package whose ``OldThing`` was renamed to ``NewThing``.

    It has a ``__path__``, so ``from package import name`` goes through
    ``importlib``'s ``_handle_fromlist`` like a real SDK package does.

    Args:
        monkeypatch (pytest.MonkeyPatch): Undoes the ``sys.modules`` entry.

    Returns:
        types.ModuleType: The installed package.
    """
    module = types.ModuleType(FAKE_MODULE)
    module.__path__ = []
    module.NewThing = NewThing  # type: ignore[attr-defined]
    module.__getattr__ = deprecated_module_getattr(  # type: ignore[method-assign]
        FAKE_MODULE, vars(module), registry=MODULE_REGISTRY
    )
    monkeypatch.setitem(sys.modules, FAKE_MODULE, module)
    return module


def rename_target(name: str = "", *, total: int = 0) -> tuple[str, int]:
    """Stand in for an SDK callable whose ``count`` became ``total``.

    Args:
        name (str): A positional argument, forwarded untouched.
        total (int): The parameter's new name.

    Returns:
        tuple[str, int]: The arguments received.
    """
    return name, total


async def async_rename_target(*, total: int = 0) -> int:
    """Stand in for an async SDK callable whose ``count`` became ``total``.

    Args:
        total (int): The parameter's new name.

    Returns:
        int: The value received.
    """
    return total


PARAMETER_REGISTRY: tuple[Deprecation, ...] = (
    Deprecation(
        module=__name__,
        old="count",
        new="total",
        since="0.390.0",
        removed_in="0.400.0",
        owner="rename_target",
    ),
    Deprecation(
        module=__name__,
        old="count",
        new="total",
        since="0.390.0",
        removed_in="0.400.0",
        owner="async_rename_target",
    ),
)
"""A registry holding the ``count`` → ``total`` rename of both stand-ins."""


class TestCategory:
    def test_is_a_deprecation_warning(self) -> None:
        assert issubclass(TempestDeprecationWarning, DeprecationWarning)

    def test_is_exported_from_core(self) -> None:
        assert (
            tempest_fastapi_sdk.core.TempestDeprecationWarning
            is TempestDeprecationWarning
        )
        assert "TempestDeprecationWarning" in tempest_fastapi_sdk.core.__all__


class TestMessage:
    def test_attribute_message_names_replacement_and_removal(self) -> None:
        assert MODULE_REGISTRY[0].message == (
            f"{FAKE_MODULE}.OldThing is deprecated since 0.390.0 and is removed "
            f"in 0.400.0; use {FAKE_MODULE}.NewThing instead."
        )

    def test_dotted_new_is_taken_as_an_absolute_path(self) -> None:
        entry = Deprecation(
            module="a.b", old="X", new="c.d.Y", since="0.1.0", removed_in="0.11.0"
        )
        assert entry.new_path == "c.d.Y"

    def test_parameter_message_names_the_owner(self) -> None:
        assert PARAMETER_REGISTRY[0].message == (
            f"parameter 'count' of {__name__}.rename_target() is deprecated "
            f"since 0.390.0 and is removed in 0.400.0; pass 'total' instead."
        )

    def test_detail_is_appended(self) -> None:
        with pytest.warns(TempestDeprecationWarning) as record:
            warn_deprecated(MODULE_REGISTRY[0], stacklevel=1, detail="Extra advice.")
        assert str(record[0].message).endswith("instead. Extra advice.")
        assert record[0].filename == __file__


class TestFindDeprecation:
    def test_unregistered_name_raises(self) -> None:
        with pytest.raises(LookupError, match="not registered"):
            find_deprecation("tempest_fastapi_sdk.testing", "nope")

    def test_registered_name_is_found(self) -> None:
        entry = find_deprecation("tempest_fastapi_sdk.testing", "test_database")
        assert entry.new == "make_test_database"


class TestModuleGetattr:
    def test_attribute_access_resolves_and_warns_at_the_caller(
        self, fake_package: types.ModuleType
    ) -> None:
        with pytest.warns(TempestDeprecationWarning, match="removed in 0.400.0") as rec:
            value = fake_package.OldThing
        assert value is NewThing
        assert len(rec) == 1
        assert rec[0].filename == __file__

    def test_warns_once_per_process(self, fake_package: types.ModuleType) -> None:
        with pytest.warns(TempestDeprecationWarning):
            fake_package.OldThing  # noqa: B018
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert fake_package.OldThing is NewThing

    def test_from_import_warns_once_at_the_import_line(
        self, fake_package: types.ModuleType
    ) -> None:
        with warnings.catch_warnings(record=True) as rec:
            warnings.simplefilter("always")
            from tempest_fake_deprecated_pkg import (  # type: ignore[import-not-found]
                OldThing,
            )
        assert OldThing is NewThing
        assert [w.category for w in rec] == [TempestDeprecationWarning]
        assert rec[0].filename == __file__

    def test_error_filter_keeps_raising(self, fake_package: types.ModuleType) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error", TempestDeprecationWarning)
            for _ in range(2):
                with pytest.raises(TempestDeprecationWarning):
                    fake_package.OldThing  # noqa: B018
        assert "OldThing" not in vars(fake_package)

    def test_unknown_name_is_an_attribute_error(
        self, fake_package: types.ModuleType
    ) -> None:
        with pytest.raises(AttributeError, match="Missing"):
            fake_package.Missing  # noqa: B018


class TestRenamedParameter:
    def test_old_keyword_maps_to_the_new_one(self) -> None:
        wrapped = renamed_parameter("count", registry=PARAMETER_REGISTRY)(rename_target)
        with pytest.warns(TempestDeprecationWarning, match="pass 'total'") as rec:
            result = wrapped("a", count=3)  # type: ignore[call-arg]
        assert result == ("a", 3)
        assert rec[0].filename == __file__

    def test_new_keyword_does_not_warn(self) -> None:
        wrapped = renamed_parameter("count", registry=PARAMETER_REGISTRY)(rename_target)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert wrapped(total=2) == ("", 2)

    def test_both_keywords_raise(self) -> None:
        wrapped = renamed_parameter("count", registry=PARAMETER_REGISTRY)(rename_target)
        with pytest.raises(TypeError, match="got both 'count'"):
            wrapped(count=1, total=2)  # type: ignore[call-arg]

    async def test_async_callable(self) -> None:
        wrapped = renamed_parameter("count", registry=PARAMETER_REGISTRY)(
            async_rename_target
        )
        with pytest.warns(TempestDeprecationWarning):
            coroutine = wrapped(count=5)  # type: ignore[call-arg]
        assert await coroutine == 5

    def test_unregistered_rename_fails_at_decoration(self) -> None:
        with pytest.raises(LookupError, match="not registered"):
            renamed_parameter("size", registry=PARAMETER_REGISTRY)(rename_target)

    def test_missing_new_parameter_fails_at_decoration(self) -> None:
        def rename_target(name: str = "") -> str:
            """Shadow the stand-in without the ``total`` parameter.

            Args:
                name (str): Unused.

            Returns:
                str: ``name``.
            """
            return name

        rename_target.__qualname__ = "rename_target"
        with pytest.raises(TypeError, match="no parameter 'total'"):
            renamed_parameter("count", registry=PARAMETER_REGISTRY)(rename_target)


class TestRegisteredAliases:
    def test_testing_alias_uses_the_category_and_the_removal(self) -> None:
        from tempest_fastapi_sdk import testing as sdk_testing

        with pytest.warns(TempestDeprecationWarning, match="removed in 1.0.0") as rec:
            sdk_testing.test_database()
        assert rec[0].filename == __file__
        assert "make_test_database" in str(rec[0].message)
