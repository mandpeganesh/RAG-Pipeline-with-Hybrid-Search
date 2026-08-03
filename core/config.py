"""Application settings loaded from environment variables / .env file.

All runtime configuration lives here. Secrets should be injected via
environment variables in production (never committed to source control).

Usage::

    from core.config import settings

    settings.database_url  # asyncpg DSN
    settings.openai_api_key.get_secret_value()
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import AnyHttpUrl, Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# ---------------------------------------------------------------------------
# Enumerations for constrained choices
# ---------------------------------------------------------------------------


class Environment(StrEnum):
    development = "development"
    staging = "staging"
    production = "production"


class LogLevel(StrEnum):
    debug = "DEBUG"
    info = "INFO"
    warning = "WARNING"
    error = "ERROR"
    critical = "CRITICAL"


class LLMProvider(StrEnum):
    openai = "openai"
    azure_openai = "azure_openai"
    bedrock = "bedrock"


class EmbeddingProviderChoice(StrEnum):
    openai = "openai"
    azure_openai = "azure_openai"
    bedrock = "bedrock"


class ChunkingStrategy(StrEnum):
    fixed_size = "fixed_size"
    recursive_by_headers = "recursive_by_headers"
    semantic = "semantic"


# ---------------------------------------------------------------------------
# Settings model
# ---------------------------------------------------------------------------


class Settings(BaseSettings):
    """Central configuration.  All fields can be overridden by environment
    variables (case-insensitive) or a ``.env`` file in the project root.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # General
    # ------------------------------------------------------------------

    environment: Environment = Environment.development
    log_level: LogLevel = LogLevel.info
    #: HTTP host / port for Uvicorn; ignored when running via Docker / k8s
    api_host: str = "0.0.0.0"  # noqa: S104 — intentional bind-all for containers
    api_port: int = Field(default=8080, ge=1, le=65535)

    # ------------------------------------------------------------------
    # Feature flags
    # ------------------------------------------------------------------

    #: Master switch.  Default *false* until Phase-3 GA (task 12.4).
    rag_enabled: bool = False

    # ------------------------------------------------------------------
    # Database (PostgreSQL via asyncpg)
    # ------------------------------------------------------------------

    #: Full asyncpg DSN, e.g. ``postgresql+asyncpg://user:pass@host:5432/db``
    database_url: SecretStr

    #: SQLAlchemy async engine pool settings
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_pool_timeout: int = Field(default=30, ge=1)

    # ------------------------------------------------------------------
    # ChromaDB (vector store)
    # ------------------------------------------------------------------

    chroma_host: str = "localhost"
    chroma_port: int = Field(default=8000, ge=1, le=65535)
    #: Optional bearer token when ChromaDB is deployed with auth enabled
    chroma_api_key: SecretStr | None = None

    # ------------------------------------------------------------------
    # Redis (Celery broker + result backend + caches)
    # ------------------------------------------------------------------

    #: Full Redis URL, e.g. ``redis://localhost:6379/0``
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")

    # ------------------------------------------------------------------
    # Object storage (MinIO / S3-compatible, for BM25 snapshots + raw docs)
    # ------------------------------------------------------------------

    minio_endpoint: str = "localhost:9000"
    minio_access_key: SecretStr = SecretStr("minioadmin")
    minio_secret_key: SecretStr = SecretStr("minioadmin")
    minio_bucket_raw_docs: str = "rag-raw-docs"
    minio_bucket_bm25_snapshots: str = "rag-bm25-snapshots"
    #: Set to ``True`` when using AWS S3 or another TLS-terminated endpoint
    minio_use_tls: bool = False

    # ------------------------------------------------------------------
    # OpenTelemetry
    # ------------------------------------------------------------------

    #: gRPC or HTTP OTLP collector endpoint (e.g. Jaeger, Tempo)
    otlp_endpoint: AnyHttpUrl | None = None
    otlp_service_name: str = "rag-pipeline"

    # ------------------------------------------------------------------
    # OIDC / Authentication
    # ------------------------------------------------------------------

    #: Issuer URL of the OIDC provider (e.g. ``https://auth.example.com/``)
    oidc_issuer_url: AnyHttpUrl | None = None
    #: Expected ``aud`` claim in bearer tokens
    oidc_audience: str = "rag-api"

    # ------------------------------------------------------------------
    # LLM provider (primary)
    # ------------------------------------------------------------------

    llm_provider: LLMProvider = LLMProvider.openai

    # OpenAI
    openai_api_key: SecretStr | None = None
    openai_org_id: str | None = None
    openai_model: str = "gpt-4o"

    # Azure OpenAI
    azure_openai_api_key: SecretStr | None = None
    azure_openai_endpoint: AnyHttpUrl | None = None
    azure_openai_api_version: str = "2024-08-01-preview"
    azure_openai_deployment: str = "gpt-4o"

    # Amazon Bedrock
    bedrock_region: str = "us-east-1"
    bedrock_model_id: str = "anthropic.claude-3-5-sonnet-20241022-v2:0"
    #: If blank, the SDK falls back to the standard AWS credential chain
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None

    # ------------------------------------------------------------------
    # LLM provider (secondary / failover)
    # ------------------------------------------------------------------

    #: Set to activate failover on 5xx from the primary provider
    llm_secondary_provider: LLMProvider | None = None
    openai_secondary_api_key: SecretStr | None = None
    openai_secondary_model: str = "gpt-4o-mini"

    # ------------------------------------------------------------------
    # Embedding provider
    # ------------------------------------------------------------------

    embedding_provider: EmbeddingProviderChoice = EmbeddingProviderChoice.openai
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = Field(default=1536, ge=1)

    # ------------------------------------------------------------------
    # Retrieval & reranking
    # ------------------------------------------------------------------

    #: Number of candidates returned by each retriever before fusion
    retrieval_top_k: int = Field(default=50, ge=1, le=200)
    #: RRF constant k (higher → less aggressive rank fusion)
    rrf_k: int = Field(default=60, ge=1)
    #: Maximum candidates passed to the cross-encoder after RRF
    rerank_top_k: int = Field(default=30, ge=1)
    #: Wall-clock budget for the reranker; fallback to RRF on timeout
    rerank_latency_budget_ms: int = Field(default=400, ge=50)
    #: Score threshold below which a result is treated as low-confidence
    low_confidence_threshold: float = Field(default=0.35, ge=0.0, le=1.0)

    # ------------------------------------------------------------------
    # Chunking
    # ------------------------------------------------------------------

    default_chunking_strategy: ChunkingStrategy = ChunkingStrategy.recursive_by_headers
    chunk_size: int = Field(default=512, ge=64)
    chunk_overlap: int = Field(default=64, ge=0)
    #: Cosine similarity threshold for SemanticChunker boundary detection
    semantic_chunking_threshold: float = Field(default=0.78, ge=0.0, le=1.0)

    # ------------------------------------------------------------------
    # Near-duplicate detection
    # ------------------------------------------------------------------

    #: Cosine similarity above which a chunk is considered a near-duplicate
    dedup_threshold: float = Field(default=0.95, ge=0.0, le=1.0)

    # ------------------------------------------------------------------
    # Rate limiting
    # ------------------------------------------------------------------

    #: Default per-tenant rate limit string (slowapi / Redis token-bucket)
    rate_limit_default: str = "100/minute"

    # ------------------------------------------------------------------
    # Audit log retention
    # ------------------------------------------------------------------

    audit_log_retention_days: int = Field(default=90, ge=1)

    # ------------------------------------------------------------------
    # BM25 snapshot write-back policy
    # ------------------------------------------------------------------

    bm25_writeback_every_n_writes: int = Field(default=100, ge=1)
    bm25_writeback_every_seconds: int = Field(default=300, ge=10)

    # ------------------------------------------------------------------
    # Validators
    # ------------------------------------------------------------------

    @field_validator("chunk_overlap")
    @classmethod
    def overlap_less_than_size(cls, v: int, info: ValidationInfo) -> int:
        # Access other field via info.data if available; fail gracefully otherwise.
        data = getattr(info, "data", {})
        chunk_size = data.get("chunk_size", 512)
        if v >= chunk_size:
            msg = f"chunk_overlap ({v}) must be less than chunk_size ({chunk_size})"
            raise ValueError(msg)
        return v


# Module-level singleton — import and use this everywhere.
settings = Settings()
