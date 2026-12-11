from functools import lru_cache
from pathlib import Path
from typing import Literal
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://codeatlas:codeatlas@localhost:5432/codeatlas"
    redis_url: str = "redis://localhost:6379/0"
    repos_storage_dir: Path = Path("./data/repos")
    indexes_storage_dir: Path = Path("./data/indexes")
    evaluation_storage_dir: Path = Path("./data/evaluation")
    api_requests_per_minute: int = Field(default=240, ge=1)
    api_rate_limit_clients: int = Field(default=4096, ge=16)
    embedding_model: str = "BAAI/bge-base-en-v1.5"
    voyage_api_key: str | None = None
    voyage_limited_quota: bool = False
    llm_provider: Literal["groq", "gemini", "openai", "ollama"] = "groq"
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-120b"
    groq_chat_model: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    rag_max_context_tokens: int = Field(default=3500, ge=256, le=32000)
    rag_top_k: int = Field(default=8, ge=1, le=25)
    max_repo_size_mb: int = 250
    max_file_size_bytes: int = 1_048_576
    max_repo_files: int = 10_000
    clone_timeout_seconds: int = 120
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]
    environment: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
