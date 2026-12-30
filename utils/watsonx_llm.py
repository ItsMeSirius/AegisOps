"""
utils/watsonx_llm.py
LLM factory and wrappers for local Ollama (default) and IBM watsonx.ai.

Provides LangChain-compatible LLM instances (``OllamaLLM``, ``WatsonxLLM``),
provider-aware dispatch (``get_llm``), a CrewAI native LLM factory
(``get_crewai_llm``), and Ollama model discovery (``list_ollama_models``).

Usage::

    from utils.watsonx_llm import get_llm, get_ollama_llm, get_watsonx_llm
    llm = get_llm()  # Respects LLM_PROVIDER (defaults to local Ollama)
    response = llm.invoke("What is the root cause of a CPU spike?")
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Any

import httpx
from langchain_core.language_models.llms import LLM as LangChainBaseLLM
from langchain_ibm import WatsonxLLM

from config.settings import GeminiSettings, LLMProvider, OllamaSettings, Settings, get_settings
from utils.logger import get_logger

if TYPE_CHECKING:
    from langchain_core.callbacks import CallbackManagerForLLMRun

logger = get_logger(__name__)


class OllamaLLM(LangChainBaseLLM):
    """
    LangChain-compatible LLM backed by a local Ollama server (``/api/chat``).

    Uses ``httpx.Client`` so no extra Ollama SDK package is required.
    """

    model_id: str = "llama3.2"
    base_url: str = "http://localhost:11434"
    temperature: float = 0.1
    max_tokens: int = 1024
    top_p: float = 0.95
    top_k: int = 50
    repeat_penalty: float = 1.1
    timeout_seconds: float = 120.0

    @property
    def _llm_type(self) -> str:
        return "ollama"

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "base_url": self.base_url,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "repeat_penalty": self.repeat_penalty,
            "timeout_seconds": self.timeout_seconds,
        }

    def _call(
        self,
        prompt: str,
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> str:
        """Send a chat completion request to Ollama ``/api/chat``."""
        url = f"{self.base_url.rstrip('/')}/api/chat"
        options: dict[str, Any] = {
            "temperature": self.temperature,
            "num_predict": self.max_tokens,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "repeat_penalty": self.repeat_penalty,
        }
        if stop:
            options["stop"] = stop

        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": options,
        }

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response = client.post(url, json=payload)
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            detail = exc.response.text
            raise RuntimeError(
                f"Ollama API returned HTTP {status_code} from {url}: {detail}"
            ) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"Ollama server unreachable at {url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise RuntimeError(
                f"Ollama server at {url} returned invalid JSON: {exc}"
            ) from exc

        if isinstance(data, dict):
            if "error" in data and "message" not in data:
                raise RuntimeError(f"Ollama API error from {url}: {data['error']}")
            message = data.get("message")
            if isinstance(message, dict) and "content" in message:
                return str(message["content"])
            if "response" in data:
                return str(data["response"])

        raise RuntimeError(f"Unexpected Ollama response payload from {url}: {data!r}")


class GeminiLangChainLLM(LangChainBaseLLM):
    """LangChain-compatible LLM wrapper backed by the official ``google-genai`` SDK."""

    model: str = "gemini-2.5-flash"
    api_key: str = ""
    temperature: float = 0.1
    max_tokens: int = 1024
    timeout_seconds: float = 45.0

    @property
    def _llm_type(self) -> str:
        return "gemini"

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "timeout_seconds": self.timeout_seconds,
        }

    def _call(
        self,
        prompt: str,
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> str:
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY is not set. Add GEMINI_API_KEY to .env to use Gemini."
            )

        from google import genai
        from google.genai import types

        timeout_ms = int(max(1, round(self.timeout_seconds * 1000)))
        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        config_kwargs: dict[str, Any] = {
            "temperature": self.temperature,
            "max_output_tokens": self.max_tokens,
            "http_options": types.HttpOptions(timeout=timeout_ms),
        }
        if stop:
            config_kwargs["stop_sequences"] = stop

        response = client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        return (getattr(response, "text", None) or "").strip()


def get_gemini_llm(
    *,
    model_id: str | None = None,
    api_key: str | None = None,
    settings: Settings | None = None,
    **extra_params: Any,
) -> GeminiLangChainLLM:
    """Create and return a configured :class:`GeminiLangChainLLM` instance."""
    cfg = settings or get_settings()
    gemini_cfg = getattr(cfg, "gemini", None) or GeminiSettings()
    llm_cfg = cfg.llm

    effective_model = model_id or gemini_cfg.model
    effective_key = api_key if api_key is not None else gemini_cfg.api_key
    params = dict(extra_params)
    temperature = params.pop("temperature", llm_cfg.temperature)
    max_tokens = params.pop("max_tokens", params.pop("max_new_tokens", llm_cfg.max_tokens if hasattr(llm_cfg, "max_tokens") else llm_cfg.max_new_tokens))
    timeout_seconds = params.pop("timeout_seconds", gemini_cfg.timeout_seconds)

    logger.info("initialising_gemini_llm", model=effective_model)
    return GeminiLangChainLLM(
        model=effective_model,
        api_key=effective_key,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
        **params,
    )


def _build_params(settings: Settings) -> dict[str, Any]:
    """
    Translate LLM settings into the ``params`` dict expected by WatsonxLLM.

    The parameter names follow the watsonx.ai TextGenParameters schema.
    """
    llm_cfg = settings.llm
    return {
        "max_new_tokens": llm_cfg.max_new_tokens,
        "min_new_tokens": llm_cfg.min_new_tokens,
        "temperature": llm_cfg.temperature,
        "top_p": llm_cfg.top_p,
        "top_k": llm_cfg.top_k,
        "repetition_penalty": llm_cfg.repetition_penalty,
    }


def _resolve_provider(
    provider: str | LLMProvider | None,
    settings: Settings,
) -> LLMProvider:
    """Resolve explicit/configured provider (including ``auto``) to ``ollama`` or ``watsonx``."""
    raw = provider if provider is not None else settings.llm.provider
    resolved = (
        raw
        if isinstance(raw, LLMProvider)
        else LLMProvider(str(raw).strip().lower())
    )

    if resolved == LLMProvider.AUTO:
        wx = settings.watsonx
        if wx.api_key and (wx.project_id or wx.space_id):
            return LLMProvider.WATSONX
        return LLMProvider.OLLAMA

    return resolved


def get_ollama_llm(
    *,
    model_id: str | None = None,
    base_url: str | None = None,
    settings: Settings | None = None,
    **extra_params: Any,
) -> OllamaLLM:
    """
    Create and return a configured :class:`OllamaLLM` instance.

    Parameters
    ----------
    model_id:
        Override ``OLLAMA_MODEL_ID`` (e.g. ``"llama3.2"``).
    base_url:
        Override ``OLLAMA_BASE_URL`` (e.g. ``"http://localhost:11434"``).
    settings:
        Optional custom :class:`~config.settings.Settings` instance.
    **extra_params:
        Overrides for ``OllamaLLM`` parameters (``temperature``, ``max_tokens``,
        ``top_p``, ``top_k``, ``repeat_penalty``, ``timeout_seconds``).
    """
    cfg = settings or get_settings()
    ollama_cfg = getattr(cfg, "ollama", None) or OllamaSettings()
    llm_cfg = cfg.llm

    effective_model_id = model_id or ollama_cfg.model_id
    effective_base_url = base_url or ollama_cfg.base_url

    params = dict(extra_params)
    temperature = params.pop("temperature", llm_cfg.temperature)
    max_tokens = params.pop("max_tokens", params.pop("max_new_tokens", llm_cfg.max_new_tokens))
    top_p = params.pop("top_p", llm_cfg.top_p)
    top_k = params.pop("top_k", llm_cfg.top_k)
    repeat_penalty = params.pop(
        "repeat_penalty", params.pop("repetition_penalty", llm_cfg.repetition_penalty)
    )
    timeout_seconds = params.pop("timeout_seconds", ollama_cfg.timeout_seconds)

    logger.info(
        "initialising_ollama_llm",
        model_id=effective_model_id,
        base_url=effective_base_url,
    )

    return OllamaLLM(
        model_id=effective_model_id,
        base_url=effective_base_url,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        top_k=top_k,
        repeat_penalty=repeat_penalty,
        timeout_seconds=timeout_seconds,
        **params,
    )


def get_watsonx_llm(
    *,
    model_id: str | None = None,
    settings: Settings | None = None,
    streaming: bool = False,
    **extra_params: Any,
) -> WatsonxLLM:
    """
    Create and return a configured :class:`~langchain_ibm.WatsonxLLM` instance.

    Parameters
    ----------
    model_id:
        Override the model ID from settings (e.g. ``"ibm/granite-13b-chat-v2"``).
    settings:
        Provide a custom :class:`~config.settings.Settings` object; falls back
        to the global cached singleton.
    streaming:
        Enable streaming token output (useful for real-time CLI feedback).
    **extra_params:
        Any additional generation parameters to merge into the defaults.

    Returns
    -------
    WatsonxLLM
        A LangChain-compatible LLM bound to your watsonx.ai project.

    Raises
    ------
    ValueError
        If WATSONX_API_KEY or WATSONX_PROJECT_ID / WATSONX_SPACE_ID is missing.
    """
    cfg = settings or get_settings()
    wx = cfg.watsonx

    if not wx.api_key:
        raise ValueError(
            "WATSONX_API_KEY is not set. "
            "Copy .env.example to .env and add your IBM Cloud API key."
        )

    effective_model_id = model_id or wx.model_id
    params = {**_build_params(cfg), **extra_params}

    # Determine whether to use project_id or space_id
    scope_kwargs: dict[str, str] = {}
    if wx.project_id:
        scope_kwargs["project_id"] = wx.project_id
    elif wx.space_id:
        scope_kwargs["space_id"] = wx.space_id
    else:
        raise ValueError(
            "Either WATSONX_PROJECT_ID or WATSONX_SPACE_ID must be set."
        )

    logger.info(
        "initialising_watsonx_llm",
        model_id=effective_model_id,
        url=wx.url,
        scope=list(scope_kwargs.keys())[0],
        streaming=streaming,
    )

    llm = WatsonxLLM(
        model_id=effective_model_id,
        url=wx.url,
        apikey=wx.api_key,
        params=params,
        streaming=streaming,
        **scope_kwargs,
    )

    return llm


def get_llm(
    *,
    provider: str | LLMProvider | None = None,
    model_id: str | None = None,
    settings: Settings | None = None,
    streaming: bool = False,
    **extra_params: Any,
) -> GeminiLangChainLLM | OllamaLLM | WatsonxLLM:
    """
    Create and return the active LangChain LLM according to ``provider`` or ``settings.llm.provider``.

    Dispatches:
    - ``"gemini"``  → :func:`get_gemini_llm`
    - ``"ollama"``  → :func:`get_ollama_llm`
    - ``"watsonx"`` → :func:`get_watsonx_llm`
    - ``"auto"``    → ``"gemini"`` if ``GEMINI_API_KEY`` is set, else ``"watsonx"``
      when ``WATSONX_API_KEY`` and (``WATSONX_PROJECT_ID`` or ``WATSONX_SPACE_ID``)
      are set, else ``"ollama"``.
    """
    cfg = settings or get_settings()
    if isinstance(provider, str) and provider.strip().lower() == "gemini":
        return get_gemini_llm(model_id=model_id, settings=cfg, **extra_params)

    resolved = _resolve_provider(provider, cfg)
    if (
        (provider is None and cfg.llm.provider == LLMProvider.AUTO)
        or provider == LLMProvider.AUTO
        or (isinstance(provider, str) and provider.strip().lower() == "auto")
    ):
        gemini_cfg = getattr(cfg, "gemini", None)
        if gemini_cfg is not None and getattr(gemini_cfg, "api_key", ""):
            return get_gemini_llm(model_id=model_id, settings=cfg, **extra_params)

    if resolved == LLMProvider.WATSONX:
        return get_watsonx_llm(
            model_id=model_id,
            settings=cfg,
            streaming=streaming,
            **extra_params,
        )

    return get_ollama_llm(
        model_id=model_id,
        settings=cfg,
        **extra_params,
    )


def get_crewai_llm(
    *,
    settings: Settings | None = None,
    model_id: str | None = None,
    base_url: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> Any:
    """
    Return a CrewAI-compatible LLM for the configured provider.

    When resolved to ``ollama``, lazily imports ``crewai.LLM`` and connects via
    Ollama's OpenAI-compatible ``/v1`` endpoint (``custom_openai=True``) so
    ``litellm`` is not required. When resolved to ``watsonx``, returns
    :func:`get_watsonx_llm`.
    """
    cfg = settings or get_settings()
    resolved = _resolve_provider(None, cfg)

    if resolved == LLMProvider.WATSONX:
        extra: dict[str, Any] = {}
        if temperature is not None:
            extra["temperature"] = temperature
        if max_tokens is not None:
            extra["max_new_tokens"] = max_tokens
        return get_watsonx_llm(model_id=model_id, settings=cfg, **extra)

    ollama_cfg = getattr(cfg, "ollama", None) or OllamaSettings()
    effective_model_id = (model_id or ollama_cfg.model_id).removeprefix("ollama/")
    effective_base_url = (base_url or ollama_cfg.base_url).rstrip("/")
    effective_temperature = cfg.llm.temperature if temperature is None else temperature
    effective_max_tokens = cfg.llm.max_new_tokens if max_tokens is None else max_tokens

    from crewai import LLM as CrewAILLM

    logger.info(
        "initialising_crewai_ollama_llm",
        model_id=effective_model_id,
        base_url=f"{effective_base_url}/v1",
    )

    return CrewAILLM(
        model=effective_model_id,
        custom_openai=True,
        base_url=f"{effective_base_url}/v1",
        api_key="ollama",
        temperature=effective_temperature,
        max_tokens=effective_max_tokens,
    )


def list_ollama_models(
    base_url: str | None = None,
    timeout: float = 1.0,
) -> list[str]:
    """
    Query Ollama ``GET /api/tags`` and return available model names.

    Returns an empty list on any connection or HTTP error.
    """
    if base_url is not None:
        effective_base_url = base_url.rstrip("/")
    else:
        try:
            effective_base_url = get_settings().ollama.base_url.rstrip("/")
        except Exception:
            effective_base_url = "http://localhost:11434"

    url = f"{effective_base_url}/api/tags"
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.get(url)
            response.raise_for_status()
            data = response.json()
        models = data.get("models", []) if isinstance(data, dict) else []
        return [
            str(entry["name"])
            for entry in models
            if isinstance(entry, dict) and entry.get("name")
        ]
    except Exception as exc:
        logger.debug("list_ollama_models_failed", url=url, error=str(exc))
        return []


@lru_cache(maxsize=4)
def get_cached_llm(
    model_id: str | None = None,
    streaming: bool = False,
) -> WatsonxLLM:
    """
    Cached variant of :func:`get_watsonx_llm`.

    Uses the global settings singleton so there is at most one LLM instance
    per (model_id, streaming) combination — avoids re-authenticating on every
    agent invocation.

    .. warning::
        Do **not** use this in tests; it caches across test cases.
        Use :func:`get_watsonx_llm` with an injected ``settings`` instead.
    """
    return get_watsonx_llm(model_id=model_id, streaming=streaming)
