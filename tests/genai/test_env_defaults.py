"""Tests for the ``GENAI_*`` defaults behind every weight loader."""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.genai.hub import ModelRef
from tempest_fastapi_sdk.settings import GenAISettings


class TestEnvironmentDefaults:
    def test_the_settings_mixin_names_the_same_variables(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The typed mixin and the loaders must not drift apart."""
        monkeypatch.setenv("GENAI_CACHE_DIR", "/models")
        monkeypatch.setenv("GENAI_OFFLINE", "true")
        monkeypatch.setenv("GENAI_HF_TOKEN", "hf_env")
        settings = GenAISettings()
        ref = ModelRef(model_id="org/name")
        assert ref.cache_dir == settings.GENAI_CACHE_DIR
        assert ref.local_files_only == settings.GENAI_OFFLINE
        assert settings.GENAI_HF_TOKEN is not None
        assert ref.token == settings.GENAI_HF_TOKEN.get_secret_value()
