"""A bridge is refused when its allowed bases would open more than they name."""

from __future__ import annotations

from pathlib import Path

import pytest

from tempest_fastapi_sdk.hostbridge import HostBridgeConfig


class TestAllowedBasePaths:
    """The mistakes that look like a restriction and are not."""

    def test_the_default_denies_everything(self) -> None:
        """Nothing configured is a valid config, with no base."""
        assert HostBridgeConfig().allowed_base_paths == ()

    def test_directories_are_kept_as_written(self, tmp_path: Path) -> None:
        """A tuple of one or more directories passes unchanged."""
        bases = (str(tmp_path), "/mnt/c/Users/me")
        assert HostBridgeConfig(allowed_base_paths=bases).allowed_base_paths == bases

    @pytest.mark.parametrize("bases", ["/srv/files", b"/srv/files"])
    def test_one_string_is_refused(self, bases: str | bytes) -> None:
        """``("/srv/files")`` is a string: its first letter is the whole disk."""
        with pytest.raises(TypeError, match="with the comma"):
            HostBridgeConfig(allowed_base_paths=bases)  # type: ignore[arg-type]

    @pytest.mark.parametrize("entry", ["", "  "])
    def test_an_empty_entry_is_refused(self, entry: str) -> None:
        """An unset variable in the list would allow the current directory."""
        with pytest.raises(ValueError, match="empty entry"):
            HostBridgeConfig(allowed_base_paths=("/srv/files", entry))

    def test_an_entry_that_is_not_a_path_is_refused(self) -> None:
        """``None`` from a missing setting is named, not a later traceback."""
        with pytest.raises(TypeError, match="NoneType"):
            HostBridgeConfig(allowed_base_paths=(None,))  # type: ignore[arg-type]
