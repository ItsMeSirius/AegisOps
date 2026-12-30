"""
Provider-agnostic LLM interface and shared error/metadata contracts.

Higher application layers depend only on :class:`BaseLLMProvider` so the AI
backend can be swapped or tested deterministically without coupling business
logic to a vendor SDK.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, TypeVar

from pydantic import BaseModel

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class LLMProviderError(RuntimeError):
    """
    Structured error raised when an LLM provider invocation fails after retries
    or cannot proceed (e.g., missing API key, timeout, rate limit, bad JSON).
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        model: str = "",
        retryable: bool = False,
        cause: Exception | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.retryable = retryable
        self.cause = cause


def build_llm_metadata(
    *,
    provider: str,
    model: str,
    is_fallback: bool = False,
    latency_ms: float = 0.0,
    error: str | None = None,
) -> dict[str, Any]:
    """Build the standardized LLM call metadata dictionary."""
    return {
        "provider": provider,
        "model": model,
        "is_fallback": is_fallback,
        "latency_ms": round(float(latency_ms), 2),
        "error": error,
    }


class BaseLLMProvider(ABC):
    """Abstract base class for structured and free-text LLM providers."""

    provider_name: str = "base"

    @abstractmethod
    def generate_json(
        self,
        prompt: str,
        schema_model: type[SchemaT],
        system_instruction: str | None = None,
    ) -> tuple[SchemaT, dict[str, Any]]:
        """
        Generate a JSON response validated against ``schema_model``.

        Returns
        -------
        tuple[SchemaT, dict[str, Any]]
            Validated Pydantic model instance and standardized metadata
            ``{provider, model, is_fallback, latency_ms, error}``.
        """

    @abstractmethod
    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """
        Generate a plain-text response.

        Returns
        -------
        tuple[str, dict[str, Any]]
            Generated text and standardized metadata
            ``{provider, model, is_fallback, latency_ms, error}``.
        """
