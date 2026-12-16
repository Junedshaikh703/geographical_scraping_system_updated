"""Configuration for Customer Discovery Engine integrated with Dakini AI."""
from __future__ import annotations

from pathlib import Path
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import (
    BASE_DIR,
    DATA_DIR,
    DATABASE_PATH,
    GEMINI_API_KEY as DAKINI_GEMINI_API_KEY,
    GEMINI_MODEL as DAKINI_GEMINI_MODEL,
)

DEFAULT_SQLITE_URL = f"sqlite:///{Path(DATABASE_PATH).as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_prefix="CDE_",
        extra="ignore",
        populate_by_name=True,
    )

    # providers (pluggable)
    llm_provider: str = "none"              # none | gemini | anthropic | openai
    llm_model: str = ""
    research_provider: str = "local_corpus"  # local_corpus | dakini_crawler | tavily | auto
    corpus_dir: str = str(DATA_DIR / "evidence")

    # credentials: read from standard un-prefixed or CDE_-prefixed env vars
    gemini_api_key: str | None = Field(
        default=DAKINI_GEMINI_API_KEY or None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "CDE_GEMINI_API_KEY"),
    )
    gemini_model: str = Field(
        default=DAKINI_GEMINI_MODEL or "gemini-3.8-flash",
        validation_alias=AliasChoices("GEMINI_MODEL", "CDE_GEMINI_MODEL"),
    )
    anthropic_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "CDE_ANTHROPIC_API_KEY"),
    )
    openai_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "CDE_OPENAI_API_KEY"),
    )
    tavily_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("TAVILY_API_KEY", "CDE_TAVILY_API_KEY"),
    )
    database_url: str = Field(
        default=DEFAULT_SQLITE_URL,
        validation_alias=AliasChoices("CDE_DATABASE_URL", "DATABASE_URL"),
    )
    dakini_db_path: str = DATABASE_PATH

    # workflow control
    runs_dir: str = str(DATA_DIR / "cde_runs")
    default_max_retries: int = 2        # retries after the first attempt
    max_retries: dict[str, int] = Field(default_factory=dict)  # per-stage override
    review_error_retries: int = 2       # re-runs of a reviewer that itself crashed
    max_bda_cycles: int = 3
    max_final_review_reworks: int = 1
    max_claims_per_topic: int = 6
    stale_days: int = 365

    # optional cost model (USD per 1M tokens) for estimates; 0 means "unknown"
    price_in_per_mtok: float = 0.0
    price_out_per_mtok: float = 0.0

    def retries_for(self, stage: str) -> int:
        return self.max_retries.get(stage, self.default_max_retries)
