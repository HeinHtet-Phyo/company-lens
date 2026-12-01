"""Application settings and named agent configurations."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # The project's .env is found even when an MCP launcher ignores the working directory.
        env_file=(Path(__file__).resolve().parents[2] / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # API keys
    companies_house_api_key: str = Field(default="")
    fca_api_email: str = Field(default="")
    fca_api_key: str = Field(default="")
    nebius_api_key: str = Field(default="")
    mistral_api_key: str = Field(default="")

    @field_validator(
        "fca_api_email", "fca_api_key", "mistral_api_key", "guardian_api_key", mode="before"
    )
    @classmethod
    def _placeholder_means_unset(cls, v: object) -> object:
        """Treat blank and placeholder values ("none", "null", "n/a") as not configured."""
        if isinstance(v, str) and v.strip().lower() in {"", "none", "null", "n/a", "-"}:
            return ""
        return v

    # Observability
    langfuse_public_key: str = Field(default="")
    langfuse_secret_key: str = Field(default="")
    langfuse_host: str = Field(default="https://cloud.langfuse.com")

    # Budget / rate limits
    guardian_api_key: str = Field(default="")  # optional news fallback
    daily_budget_gbp: float = Field(default=0.50)

    # LLM endpoints
    nebius_base_url: str = Field(default="https://api.tokenfactory.nebius.com/v1")
    mistral_base_url: str = Field(default="https://api.mistral.ai/v1")

    # Agent guards (defaults; overridden per config)
    max_tool_calls: int = Field(default=12)
    max_llm_rounds: int = Field(default=8)
    max_wall_seconds: int = Field(default=60)
    max_cost_gbp: float = Field(default=0.02)


class AgentConfig:
    """Named configuration for one agent variant."""

    def __init__(
        self,
        name: str,
        llm_provider: str,  # "nebius" | "mistral"
        model: str,
        summary_model: str,
        judge_model: str,
        use_claim_check: bool = True,
        use_agent: bool = True,
        max_tool_calls: int = 14,  # includes the 4 mandatory pre-run checks
        max_llm_rounds: int = 8,
        max_wall_seconds: int = 90,  # news retries can take up to 40 s
        max_cost_gbp: float = 0.02,
    ) -> None:
        self.name = name
        self.llm_provider = llm_provider
        self.model = model
        self.summary_model = summary_model
        self.judge_model = judge_model
        self.use_claim_check = use_claim_check
        self.use_agent = use_agent
        self.max_tool_calls = max_tool_calls
        self.max_llm_rounds = max_llm_rounds
        self.max_wall_seconds = max_wall_seconds
        self.max_cost_gbp = max_cost_gbp


AGENT_CONFIGS: dict[str, AgentConfig] = {
    "agent_qwen": AgentConfig(
        name="agent_qwen",
        llm_provider="nebius",
        model="Qwen/Qwen3.8-27B",
        summary_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        judge_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
    ),
    "agent_mistral": AgentConfig(
        name="agent_mistral",
        llm_provider="mistral",
        model="mistral-small-latest",
        summary_model="mistral-small-latest",
        judge_model="mistral-small-latest",
    ),
    "agent_small": AgentConfig(
        name="agent_small",
        llm_provider="nebius",
        model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        summary_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        judge_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
    ),
    "baseline_fixed": AgentConfig(
        name="baseline_fixed",
        llm_provider="nebius",
        model="Qwen/Qwen3.8-27B",
        summary_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        judge_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        use_agent=False,
    ),
    "agent_qwen_noclaimcheck": AgentConfig(
        name="agent_qwen_noclaimcheck",
        llm_provider="nebius",
        model="Qwen/Qwen3.8-27B",
        summary_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        judge_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        use_claim_check=False,
    ),
    "agent_qwen_tight": AgentConfig(
        name="agent_qwen_tight",
        llm_provider="nebius",
        model="Qwen/Qwen3.8-27B",
        summary_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        judge_model="Qwen/Qwen3-30B-A3B-Instruct-2507",
        max_tool_calls=7,  # 4 mandatory checks plus 3 chosen by the model
        max_llm_rounds=4,
    ),
}

# Live default (ADR-006). Evaluation runs always name their config explicitly.
DEFAULT_CONFIG = "agent_mistral"
FALLBACK_CONFIG = "agent_qwen"


def live_default_config(settings: Settings) -> str:
    """The default config, or the fallback when no Mistral key is configured."""
    return DEFAULT_CONFIG if settings.mistral_api_key else FALLBACK_CONFIG


def get_settings() -> Settings:
    return Settings()
