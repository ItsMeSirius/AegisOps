"""
Base agent class for all Enterprise IT-Automation agents.

All specialized IT agents inherit from BaseITAgent, which provides
a common interface for creating CrewAI Agent and Task objects, using
a watsonx.ai LLM initialized via utils/watsonx_llm.py.
"""

from __future__ import annotations

import abc
from typing import Any, List, Optional

import structlog
from crewai import Agent, Task

logger = structlog.get_logger(__name__)


class BaseITAgent(abc.ABC):
    """Abstract base class for all IT automation agents.

    Subclasses must define:
      - ``role``        (str class attribute)
      - ``goal``        (str class attribute)
      - ``backstory``   (str class attribute)

    Subclasses may supply default tools via the ``default_tools`` class
    attribute or by overriding :meth:`_get_default_tools` for lazy imports.

    Usage::

        llm = get_watsonx_llm()
        agent = IncidentResponderAgent(llm=llm)
        crew_agent = agent.get_agent()
        task       = agent.get_task("Investigate CPU spike on web-01", "Root-cause analysis report")
    """

    # ------------------------------------------------------------------ #
    # Subclasses must override these                                       #
    # ------------------------------------------------------------------ #
    role: str = ""
    goal: str = ""
    backstory: str = ""
    default_tools: List[Any] = []

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Return default tool instances when ``tools`` is not supplied.

        By default this copies ``cls.default_tools``. Subclasses that import
        tools lazily may override this method instead of ``__init__``.
        """
        return list(cls.default_tools)

    def __init__(
        self,
        llm: Any,
        tools: Optional[List[Any]] = None,
        verbose: bool = True,
        allow_delegation: bool = False,
        max_iter: int = 10,
        memory: bool = True,
    ) -> None:
        """
        Parameters
        ----------
        llm:
            A WatsonxLLM (or any LangChain-compatible LLM) instance
            obtained from ``utils.watsonx_llm.get_watsonx_llm()``.
        tools:
            Optional override for the agent's tool list. When *None*,
            :meth:`_get_default_tools` is used; an explicit ``[]`` keeps
            the agent tool-free without instantiating defaults.
        verbose:
            Whether CrewAI should print the agent's reasoning steps.
        allow_delegation:
            Whether the agent may delegate sub-tasks to other agents.
        max_iter:
            Maximum reasoning iterations before the agent gives up.
        memory:
            Preference flag for Crew-level conversational memory (in
            CrewAI >=0.80, memory is configured on ``Crew``, not ``Agent``).
        """
        if not self.role or not self.goal or not self.backstory:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'role', 'goal', and 'backstory'."
            )

        self._llm = llm
        self._tools = list(tools) if tools is not None else self._get_default_tools()
        self._verbose = verbose
        self._allow_delegation = allow_delegation
        self._max_iter = max_iter
        self._memory = memory

        self._log = logger.bind(agent=self.role)
        self._log.info("agent.initialised", tools=[t.__class__.__name__ for t in self._tools])

    # ------------------------------------------------------------------ #
    # Public interface                                                     #
    # ------------------------------------------------------------------ #

    def get_agent(self) -> Agent:
        """Return a configured :class:`crewai.Agent` ready to join a Crew.

        Returns
        -------
        crewai.Agent
            A fully-wired CrewAI agent with the class-defined role, goal,
            backstory, tools, and the watsonx.ai LLM.
        """
        return Agent(
            role=self.role,
            goal=self.goal,
            backstory=self.backstory,
            tools=self._tools,
            llm=self._llm,
            verbose=self._verbose,
            allow_delegation=self._allow_delegation,
            max_iter=self._max_iter,
        )

    def get_task(
        self,
        description: str,
        expected_output: str,
        async_execution: bool = False,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Create a :class:`crewai.Task` assigned to this agent.

        Parameters
        ----------
        description:
            Natural-language description of what the agent must accomplish.
        expected_output:
            Description of the format/content the task result should have.
        async_execution:
            Whether CrewAI should execute this task asynchronously.
        context:
            Optional list of upstream tasks whose output feeds this one.

        Returns
        -------
        crewai.Task
        """
        self._log.debug(
            "task.created",
            description=description[:80],
            expected_output=expected_output[:80],
        )
        task_kwargs: dict[str, Any] = {
            "description": description,
            "expected_output": expected_output,
            "agent": self.get_agent(),
            "async_execution": async_execution,
        }
        if context:
            task_kwargs["context"] = context
        return Task(**task_kwargs)

    # ------------------------------------------------------------------ #
    # Helpers for subclasses                                               #
    # ------------------------------------------------------------------ #

    @property
    def llm(self) -> Any:
        """The underlying LLM instance."""
        return self._llm

    @property
    def tools(self) -> List[Any]:
        """The active tool list for this agent."""
        return self._tools

    @property
    def verbose(self) -> bool:
        """Whether verbose logging is enabled on the agent."""
        return self._verbose

    @property
    def allow_delegation(self) -> bool:
        """Whether the agent may delegate sub-tasks to other agents."""
        return self._allow_delegation

    @property
    def max_iter(self) -> int:
        """Maximum reasoning iterations allowed per task."""
        return self._max_iter

    @property
    def memory(self) -> bool:
        """Whether Crew-level memory is preferred for this agent."""
        return self._memory

    def __repr__(self) -> str:
        return (
            f"<{self.__class__.__name__} role={self.role!r} "
            f"tools={[t.__class__.__name__ for t in self._tools]}>"
        )
