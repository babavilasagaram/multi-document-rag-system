"""Validated process settings. Database and model credentials stay out of repr/logs."""
import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CHUNKING = (800, 150)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        extra="ignore", hide_input_in_errors=True, str_strip_whitespace=True,
        env_file_encoding="utf-8-sig",
    )
    # Offline embedding and chunking tools don't need service credentials.
    google_client_id: str = ""
    database_url: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    embedding_backend: Literal["auto", "onnx", "torch"] = "auto"
    embedding_batch_size: int = Field(4, gt=0)
    db_pool_size: int = Field(2, ge=0, le=16)
    db_pool_wait_seconds: float = Field(2, ge=.05, le=10)
    query_cache_size: int = Field(0, ge=0, le=1024)
    query_cache_seconds: int = Field(120, ge=1, le=600)
    query_slots: int = Field(8, ge=1, le=32)
    owner_slots: int = Field(3, ge=1, le=32)
    embedding_slots: int = Field(2, ge=1, le=8)
    admission_rss_mib: int = Field(0, ge=0)
    bulk_copy: bool = False
    chunk_size: int = Field(DEFAULT_CHUNKING[0], gt=0)
    chunk_overlap: int = Field(DEFAULT_CHUNKING[1], ge=0)
    retrieval_top_k: int = Field(6, ge=1, le=100)
    retrieval_deduplicate: bool = True
    retrieval_hybrid: bool = False
    retrieval_rerank: bool = True
    retrieval_guard: bool = True
    verified_answers: bool = False
    compact_answers: bool = False
    similarity_threshold: float = Field(0.40, ge=-1, le=1)
    llm_model: str = Field("openai/gpt-oss-120b", min_length=1)
    llm_temperature: float = Field(0, ge=0, le=2)
    llm_timeout_seconds: float = Field(30, gt=0, le=300)
    llm_max_retries: int = Field(1, ge=0, le=3)
    llm_max_output_tokens: int = Field(2048, ge=64, le=8192)
    llm_daily_tokens: int = Field(1_000_000, ge=0)
    llm_user_daily_tokens: int = Field(100_000, ge=0)
    metrics_token: SecretStr | None = None
    db_connect_timeout_seconds: int = Field(5, ge=2, le=60)
    db_statement_timeout_ms: int = Field(30000, gt=0, le=600000)
    max_upload_size_mb: int = Field(20, gt=0)
    max_pdf_pages: int = Field(500, gt=0)
    max_ocr_pages: int = Field(12, ge=0, le=100)
    structured_ingestion: bool = True
    max_pdf_chars: int = Field(1_000_000, gt=0)
    max_pdf_chunks: int = Field(1500, gt=0)
    pdf_timeout_seconds: int = Field(45, ge=1, le=300)
    reads_per_minute: int = Field(120, gt=0)
    queries_per_minute: int = Field(15, gt=0)
    uploads_per_minute: int = Field(10, gt=0)
    max_documents_per_user: int = Field(50, gt=0)
    max_uploads_per_day: int = Field(25, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    cors_origins: list[str] = [
        "http://localhost:8443", "http://localhost:5173",
        "http://127.0.0.1:5173", "https://multi-document-rag-system-puce.vercel.app",
    ]

    @field_validator("embedding_backend", mode="before")
    @classmethod
    def normalize_backend(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("cors_origins")
    @classmethod
    def validate_origins(cls, origins):
        from urllib.parse import urlsplit
        for origin in origins:
            url = urlsplit(origin)
            if (url.scheme not in ("http", "https") or not url.hostname or url.username
                    or "*" in origin or url.path or url.query or url.fragment):
                raise ValueError("Use explicit HTTP(S) origins without paths")
        return origins

    @model_validator(mode="after")
    def validate_overlap(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_SIZE")
        return self


env_file = Path(__file__).resolve().parents[1] / ".env"
disabled = os.getenv("PYTHON_DOTENV_DISABLED", "").lower() in {"1", "true", "yes", "on"}
settings = Settings(_env_file=None if disabled else env_file)
