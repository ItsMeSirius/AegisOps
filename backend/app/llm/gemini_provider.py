"""
Google Gemini LLM provider built on the official ``google-genai`` SDK.

Supports strict Pydantic structured JSON outputs, configurable request
timeouts, exponential-backoff retries on transient errors, and explicit
``LLMProviderError`` reporting so upstream layers can perform controlled,
transparent fallback without pretending AI inference succeeded.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.logging import get_logger
from app.llm.base import (
    BaseLLMProvider,
    LLMProviderError,
    SchemaT,
    build_llm_metadata,
)

logger = get_logger(__name__)

_RETRYABLE_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504})
_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


def _extract_json_payload(raw_text: str) -> str:
    """
    Clean raw LLM output by stripping markdown code fences or surrounding prose
    so valid JSON objects/arrays can be parsed cleanly.
    """
    cleaned = raw_text.strip()
    fence_match = _FENCE_PATTERN.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    if cleaned.startswith("{") or cleaned.startswith("["):
        return cleaned

    obj_start = cleaned.find("{")
    obj_end = cleaned.rfind("}")
    if obj_start != -1 and obj_end > obj_start:
        return cleaned[obj_start : obj_end + 1].strip()

    arr_start = cleaned.find("[")
    arr_end = cleaned.rfind("]")
    if arr_start != -1 and arr_end > arr_start:
        return cleaned[arr_start : arr_end + 1].strip()

    return cleaned


def _is_retryable_exception(exc: Exception) -> bool:
    """Determine whether an exception represents a transient, retryable condition."""
    if isinstance(exc, LLMProviderError):
        return exc.retryable
    if isinstance(exc, genai_errors.APIError):
        return getattr(exc, "code", None) in _RETRYABLE_HTTP_CODES
    if isinstance(
        exc,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.TransportError,
        ),
    ):
        return True
    return False


class GeminiProvider(BaseLLMProvider):
    """Google Gemini provider using ``google.genai.Client``."""

    provider_name: str = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        retry_base_delay: float = 0.5,
        client: Any | None = None,
    ) -> None:
        settings = get_settings()
        self.api_key: str = (api_key if api_key is not None else settings.GEMINI_API_KEY).strip()
        self.model: str = (model or settings.GEMINI_MODEL).strip()
        self.timeout_seconds: float = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else float(settings.GEMINI_TIMEOUT_SECONDS)
        )
        self.max_retries: int = (
            int(max_retries) if max_retries is not None else int(settings.GEMINI_MAX_RETRIES)
        )
        self.retry_base_delay: float = max(0.0, float(retry_base_delay))
        self._injected_client: Any | None = client
        self._client: Any | None = client

    @property
    def is_configured(self) -> bool:
        """Return True if an API key or injected test client is available."""
        return bool(self.api_key) or self._injected_client is not None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise LLMProviderError(
                "GEMINI_API_KEY is not configured.",
                provider=self.provider_name,
                model=self.model,
                retryable=False,
            )
        timeout_ms = int(max(1, round(self.timeout_seconds * 1000)))
        self._client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        return self._client

    def _build_config(
        self,
        *,
        system_instruction: str | None = None,
        schema_model: type[SchemaT] | None = None,
    ) -> types.GenerateContentConfig:
        timeout_ms = int(max(1, round(self.timeout_seconds * 1000)))
        config_kwargs: dict[str, Any] = {
            "http_options": types.HttpOptions(timeout=timeout_ms),
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction
        if schema_model is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = schema_model
        return types.GenerateContentConfig(**config_kwargs)

    @staticmethod
    def _extract_response_text(response: Any) -> str:
        try:
            text = getattr(response, "text", None)
        except Exception as exc:
            raise LLMProviderError(
                f"Gemini response could not be decoded as text: {exc}",
                provider="gemini",
                retryable=False,
                cause=exc if isinstance(exc, Exception) else None,
            ) from exc
        if isinstance(text, str) and text.strip():
            return text
        return ""

    def _execute_with_retry(self, operation_name: str, fn: Any) -> tuple[Any, float]:
        """Run ``fn()`` with bounded exponential backoff retries and elapsed timing."""
        client = self._get_client()
        overall_start = time.perf_counter()
        last_exc: Exception | None = None
        total_attempts = max(1, self.max_retries + 1)

        for attempt in range(total_attempts):
            elapsed_seconds = time.perf_counter() - overall_start
            if attempt > 0 and elapsed_seconds >= self.timeout_seconds:
                break

            try:
                result = fn(client)
                latency_ms = (time.perf_counter() - overall_start) * 1000.0
                return result, latency_ms
            except Exception as exc:
                last_exc = exc
                retryable = _is_retryable_exception(exc)
                has_more_attempts = attempt < (total_attempts - 1)
                logger.warning(
                    "gemini_call_attempt_failed",
                    operation=operation_name,
                    model=self.model,
                    attempt=attempt + 1,
                    total_attempts=total_attempts,
                    retryable=retryable,
                    error=str(exc),
                )
                if not retryable or not has_more_attempts:
                    break
                delay = self.retry_base_delay * (2**attempt)
                remaining_budget = max(0.0, self.timeout_seconds - (time.perf_counter() - overall_start))
                sleep_seconds = min(delay, remaining_budget)
                if sleep_seconds > 0:
                    time.sleep(sleep_seconds)

        if isinstance(last_exc, LLMProviderError):
            raise last_exc

        message = f"Gemini {operation_name} failed for model '{self.model}': {last_exc}"
        raise LLMProviderError(
            message,
            provider=self.provider_name,
            model=self.model,
            retryable=_is_retryable_exception(last_exc) if last_exc else False,
            cause=last_exc,
        ) from last_exc

    def generate_json(
        self,
        prompt: str,
        schema_model: type[SchemaT],
        system_instruction: str | None = None,
    ) -> tuple[SchemaT, dict[str, Any]]:
        """
        Invoke Gemini with structured output schema and validate against ``schema_model``.
        """
        config = self._build_config(
            system_instruction=system_instruction,
            schema_model=schema_model,
        )

        def _invoke(client: Any) -> SchemaT:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )
            parsed_obj = getattr(response, "parsed", None)
            if isinstance(parsed_obj, schema_model):
                return parsed_obj
            if isinstance(parsed_obj, dict):
                try:
                    return schema_model.model_validate(parsed_obj)
                except ValidationError as exc:
                    raise LLMProviderError(
                        f"Gemini parsed payload failed schema validation: {exc}",
                        provider=self.provider_name,
                        model=self.model,
                        retryable=True,
                        cause=exc,
                    ) from exc

            raw_text = self._extract_response_text(response)
            if not raw_text:
                raise LLMProviderError(
                    "Gemini returned an empty response when structured JSON was expected.",
                    provider=self.provider_name,
                    model=self.model,
                    retryable=True,
                )

            json_text = _extract_json_payload(raw_text)
            try:
                return schema_model.model_validate_json(json_text)
            except ValidationError as exc:
                raise LLMProviderError(
                    f"Gemini returned invalid JSON for schema {schema_model.__name__}: {exc}",
                    provider=self.provider_name,
                    model=self.model,
                    retryable=True,
                    cause=exc,
                ) from exc

        parsed_model, latency_ms = self._execute_with_retry("generate_json", _invoke)
        metadata = build_llm_metadata(
            provider=self.provider_name,
            model=self.model,
            is_fallback=False,
            latency_ms=latency_ms,
            error=None,
        )
        return parsed_model, metadata

    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """
        Invoke Gemini for plain-text generation and return ``(text, metadata)``.
        """
        config = self._build_config(
            system_instruction=system_instruction,
            schema_model=None,
        )

        def _invoke(client: Any) -> str:
            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )
            text = self._extract_response_text(response)
            if not text:
                raise LLMProviderError(
                    "Gemini returned an empty text response.",
                    provider=self.provider_name,
                    model=self.model,
                    retryable=True,
                )
            return text.strip()

        text, latency_ms = self._execute_with_retry("generate_text", _invoke)
        metadata = build_llm_metadata(
            provider=self.provider_name,
            model=self.model,
            is_fallback=False,
            latency_ms=latency_ms,
            error=None,
        )
        return text, metadata


def get_llm_provider() -> BaseLLMProvider:
    """Factory returning the configured primary LLM provider."""
    return GeminiProvider()
