"""
Internal helper utilities for orchestrating CrewAI agents and configured LLMs
(local Ollama by default, or IBM watsonx.ai) from LangGraph nodes.

Provides:
- ``resolve_llm``: Lazily obtains the active LLM via ``utils.watsonx_llm.get_llm``
  without crashing in offline/test environments where credentials are absent.
- ``run_agent_task``: Executes a named task on a CrewAI ``BaseITAgent`` subclass
  (converting ``OllamaLLM`` via ``utils.watsonx_llm.get_crewai_llm``), with
  graceful fallback to direct ``llm.invoke()`` and deterministic heuristics.
- ``model_to_dict``: Normalises Pydantic v2 models or plain dicts into dicts.
"""

from __future__ import annotations

import importlib
from typing import Any, Callable, Type

from pydantic import BaseModel

from utils.logger import get_logger

log = get_logger(__name__)


def model_to_dict(obj: BaseModel | dict[str, Any] | None) -> dict[str, Any]:
    """Convert a Pydantic BaseModel or dict into a plain JSON-friendly dict."""
    if obj is None:
        return {}
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return dict(obj)
    raise TypeError(f"Expected BaseModel or dict, got {type(obj).__name__}")


def resolve_llm(llm: Any = None) -> Any | None:
    """
    Return *llm* if provided, otherwise obtain the configured LLM via
    ``utils.watsonx_llm.get_llm()`` (local Ollama by default; watsonx.ai when
    configured).

    Returns ``None`` (and logs a debug message) when initialisation fails (e.g.,
    ``provider="watsonx"`` without credentials).
    """
    if llm is not None:
        return llm
    try:
        from utils.watsonx_llm import get_llm

        return get_llm()
    except Exception as exc:
        log.debug("llm_unavailable_using_fallback", reason=str(exc))
        return None


def _is_ollama_llm(llm: Any) -> bool:
    """Return True when *llm* is an OllamaLLM instance (not a MagicMock)."""
    return (
        getattr(llm, "_llm_type", None) == "ollama"
        or getattr(llm, "provider_name", None) == "ollama"
    )


def _resolve_crewai_llm(llm: Any) -> Any:
    """
    Convert a LangChain ``OllamaLLM`` to a native ``crewai.LLM`` via
    ``utils.watsonx_llm.get_crewai_llm`` (avoiding ``litellm``). Other LLM
    objects (``WatsonxLLM``, ``crewai.LLM``, mocks) are returned unchanged.
    """
    if not _is_ollama_llm(llm):
        return llm

    from config.settings import LLMProvider, Settings, get_settings
    from utils.watsonx_llm import get_crewai_llm

    cfg = get_settings()
    if getattr(getattr(cfg, "llm", None), "provider", None) != LLMProvider.OLLAMA:
        override_cfg = Settings.__new__(Settings)
        override_cfg.watsonx = cfg.watsonx
        override_cfg.ollama = cfg.ollama
        override_cfg.llm = cfg.llm.model_copy(update={"provider": LLMProvider.OLLAMA})
        cfg = override_cfg

    return get_crewai_llm(
        settings=cfg,
        model_id=getattr(llm, "model_id", None),
        base_url=getattr(llm, "base_url", None),
        temperature=getattr(llm, "temperature", None),
        max_tokens=getattr(llm, "max_tokens", None),
    )


def _resolve_agent_cls(agent_ref: Type[Any] | str) -> Type[Any]:
    """Resolve an agent class or ``'module.path:ClassName'`` lazily."""
    if isinstance(agent_ref, str):
        module_path, class_name = agent_ref.split(":", 1)
        module = importlib.import_module(module_path)
        return getattr(module, class_name)
    return agent_ref


def _agent_label(agent_ref: Type[Any] | str) -> str:
    if isinstance(agent_ref, str):
        return agent_ref.split(":", 1)[-1]
    return str(getattr(agent_ref, "role", getattr(agent_ref, "__name__", str(agent_ref))))


def _extract_text(response: Any) -> str:
    """Normalise outputs from CrewOutput, LangChain AIMessage, or strings."""
    if response is None:
        return ""
    if isinstance(response, str):
        return response
    if hasattr(response, "raw") and isinstance(response.raw, str):
        return response.raw
    if hasattr(response, "content") and isinstance(response.content, str):
        return response.content
    return str(response)


def run_agent_task(
    agent_cls: Type[Any] | str,
    task_method: str,
    task_kwargs: dict[str, Any],
    *,
    llm: Any = None,
    fallback_prompt: str = "",
    fallback_fn: Callable[[], str] | None = None,
) -> tuple[str, str]:
    """
    Execute a task through a CrewAI agent, falling back cleanly when needed.

    Execution order:
    1. If *llm* is available, resolve any ``OllamaLLM`` via ``get_crewai_llm``,
       instantiate *agent_cls(llm=crewai_llm, tools=[], verbose=False)*,
       create the CrewAI ``Task`` via ``task_method(**task_kwargs)``, and run a
       single-agent ``Crew.kickoff()``.
    2. If CrewAI agent construction or execution fails (e.g. a mock LLM in unit
       tests, or an unconfigured environment), invoke ``llm.invoke`` directly
       with the task prompt.
    3. If no *llm* is available or invocation fails, return ``fallback_fn()``.

    Returns
    -------
    tuple[str, str]
        ``(output_text, execution_mode)`` where ``execution_mode`` is one of
        ``"crewai"``, ``"llm"``, or ``"heuristic"``.
    """
    agent_name = _agent_label(agent_cls)

    if llm is not None:
        # 1. Try full CrewAI agent + task + Crew execution
        try:
            from crewai import Crew, Process

            resolved_cls = _resolve_agent_cls(agent_cls)
            crewai_llm = _resolve_crewai_llm(llm)
            agent_wrapper = resolved_cls(llm=crewai_llm, tools=[], verbose=False)
            crew_task = getattr(agent_wrapper, task_method)(**task_kwargs)
            crew = Crew(
                agents=[crew_task.agent],
                tasks=[crew_task],
                process=Process.sequential,
                verbose=False,
            )
            output = _extract_text(crew.kickoff())
            if output:
                return output, "crewai"
        except Exception as exc:
            log.debug(
                "crewai_execution_fallback",
                agent=agent_name,
                task=task_method,
                reason=str(exc),
            )

        # 2. Try direct LLM invocation (works with OllamaLLM, WatsonxLLM, and MagicMock)
        prompt = fallback_prompt or (
            f"Role: {agent_name}\n"
            f"Task: {task_method}\n"
            f"Inputs: {task_kwargs}"
        )
        try:
            if hasattr(llm, "invoke"):
                output = _extract_text(llm.invoke(prompt))
                if output:
                    return output, "llm"
            elif callable(llm):
                output = _extract_text(llm(prompt))
                if output:
                    return output, "llm"
        except Exception as exc:
            log.warning(
                "direct_llm_invocation_failed",
                agent=agent_name,
                task=task_method,
                error=str(exc),
            )

    # 3. Deterministic heuristic fallback
    if fallback_fn is not None:
        return fallback_fn(), "heuristic"
    return "", "heuristic"
