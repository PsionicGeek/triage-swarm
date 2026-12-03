from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment or .env file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TriageSwarm L2"
    environment: str = "development"

    # Provider routing: auto picks first configured key, else falls back to deterministic mock
    llm_provider: Literal["auto", "groq", "gemini", "openai", "ollama", "mock"] = "auto"

    # Groq Free Tier Models (OpenAI-compatible API)
    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_worker_model: str = "llama-3.1-8b-instant"
    groq_critic_model: str = "llama-3.3-70b-versatile"

    # Gemini
    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_worker_model: str = "gemini-2.5-flash-lite"
    gemini_critic_model: str = "gemini-2.5-flash"

    # OpenAI
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_worker_model: str = "gpt-4o-mini"
    openai_critic_model: str = "gpt-4o"

    # Ollama (local)
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_worker_model: str = "llama3.2:3b"
    ollama_critic_model: str = "llama3.1:8b"

    # Persistence
    data_dir: Path = Path(__file__).resolve().parent.parent / "data_store"
    qdrant_path: str = ""
    qdrant_url: str = ""
    sqlite_db_path: str = ""

    # Circuit Breakers & Guardrails
    max_agent_steps: int = 10
    max_critic_revisions: int = 2
    max_token_budget: int = 24000
    min_confidence_auto_approve: float = 0.92
    rag_top_k: int = 6

    def resolved_qdrant_path(self) -> str:
        if self.qdrant_path:
            return self.qdrant_path
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return str(self.data_dir / "qdrant_db")

    def resolved_sqlite_path(self) -> str:
        if self.sqlite_db_path:
            return self.sqlite_db_path
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return str(self.data_dir / "triage_swarm.db")

    def active_provider(self) -> Literal["groq", "gemini", "openai", "ollama", "mock"]:
        if self.llm_provider != "auto":
            return self.llm_provider
        if self.groq_api_key.strip():
            return "groq"
        if self.gemini_api_key.strip():
            return "gemini"
        if self.openai_api_key.strip():
            return "openai"
        return "mock"


@lru_cache
def get_settings() -> Settings:
    return Settings()
