"""
tests/test_settings.py
Unit tests for config/settings.py.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from config.settings import (
    AgentSettings,
    AppSettings,
    CrewProcess,
    Environment,
    LLMProvider,
    LLMSettings,
    LogLevel,
    OllamaSettings,
    Settings,
    WatsonxSettings,
    get_settings,
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests isolated from any workspace .env file or shell env vars."""
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith(("WATSONX_", "LLM_", "OLLAMA_", "APP_", "AGENT_")):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


class TestWatsonxSettings:
    def test_valid_project_credentials(self):
        s = WatsonxSettings(
            api_key="fake-key",
            project_id="fake-project-id",
            url="https://us-south.ml.cloud.ibm.com",
        )
        assert s.model_id == "ibm/granite-3-8b-instruct"

    def test_space_id_accepted_instead_of_project(self):
        s = WatsonxSettings(api_key="key", space_id="space-123")
        assert s.space_id == "space-123"
        assert s.project_id == ""

    def test_missing_project_and_space_raises(self):
        with pytest.raises(ValidationError):
            WatsonxSettings(api_key="key")  # Neither project_id nor space_id


class TestLLMProvider:
    def test_enum_values(self):
        assert LLMProvider.OLLAMA.value == "ollama"
        assert LLMProvider.WATSONX.value == "watsonx"
        assert LLMProvider.AUTO.value == "auto"
        assert {p.value for p in LLMProvider} == {"ollama", "watsonx", "auto"}


class TestOllamaSettings:
    def test_defaults(self):
        s = OllamaSettings()
        assert s.base_url == "http://localhost:11434"
        assert s.model_id == "llama3.2"
        assert s.timeout_seconds == 120.0

    def test_env_overrides(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11435")
        monkeypatch.setenv("OLLAMA_MODEL_ID", "qwen2.5:7b")
        monkeypatch.setenv("OLLAMA_TIMEOUT_SECONDS", "45.5")
        s = OllamaSettings()
        assert s.base_url == "http://127.0.0.1:11435"
        assert s.model_id == "qwen2.5:7b"
        assert s.timeout_seconds == 45.5

    def test_timeout_lower_bound(self):
        with pytest.raises(ValidationError):
            OllamaSettings(timeout_seconds=0.5)


class TestLLMSettings:
    def test_defaults(self):
        s = LLMSettings()
        assert s.provider == LLMProvider.OLLAMA
        assert 0.0 <= s.temperature <= 2.0
        assert s.max_new_tokens == 1024

    def test_provider_selection(self):
        assert LLMSettings(provider="watsonx").provider == LLMProvider.WATSONX
        assert LLMSettings(provider="auto").provider == LLMProvider.AUTO
        with pytest.raises(ValidationError):
            LLMSettings(provider="unknown-provider")

    def test_temperature_bounds(self):
        with pytest.raises(ValidationError):
            LLMSettings(temperature=3.0)


class TestAppSettings:
    def test_default_env(self):
        s = AppSettings()
        assert s.env == Environment.DEVELOPMENT

    def test_production_env(self):
        s = AppSettings(env="production")
        assert s.env == Environment.PRODUCTION


class TestAgentSettings:
    def test_defaults(self):
        s = AgentSettings()
        assert s.max_iterations == 15
        assert s.crew_process == CrewProcess.SEQUENTIAL

    def test_max_iterations_bounds(self):
        with pytest.raises(ValidationError):
            AgentSettings(max_iterations=100)  # max is 50


class TestSettingsComposite:
    def test_settings_includes_ollama(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("LLM_PROVIDER", "auto")
        monkeypatch.setenv("OLLAMA_MODEL_ID", "mistral:7b")
        cfg = Settings()
        assert isinstance(cfg.ollama, OllamaSettings)
        assert cfg.ollama.model_id == "mistral:7b"
        assert cfg.ollama.base_url == "http://localhost:11434"
        assert cfg.llm.provider == LLMProvider.AUTO
