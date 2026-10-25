# rag-pipeline

Production-grade Retrieval-Augmented Generation (RAG) service — hybrid (dense + sparse) retrieval, grounded citations, multi-tenant, fully observable.

## Quick start (dev)

```powershell
# 1. Install Python 3.12 if missing (uv handles this automatically)
uv python install 3.12

# 2. Resolve & install all dependencies
uv sync

# 3. Start the backing services (Postgres, ChromaDB, Redis, MinIO, Jaeger)
docker compose -f docker-compose.dev.yaml up -d --wait

# 4. Copy the example env file and fill in secrets
cp .env.example .env   # then edit .env with your API keys

# 5. Verify the install
uv run python -c "import fastapi, chromadb, langgraph; print('ok')"
```

## Source connectors

How to set up and try each document source (local folder, S3/MinIO, SharePoint, Confluence, Git):
see [docs/connectors.md](docs/connectors.md).

## Environment variables

All settings are loaded by `core/config.py` (pydantic-settings).
Create a `.env` file in the project root (never commit it) or export variables directly.

### Required

These **must** be set before the API or workers will start.

| Variable | Example | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://rag:rag@localhost:5432/rag` | Async PostgreSQL DSN |
| `OPENAI_API_KEY` | `sk-…` | OpenAI API key (required when `LLM_PROVIDER=openai` or `EMBEDDING_PROVIDER=openai`) |
| `OIDC_ISSUER_URL` | `https://auth.example.com/` | OIDC provider issuer URL for bearer-token auth |

### Optional — General

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `development` \| `staging` \| `production` |
| `LOG_LEVEL` | `INFO` | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` \| `CRITICAL` |
| `API_HOST` | `0.0.0.0` | Uvicorn bind host |
| `API_PORT` | `8080` | Uvicorn bind port |
| `RAG_ENABLED` | `false` | Master feature flag — set `true` for GA (Phase 3) |

### Optional — ChromaDB

| Variable | Default | Description |
|---|---|---|
| `CHROMA_HOST` | `localhost` | ChromaDB HTTP server host |
| `CHROMA_PORT` | `8000` | ChromaDB HTTP server port |
| `CHROMA_API_KEY` | _(none)_ | Bearer token when ChromaDB auth is enabled |

### Optional — Redis

| Variable | Default | Description |
|---|---|---|
| `REDIS_URL` | `redis://localhost:6379/0` | Redis URL (Celery broker + result backend + caches) |

### Optional — Object storage (MinIO / S3)

| Variable | Default | Description |
|---|---|---|
| `MINIO_ENDPOINT` | `localhost:9000` | MinIO / S3 endpoint (host:port) |
| `MINIO_ACCESS_KEY` | `minioadmin` | Access key |
| `MINIO_SECRET_KEY` | `minioadmin` | Secret key |
| `MINIO_BUCKET_RAW_DOCS` | `rag-raw-docs` | Bucket for raw ingested documents |
| `MINIO_BUCKET_BM25_SNAPSHOTS` | `rag-bm25-snapshots` | Bucket for persisted BM25 index snapshots |
| `MINIO_USE_TLS` | `false` | Set `true` for AWS S3 or TLS-terminated endpoints |

### Optional — OpenTelemetry

| Variable | Default | Description |
|---|---|---|
| `OTLP_ENDPOINT` | _(none)_ | OTLP collector URL (e.g. `http://localhost:4317`) |
| `OTLP_SERVICE_NAME` | `rag-pipeline` | Service name reported in traces |

### Optional — OIDC

| Variable | Default | Description |
|---|---|---|
| `OIDC_AUDIENCE` | `rag-api` | Expected `aud` claim in bearer tokens |

### Optional — LLM provider (primary)

| Variable | Default | Description |
|---|---|---|
| `LLM_PROVIDER` | `openai` | `openai` \| `azure_openai` \| `bedrock` |
| `OPENAI_ORG_ID` | _(none)_ | OpenAI organization ID |
| `OPENAI_MODEL` | `gpt-4o` | Chat model for OpenAI provider |
| `AZURE_OPENAI_API_KEY` | _(none)_ | Azure OpenAI API key |
| `AZURE_OPENAI_ENDPOINT` | _(none)_ | Azure OpenAI resource endpoint |
| `AZURE_OPENAI_API_VERSION` | `2024-08-01-preview` | Azure OpenAI API version |
| `AZURE_OPENAI_DEPLOYMENT` | `gpt-4o` | Azure deployment name |
| `BEDROCK_REGION` | `us-east-1` | AWS region for Bedrock |
| `BEDROCK_MODEL_ID` | `anthropic.claude-3-5-sonnet-20241022-v2:0` | Bedrock model ID |
| `AWS_ACCESS_KEY_ID` | _(none)_ | AWS access key (falls back to standard credential chain) |
| `AWS_SECRET_ACCESS_KEY` | _(none)_ | AWS secret access key |

### Optional — LLM provider (secondary / failover)

| Variable | Default | Description |
|---|---|---|
| `LLM_SECONDARY_PROVIDER` | _(none)_ | Failover provider (`openai` \| `azure_openai` \| `bedrock`) |
| `OPENAI_SECONDARY_API_KEY` | _(none)_ | API key for secondary OpenAI provider |
| `OPENAI_SECONDARY_MODEL` | `gpt-4o-mini` | Model for secondary OpenAI provider |

### Optional — Embedding

| Variable | Default | Description |
|---|---|---|
| `EMBEDDING_PROVIDER` | `openai` | `openai` \| `azure_openai` \| `bedrock` |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model name |
| `EMBEDDING_DIMENSIONS` | `1536` | Output vector dimensions |

### Optional — Retrieval & reranking

| Variable | Default | Description |
|---|---|---|
| `RETRIEVAL_TOP_K` | `50` | Candidates per retriever before fusion |
| `RRF_K` | `60` | RRF constant k |
| `RERANK_TOP_K` | `30` | Candidates passed to cross-encoder after RRF |
| `RERANK_LATENCY_BUDGET_MS` | `400` | Reranker timeout; falls back to RRF on breach |
| `LOW_CONFIDENCE_THRESHOLD` | `0.35` | Score threshold for low-confidence detection |

### Optional — Chunking

| Variable | Default | Description |
|---|---|---|
| `DEFAULT_CHUNKING_STRATEGY` | `recursive_by_headers` | `fixed_size` \| `recursive_by_headers` \| `semantic` |
| `CHUNK_SIZE` | `512` | Token/char window size |
| `CHUNK_OVERLAP` | `64` | Token/char overlap between adjacent chunks |
| `SEMANTIC_CHUNKING_THRESHOLD` | `0.78` | Cosine threshold for semantic boundary detection |

### Optional — Near-duplicate detection

| Variable | Default | Description |
|---|---|---|
| `DEDUP_THRESHOLD` | `0.95` | Cosine similarity above which a chunk is a near-duplicate |

### Optional — Rate limiting

| Variable | Default | Description |
|---|---|---|
| `RATE_LIMIT_DEFAULT` | `100/minute` | Default per-tenant request rate limit |

### Optional — Operational

| Variable | Default | Description |
|---|---|---|
| `AUDIT_LOG_RETENTION_DAYS` | `90` | Days before audit log rows are purged |
| `BM25_WRITEBACK_EVERY_N_WRITES` | `100` | BM25 snapshot write-back after N upserts |
| `BM25_WRITEBACK_EVERY_SECONDS` | `300` | BM25 snapshot write-back interval (seconds) |
| `DB_POOL_SIZE` | `10` | SQLAlchemy async pool size |
| `DB_MAX_OVERFLOW` | `20` | SQLAlchemy max pool overflow |
| `DB_POOL_TIMEOUT` | `30` | SQLAlchemy pool checkout timeout (seconds) |
