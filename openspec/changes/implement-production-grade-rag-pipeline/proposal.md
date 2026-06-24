## Why

Employees waste hours searching for answers buried across wikis, PDFs, runbooks, and chat archives, and ad-hoc LLM tools hallucinate because they have no grounding in the company's actual documentation. We need a production-grade Retrieval-Augmented Generation (RAG) system that indexes internal documentation, retrieves the most relevant context for any question using both semantic and keyword signals, and generates grounded answers with inline citations that users can verify.

## What Changes

- Build an **ingestion pipeline** that loads documents from configured sources (local files, S3, Confluence, SharePoint, Git repos), normalizes them to a canonical format, chunks them using one of three **switchable chunking strategies** (`fixed_size`, `recursive_by_headers`, `semantic`) with the strategy tracked per chunk, embeds every chunk with `text-embedding-3-small`, runs a **near-duplicate check** (cosine > 0.95 against existing tenant chunks) and skips duplicates, then indexes the survivors into both **ChromaDB** (dense) and an in-process **BM25** index (sparse) which are kept in sync.
- Implement **hybrid retrieval** that runs ChromaDB dense search and BM25 sparse search in parallel, fuses results via Reciprocal Rank Fusion (RRF), and applies a cross-encoder reranker to return the top-k passages.
- Implement **grounded answer generation** that constructs a structured prompt from retrieved passages, calls the LLM with a strict "cite-or-refuse" system prompt, and returns the answer with inline `[^n]` citation markers and a resolved source list.
- Expose a **query API** (FastAPI) with `POST /v1/query`, `POST /v1/ingest`, and `GET /v1/sources/{id}` endpoints, including streaming responses, request idempotency, tenant scoping, and per-tenant rate limits.
- Add **observability and evaluation**: structured logging of every retrieval/generation step, OpenTelemetry tracing, Prometheus metrics, a golden-question evaluation harness (faithfulness, context precision, answer relevance) that slices metrics by `chunking_strategy`, and dashboards for production monitoring.
- Add **incremental re-indexing** via a Celery worker that detects upstream document changes (hash-based) and updates only affected chunks instead of full rebuilds.

## Capabilities

### New Capabilities
- `document-ingestion`: Load, normalize, chunk, embed, and index documents from heterogeneous sources into hybrid (vector + keyword) stores with metadata and incremental updates.
- `hybrid-retrieval`: Run dense and sparse retrieval in parallel, fuse with RRF, and rerank with a cross-encoder to return citation-ready passages.
- `grounded-generation`: Generate answers strictly grounded in retrieved passages with inline citations, refusal on insufficient context, and configurable system prompts per use case.
- `rag-query-api`: Public HTTP surface for querying the RAG system, triggering ingestion, and resolving citation sources, with auth, tenancy, rate limits, and streaming.
- `rag-observability`: End-to-end tracing, metrics, structured logs, and an offline evaluation harness for retrieval and generation quality.

### Modified Capabilities
<!-- None — this is greenfield. -->

## Impact

- **New code**: `app/` Python service (FastAPI), `workers/` Celery workers for ingestion and re-indexing, `eval/` evaluation harness, `infra/` IaC for vector + keyword stores.
- **New dependencies**: `langchain`, `langchain-text-splitters`, `langchain-experimental` (semantic chunker), `langgraph`, `httpx`, `pydantic` v2, `sqlalchemy` (metadata only, no pgvector), `chromadb`, `rank_bm25`, `sentence-transformers` (rerank), `celery`, `redis`, `opentelemetry-*`, `prometheus-client`, `ragas` (eval), `presidio-analyzer`.
- **New infra**: Postgres (relational metadata, jobs, audit — no pgvector extension), ChromaDB (persistent HTTP server in prod, embedded in dev), Redis (Celery broker + cache), object storage for raw documents and persisted BM25 index snapshots, an LLM provider (OpenAI / Azure OpenAI / Bedrock — pluggable).
- **APIs**: New external surface `/v1/query`, `/v1/ingest`, `/v1/sources/{id}` — versioned, OpenAPI-documented.
- **Security**: Per-tenant data isolation (enforced both in SQL repositories and in ChromaDB `where` filters), secrets via environment / secret manager, PII scrubbing on ingestion, audit log for every query and every dedup decision.
- **No breaking changes** — greenfield system.
