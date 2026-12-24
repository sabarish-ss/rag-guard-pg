"""Application settings loaded from environment / .env with fail-fast validation."""

from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(
        default="postgresql://ragguard:ragguard@localhost:5432/ragguard",
        description="PostgreSQL DSN with pgvector extension enabled.",
    )
    llm_provider: Literal["ollama", "gemini", "fake"] = "ollama"
    embed_provider: Literal["ollama", "gemini", "hash"] = "hash"

    ollama_base_url: str = "http://localhost:11434"
    ollama_llm_model: str = "llama3.2:3b"
    ollama_embed_model: str = "nomic-embed-text"

    gemini_api_key: SecretStr | None = None
    gemini_llm_model: str = "gemini-2.5-flash"
    gemini_embed_model: str = "text-embedding-004"

    embed_dim: int = Field(default=384, ge=64, le=4096)
    max_rewrites: int = Field(default=2, ge=0, le=5)
    chunk_size_chars: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap_chars: int = Field(default=180, ge=0, le=1000)
    embed_batch_size: int = Field(default=16, ge=1, le=128)
    embed_max_concurrency: int = Field(default=4, ge=1, le=32)
    request_timeout_sec: float = Field(default=30.0, gt=1.0, le=120.0)
    default_top_k: int = Field(default=6, ge=1, le=50)
    rrf_k: int = Field(default=60, ge=1, le=200)
