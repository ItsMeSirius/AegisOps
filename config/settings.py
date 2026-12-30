"""
config/settings.py
Application settings loaded from environment variables using pydantic-settings.
All settings have sensible defaults so the app can start without a full .env file.
"""

from __future__ import annotations

from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Environment(str, Enum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogFormat(str, Enum):
    JSON = "json"
    CONSOLE = "console"


class CrewProcess(str, Enum):
    SEQUENTIAL = "sequential"
    HIERARCHICAL = "hierarchical"


class SnmpVersion(str, Enum):
    V1 = "1"
    V2C = "2c"
    V3 = "3"


class ItsmTool(str, Enum):
    JIRA = "jira"
    SERVICENOW = "servicenow"
    NONE = "none"


class LLMProvider(str, Enum):
    OLLAMA = "ollama"
    WATSONX = "watsonx"
    AUTO = "auto"


# ---------------------------------------------------------------------------
# Settings groups
# ---------------------------------------------------------------------------

class WatsonxSettings(BaseSettings):
    """IBM watsonx.ai connection and generation parameters."""

    model_config = SettingsConfigDict(
        env_prefix="WATSONX_",
        env_file=".env",
        extra="ignore",
    )

    api_key: str = Field(default="", description="IBM Cloud API key")
    project_id: str = Field(default="", description="watsonx.ai project ID")
    space_id: str = Field(default="", description="watsonx.ai space ID (alternative to project_id)")
    url: str = Field(
        default="https://us-south.ml.cloud.ibm.com",
        description="watsonx.ai endpoint URL",
    )
    model_id: str = Field(
        default="ibm/granite-3-8b-instruct",
        description="Model deployment ID or foundation model ID",
    )

    @model_validator(mode="after")
    def _require_project_or_space(self) -> "WatsonxSettings":
        if not self.api_key:
            # Allow empty for unit tests; warn at runtime
            return self
        if not self.project_id and not self.space_id:
            raise ValueError(
                "Either WATSONX_PROJECT_ID or WATSONX_SPACE_ID must be set when WATSONX_API_KEY is provided."
            )
        return self


class GeminiSettings(BaseSettings):
    """Google Gemini API connection and generation parameters."""

    model_config = SettingsConfigDict(
        env_prefix="GEMINI_",
        env_file=".env",
        extra="ignore",
    )

    api_key: str = Field(default="", description="Google Gemini API key")
    model: str = Field(
        default="gemini-2.5-flash",
        description="Gemini model identifier",
    )
    timeout_seconds: float = Field(
        default=45.0,
        ge=1.0,
        description="Request timeout in seconds for Gemini API calls",
    )
    max_retries: int = Field(
        default=2,
        ge=0,
        description="Maximum retry attempts on transient Gemini errors",
    )


class OllamaSettings(BaseSettings):
    """Local Ollama server connection and model parameters."""

    model_config = SettingsConfigDict(
        env_prefix="OLLAMA_",
        env_file=".env",
        extra="ignore",
    )

    base_url: str = Field(
        default="http://localhost:11434",
        description="Ollama server base URL",
    )
    model_id: str = Field(
        default="llama3.2",
        description="Ollama model name or tag (e.g. llama3.2, qwen2.5:7b)",
    )
    timeout_seconds: float = Field(
        default=120.0,
        ge=1.0,
        description="HTTP timeout in seconds for Ollama requests",
    )


class LLMSettings(BaseSettings):
    """LLM provider selection and text-generation hyper-parameters."""

    model_config = SettingsConfigDict(
        env_prefix="LLM_",
        env_file=".env",
        extra="ignore",
    )

    provider: LLMProvider = Field(
        default=LLMProvider.OLLAMA,
        description="LLM backend provider: ollama | watsonx | auto",
    )
    max_new_tokens: int = Field(default=1024, ge=1, le=8192)
    min_new_tokens: int = Field(default=10, ge=1)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    top_p: float = Field(default=0.95, ge=0.0, le=1.0)
    top_k: int = Field(default=50, ge=1)
    repetition_penalty: float = Field(default=1.1, ge=1.0)


class AppSettings(BaseSettings):
    """Core application settings."""

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        extra="ignore",
    )

    env: Environment = Field(default=Environment.DEVELOPMENT)
    log_level: LogLevel = Field(default=LogLevel.INFO)
    log_format: LogFormat = Field(default=LogFormat.CONSOLE)
    max_concurrent_tasks: int = Field(default=10, ge=1)
    task_timeout_seconds: int = Field(default=300, ge=10)


class AgentSettings(BaseSettings):
    """CrewAI / LangGraph agent-level settings."""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_",
        env_file=".env",
        extra="ignore",
    )

    max_iterations: int = Field(default=15, ge=1, le=50)
    verbose: bool = Field(default=True)
    crew_process: CrewProcess = Field(default=CrewProcess.SEQUENTIAL)


class SshSettings(BaseSettings):
    """SSH connectivity defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SSH_",
        env_file=".env",
        extra="ignore",
    )

    default_username: str = Field(default="admin")
    default_port: int = Field(default=22)
    key_path: Path = Field(default=Path("~/.ssh/id_rsa"))
    timeout_seconds: int = Field(default=30, ge=1)


class SnmpSettings(BaseSettings):
    """SNMP polling defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SNMP_",
        env_file=".env",
        extra="ignore",
    )

    community_string: str = Field(default="public")
    version: SnmpVersion = Field(default=SnmpVersion.V2C)
    port: int = Field(default=161)
    timeout_seconds: int = Field(default=10, ge=1)


class ItsmSettings(BaseSettings):
    """ITSM (Jira / ServiceNow) integration."""

    model_config = SettingsConfigDict(
        env_prefix="ITSM_",
        env_file=".env",
        extra="ignore",
    )

    tool: ItsmTool = Field(default=ItsmTool.NONE)
    url: str = Field(default="")
    api_token: str = Field(default="")
    project_key: str = Field(default="ITOPS")


class AlertingSettings(BaseSettings):
    """Alerting / notification settings."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    slack_webhook_url: str = Field(default="")
    pagerduty_api_key: str = Field(default="")


class DatabaseSettings(BaseSettings):
    """Persistence layer settings."""

    model_config = SettingsConfigDict(
        env_prefix="",
        env_file=".env",
        extra="ignore",
    )

    database_url: str = Field(default="sqlite:///./it_agent.db")
    redis_url: str = Field(default="redis://localhost:6379/0")


# ---------------------------------------------------------------------------
# Composite settings object
# ---------------------------------------------------------------------------

class Settings:
    """
    Aggregated application settings.
    Access via the ``get_settings()`` factory (cached singleton).

    Example::

        from config.settings import get_settings
        cfg = get_settings()
        print(cfg.watsonx.url)
    """

    def __init__(self) -> None:
        self.gemini = GeminiSettings()
        self.watsonx = WatsonxSettings()
        self.ollama = OllamaSettings()
        self.llm = LLMSettings()
        self.app = AppSettings()
        self.agent = AgentSettings()
        self.ssh = SshSettings()
        self.snmp = SnmpSettings()
        self.itsm = ItsmSettings()
        self.alerting = AlertingSettings()
        self.db = DatabaseSettings()

    @property
    def is_production(self) -> bool:
        return self.app.env == Environment.PRODUCTION

    @property
    def is_development(self) -> bool:
        return self.app.env == Environment.DEVELOPMENT


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings singleton."""
    return Settings()
