"""
tests/test_llm.py
Unit tests for utils/watsonx_llm.py (OllamaLLM, get_ollama_llm, get_llm,
get_crewai_llm, list_ollama_models, and WatsonxLLM dispatch).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

from config.settings import (
    LLMProvider,
    LLMSettings,
    OllamaSettings,
    Settings,
    WatsonxSettings,
    get_settings,
)
from utils.watsonx_llm import (
    OllamaLLM,
    get_crewai_llm,
    get_llm,
    get_ollama_llm,
    list_ollama_models,
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith(("WATSONX_", "LLM_", "OLLAMA_")):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


def _make_settings(
    *,
    provider: LLMProvider = LLMProvider.OLLAMA,
    wx_key: str = "",
    wx_project: str = "",
    wx_space: str = "",
    ollama_url: str = "http://localhost:11434",
    ollama_model: str = "llama3.2",
) -> Settings:
    cfg = Settings.__new__(Settings)
    cfg.watsonx = WatsonxSettings(
        api_key=wx_key,
        project_id=wx_project,
        space_id=wx_space,
    )
    cfg.ollama = OllamaSettings(base_url=ollama_url, model_id=ollama_model)
    cfg.llm = LLMSettings(provider=provider)
    return cfg


class TestOllamaLLM:
    def test_metadata_attributes(self):
        llm = OllamaLLM()
        assert llm._llm_type == "ollama"
        assert llm.provider_name == "ollama"
        assert llm.model_id == "llama3.2"
        assert llm.base_url == "http://localhost:11434"
        assert llm.temperature == 0.1
        assert llm.max_tokens == 1024
        assert llm.top_p == 0.95
        assert llm.top_k == 50
        assert llm.repeat_penalty == 1.1
        assert llm.timeout_seconds == 120.0

    def test_invoke_posts_chat_completion(self):
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "model": "llama3.2",
            "message": {"role": "assistant", "content": "Restart nginx service"},
            "done": True,
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.post.return_value = mock_response

        llm = OllamaLLM(base_url="http://localhost:11434/", model_id="llama3.2")
        with patch("utils.watsonx_llm.httpx.Client", return_value=mock_client) as client_cls:
            out = llm.invoke("How to fix 502?", stop=["END"])

        assert out == "Restart nginx service"
        client_cls.assert_called_once_with(timeout=120.0)
        args, kwargs = mock_client.post.call_args
        assert args[0] == "http://localhost:11434/api/chat"
        assert kwargs["json"]["model"] == "llama3.2"
        assert kwargs["json"]["stream"] is False
        assert kwargs["json"]["messages"] == [{"role": "user", "content": "How to fix 502?"}]
        assert kwargs["json"]["options"]["stop"] == ["END"]

    def test_invoke_raises_runtime_error_on_http_error(self):
        req = httpx.Request("POST", "http://localhost:11434/api/chat")
        resp = httpx.Response(500, text="model not found", request=req)
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.post.return_value = resp

        llm = OllamaLLM()
        with patch("utils.watsonx_llm.httpx.Client", return_value=mock_client):
            with pytest.raises(RuntimeError, match="HTTP 500"):
                llm.invoke("hello")

    def test_invoke_raises_runtime_error_when_unreachable(self):
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.post.side_effect = httpx.ConnectError("connection refused")

        llm = OllamaLLM()
        with patch("utils.watsonx_llm.httpx.Client", return_value=mock_client):
            with pytest.raises(RuntimeError, match="unreachable"):
                llm.invoke("hello")


class TestLLMFactories:
    def test_get_ollama_llm_uses_settings(self):
        cfg = _make_settings(ollama_url="http://ollama.local:11434", ollama_model="qwen2.5:7b")
        llm = get_ollama_llm(settings=cfg)
        assert isinstance(llm, OllamaLLM)
        assert llm.base_url == "http://ollama.local:11434"
        assert llm.model_id == "qwen2.5:7b"
        assert llm.max_tokens == cfg.llm.max_new_tokens

    def test_get_llm_defaults_to_ollama(self):
        cfg = _make_settings(provider=LLMProvider.OLLAMA)
        llm = get_llm(settings=cfg)
        assert isinstance(llm, OllamaLLM)

    def test_get_llm_watsonx_dispatch(self):
        cfg = _make_settings(
            provider=LLMProvider.WATSONX,
            wx_key="wx-key",
            wx_project="wx-proj",
        )
        sentinel = object()
        with patch("utils.watsonx_llm.WatsonxLLM", return_value=sentinel) as wx_cls:
            llm = get_llm(settings=cfg)
        assert llm is sentinel
        wx_cls.assert_called_once()

    def test_get_llm_auto_picks_ollama_without_watsonx_creds(self):
        cfg = _make_settings(provider=LLMProvider.AUTO)
        llm = get_llm(settings=cfg)
        assert isinstance(llm, OllamaLLM)

    def test_get_llm_auto_picks_watsonx_with_creds(self):
        cfg = _make_settings(
            provider=LLMProvider.AUTO,
            wx_key="wx-key",
            wx_space="wx-space",
        )
        sentinel = object()
        with patch("utils.watsonx_llm.WatsonxLLM", return_value=sentinel) as wx_cls:
            llm = get_llm(settings=cfg)
        assert llm is sentinel
        wx_cls.assert_called_once()

    def test_get_crewai_llm_ollama_config(self):
        cfg = _make_settings(
            provider=LLMProvider.OLLAMA,
            ollama_url="http://localhost:11434/",
            ollama_model="llama3.2",
        )
        fake_llm_cls = MagicMock(return_value="crewai-llm-instance")
        fake_crewai = SimpleNamespace(LLM=fake_llm_cls)
        with patch.dict(sys.modules, {"crewai": fake_crewai}):
            res = get_crewai_llm(settings=cfg, temperature=0.2, max_tokens=512)

        assert res == "crewai-llm-instance"
        fake_llm_cls.assert_called_once_with(
            model="llama3.2",
            custom_openai=True,
            base_url="http://localhost:11434/v1",
            api_key="ollama",
            temperature=0.2,
            max_tokens=512,
        )

    def test_get_crewai_llm_watsonx_fallback(self):
        cfg = _make_settings(
            provider=LLMProvider.WATSONX,
            wx_key="wx-key",
            wx_project="wx-proj",
        )
        sentinel = object()
        with patch("utils.watsonx_llm.get_watsonx_llm", return_value=sentinel) as get_wx:
            res = get_crewai_llm(settings=cfg)
        assert res is sentinel
        get_wx.assert_called_once()


class TestListOllamaModels:
    def test_returns_model_names(self):
        mock_response = MagicMock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "models": [{"name": "llama3.2:latest"}, {"name": "qwen2.5:7b"}]
        }
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.get.return_value = mock_response

        with patch("utils.watsonx_llm.httpx.Client", return_value=mock_client):
            models = list_ollama_models("http://localhost:11434/")
        assert models == ["llama3.2:latest", "qwen2.5:7b"]

    def test_returns_empty_on_failure(self):
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.__exit__.return_value = False
        mock_client.get.side_effect = httpx.ConnectError("refused")

        with patch("utils.watsonx_llm.httpx.Client", return_value=mock_client):
            assert list_ollama_models("http://localhost:11434") == []
