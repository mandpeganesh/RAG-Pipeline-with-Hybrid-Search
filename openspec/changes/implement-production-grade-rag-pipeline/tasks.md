## 1. Project Scaffolding & Infrastructure

- [x] 1.1 Initialize Python project with `uv` / `pyproject.toml` (Python 3.12), pin dependencies (`fastapi`, `httpx`, `pydantic` v2, `sqlalchemy`, `chromadb`, `rank_bm25`, `celery`, `redis`, `langgraph`, `langchain`, `langchain-text-splitters`, `langchain-experimental`, `sentence-transformers`, `opentelemetry-*`, `prometheus-client`, `ragas`, `presidio-analyzer`)
- [x] 1.2 Lay out repo: `app/` (API), `core/` (domain), `ingestion/`, `retrieval/`, `generation/`, `workers/` (Celery), `eval/`, `infra/`, `tests/`
- [x] 1.3 Add `docker-compose.dev.yaml` with Postgres (relational metadata, no pgvector), ChromaDB server, Redis, MinIO (object storage), Jaeger (OTLP collector) for local development
- [x] 1.4 Author production-grade multi-stage `Dockerfile`s — `infra/docker/api.Dockerfile` and `infra/docker/worker.Dockerfile` — using `uv` for deterministic installs, non-root runtime user, slim Python 3.12 base, pinned digests, and `HEALTHCHECK` directives; include a `.dockerignore`
- [x] 1.5 Configure `ruff`, `mypy --strict`, `pytest`, `pytest-anyio`, and pre-commit hooks
- [x] 1.6 Set up GitHub Actions CI: lint, type-check, unit tests, integration tests against docker-compose stack, and a `build-images` job that builds the API and worker images with `docker buildx` (multi-arch amd64/arm64), runs Trivy vulnerability scan, and pushes to the registry tagged with the git SHA and `latest` on main
- [x] 1.7 Create `Settings` (pydantic-settings) loading from env / `.env`; document all required env vars in `README.md`
- [x] 1.8 Add Alembic migrations baseline; first migration creates schema with `tenants`, `sources`, `documents`, `chunks` (metadata only — no embedding column), `jobs`, `audit_log`, `tenant_budgets`, `query_embedding_cache`, `dedup_decisions`

## 2. Data Layer & Tenancy

- [x] 2.1 Define SQLAlchemy ORM models for `Tenant`, `Source` (with `chunking_strategy`, `dedup_threshold`, `embedding_model`), `Document`, `Chunk` (metadata only: `tenant_id`, `doc_id`, `chunk_index`, `section_heading`, `chunking_strategy`, `char_count`, `token_count`, `sensitivity`, `tombstoned`, `content_hash`, `duplicate_of` nullable FK, `dedup_score` nullable, `indexed_at`), `Job`, `AuditLog`, `TenantBudget`, `DedupDecision`
- [x] 2.2 Implement `RequestContext` dataclass carrying `tenant_id`, `user_id`, `scopes`, `trace_id`
- [x] 2.3 Implement repository layer (`ChunkRepository`, `DocumentRepository`, `SourceRepository`, `JobRepository`) that auto-injects `WHERE tenant_id = :ctx.tenant_id` on every SQL query, and a `ChromaRepository` wrapper that auto-injects `where={"tenant_id": ctx.tenant_id}` on every ChromaDB call
- [x] 2.4 Add a ruff/AST lint rule (or `import-linter` contract) forbidding raw SQL or direct ChromaDB client calls outside `core/db/repositories/` and `core/vectorstore/`
- [x] 2.5 Write repository unit tests including cross-tenant isolation tests for both SQL and ChromaDB paths (tenant A query returns 0 rows / 0 vectors for tenant B data)
- [x] 2.6 Add Alembic migration creating GIN index on `chunks.metadata` JSONB and a btree index on `chunks.duplicate_of`

## 3. Source Connectors & Document Loading

- [x] 3.1 Define `SourceConnector` protocol with `list_documents(since) -> Iterable[RawDocRef]` and `fetch(ref) -> bytes` methods
- [x] 3.2 Implement `LocalFsConnector`, `S3Connector`, `ConfluenceConnector`, `SharePointConnector`, `GitConnector` (start with `LocalFsConnector` + `S3Connector` + `SharePointConnector` for v1; stub others behind a registry)
- [x] 3.3 Build connector registry keyed by `type`; surface `unknown_connector_type` error on unknown registration
- [x] 3.4 Implement format parsers: Markdown (`markdown-it-py`), HTML (`beautifulsoup4`), PDF (`pypdfium2` + OCR fallback `pytesseract`), DOCX (`python-docx`), plain text
- [x] 3.5 Implement `Normalizer.normalize(raw) -> NormalizedDoc` producing `body_markdown` + deterministic `content_hash`
- [x] 3.6 Unit tests: each parser produces stable hashes, unsupported MIME logs audit and returns `None`
- [x] 3.7 Add image parser (PNG/JPEG) using `pytesseract` OCR
- [x] 3.8 Replace the v1 stubs with real `ConfluenceConnector` (Confluence Cloud REST API v2, API token via env-var reference) and `GitConnector` (shallow `git clone` over HTTPS, optional token via env-var reference); unit tests for image OCR and both connectors

## 4. Chunking, Embedding, Dedup & PII Scrubbing

- [ ] 4.1 Define a `Chunker` protocol with `chunk(normalized_doc) -> list[Chunk]`; every emitted chunk records `chunking_strategy`, `chunk_index`, `section_heading` (nullable), `char_count`, `token_count`
- [ ] 4.2 Implement `FixedSizeChunker` using `langchain_text_splitters.TokenTextSplitter` (or `CharacterTextSplitter`) with `chunk_size=512`, `chunk_overlap=64`; sets `section_heading=None`, `chunking_strategy="fixed_size"`
- [ ] 4.3 Implement `RecursiveByHeadersChunker` composing `MarkdownHeaderTextSplitter` / `HTMLHeaderTextSplitter` (structural pass) with `RecursiveCharacterTextSplitter.from_tiktoken_encoder(chunk_size=512, chunk_overlap=64)` (within-section pass); propagates header text into `section_heading`; `chunking_strategy="recursive_by_headers"`
- [ ] 4.4 Implement `SemanticChunker` via `langchain_experimental.text_splitter.SemanticChunker` wired to the project's `EmbeddingProvider`, configurable cosine threshold (default 0.78); `chunking_strategy="semantic"`
- [ ] 4.5 Build a `ChunkerRegistry` keyed by strategy name; resolve strategy from `Source.chunking_strategy` at ingest time; reject unknown strategies at source-registration time with `unknown_chunking_strategy`
- [ ] 4.6 Define `EmbeddingProvider` protocol + concrete implementations: `OpenAIEmbeddingProvider` (defaults to `text-embedding-3-small`, 1536-dim), `AzureOpenAIEmbeddingProvider`, `BedrockEmbeddingProvider`
- [ ] 4.7 Implement `EmbeddingCache` (Postgres-backed) keyed by `sha256(normalized_text)`; provider call wrapped by cache lookup
- [ ] 4.8 Add circuit breaker (`pybreaker` or custom) around embedding provider; expose state via `rag_circuit_breaker_open` gauge
- [ ] 4.9 Implement `NearDuplicateDetector`: given a freshly embedded chunk, query ChromaDB for top-1 nearest neighbour within `tenant_id` scope; if cosine > `dedup_threshold` (default 0.95) return `DuplicateDecision(is_duplicate=True, duplicate_of=<chunk_id>, score=<float>)`, else `DuplicateDecision(is_duplicate=False)`
- [ ] 4.10 Wire dedup into the ingestion pipeline: persist a `DedupDecision` audit row for every decision (positive and negative); on positive decision, write the chunk's metadata row with `duplicate_of` / `dedup_score` populated and SKIP the dual-index step
- [ ] 4.11 Implement `PiiScrubber` using `presidio-analyzer`; tag chunks containing PII with `sensitivity: restricted`
- [ ] 4.12 Unit tests covering: each chunker emits correct metadata, registry resolves & rejects strategies, embedding default model is `text-embedding-3-small`, cache hit/miss, dedup at-threshold / above-threshold / cross-tenant non-trigger, PII tagging, circuit breaker transitions

## 5. Hybrid Indexing (ChromaDB + BM25)

- [ ] 5.1 Implement `ChromaDenseIndex` with `upsert(chunk, embedding, metadata)`, `delete(chunk_id)`, `query(vector, tenant_id, top_k, where_filters)`; ensure every `upsert` writes the full metadata set (`tenant_id`, `doc_id`, `doc_title`, `source_id`, `chunk_index`, `section_heading`, `chunking_strategy`, `char_count`, `token_count`, `sensitivity`, `content_hash`)
- [ ] 5.2 Implement `BM25SparseIndex` per-tenant: a `rank_bm25.BM25Okapi` instance backed by a persisted snapshot in object storage; supports `upsert(chunk)`, `delete(chunk_id)`, `query(tokens, top_k)`; rebuild snapshot on a write-back schedule (every N writes or T seconds, whichever first) and on graceful shutdown
- [ ] 5.3 Implement `DualIndexer` saga: writes to ChromaDB and BM25 in order; on partial failure marks chunk `pending` and re-queues with exponential backoff; success path marks chunk `indexed`
- [ ] 5.4 Implement `IndexReconciler` Celery task (scheduled nightly via celery-beat): compares ChromaDB chunk-id set vs. BM25 snapshot chunk-id set per tenant, repairs missing entries on either side, emits `reconciliation_repair` metric
- [ ] 5.5 Implement soft-delete (`tombstoned: true`) propagating to both stores; nightly compactor removes tombstoned rows from ChromaDB, BM25 snapshot, and the metadata DB after configurable retention (default 30 days)
- [ ] 5.6 Integration tests against docker-compose: both stores receive chunk, fail-injection on BM25 path triggers retry, reconciler heals drift; dedup-skipped chunks are absent from both stores but present in `dedup_decisions` table

## 6. Ingestion Workers

- [ ] 6.1 Configure Celery app with Redis broker; define per-tenant queues (`ingest.tenant_<id>`) with routing rules
- [ ] 6.2 Implement `ingest_source(source_id, force_refresh)` task: list → fetch → normalize → diff against existing `content_hash` → chunk only changed sections (using the source's configured strategy) → embed → dedup-check → dual-index (non-duplicates only)
- [ ] 6.3 Implement section-level incremental update logic: preserve `chunk_id` and embedding for unchanged sections; replace only changed sections' chunks
- [ ] 6.4 Implement `delete_document(doc_id)` task that tombstones all chunks atomically
- [ ] 6.5 Implement `Job` lifecycle: `queued` → `running` → (`succeeded` | `failed` | `partial`); update counters (`documents_processed`, `chunks_indexed`, `errors`) as the job runs
- [ ] 6.6 Add dead-letter queue + retry policy (max 3 attempts, exponential backoff); failed-terminal tasks emit a structured log + audit entry
- [ ] 6.7 Integration tests: re-ingest of unchanged doc makes zero embedding calls; edit-one-section re-indexes only that section's chunks; deleted document's chunks disappear from retrieval

## 7. Retrieval Pipeline

- [ ] 7.1 Implement `QueryEmbedder` with cache (`query_embedding_cache` table, TTL 1h), using the same `text-embedding-3-small` provider as ingestion
- [ ] 7.2 Implement `DenseRetriever.search(query_vector, ctx) -> list[Candidate]` over `ChromaDenseIndex` (top-50, `where={"tenant_id": ...}`, excludes `tombstoned` and sensitivity-filtered)
- [ ] 7.3 Implement `SparseRetriever.search(query_text, ctx) -> list[Candidate]` over `BM25SparseIndex` (top-50, tenant-scoped index, same filters)
- [ ] 7.4 Implement parallel dispatch via `anyio.create_task_group`; handle partial failure (continue with one if the other errors, emit `retrieval_degraded`)
- [ ] 7.5 Implement `ReciprocalRankFusion(k=60)` with deterministic tie-break by `chunk_id`
- [ ] 7.6 Implement `CrossEncoderReranker` (`bge-reranker-v2-m3` ONNX) wrapped by latency budget (default 400ms) with fallback to RRF top-k
- [ ] 7.7 Implement `LowConfidenceDetector` (top reranked score < threshold OR empty candidate set)
- [ ] 7.8 Compose into `HybridRetriever` returning `RetrievalResult` with full provenance per chunk (all score fields, snippet, doc metadata, `chunking_strategy`)
- [ ] 7.9 Unit tests: RRF math correctness, tie-breaking determinism, tenant isolation across ChromaDB and BM25, low-confidence detection, rerank-timeout fallback, sensitivity filtering

## 8. Generation Pipeline (LangGraph)

- [ ] 8.1 Define `GenerationState` Pydantic model (`question`, `retrieval_result`, `prompt`, `raw_answer`, `validated_answer`, `citations`, `attempt`, `grounded`, `low_confidence`, `tokens_used`)
- [ ] 8.2 Implement `PromptBuilder` producing the numbered context block + cite-or-refuse system instruction (template versioned in `generation/prompts/v1.md`)
- [ ] 8.3 Define `LLMProvider` protocol + implementations: `OpenAILLMProvider`, `AzureOpenAILLMProvider`, `BedrockLLMProvider`; selection via config + per-tenant override
- [ ] 8.4 Implement primary/secondary failover at the provider layer (5xx on primary → one retry on secondary)
- [ ] 8.5 Implement `CitationValidator` parsing `[^n]` markers, checking against the provided context range, returning `ValidationResult`
- [ ] 8.6 Build the LangGraph: `low_confidence_check` → (`refuse` | `prompt_build` → `llm_call` → `validate_citations` → (`accept` | `regenerate_once` → `llm_call` → `validate_citations` → `accept_or_fail`))
- [ ] 8.7 Implement `TokenBudgetGuard` middleware checking the tenant's monthly budget before invoking the LLM; raises `BudgetExceeded` → API surface returns 429
- [ ] 8.8 Implement streaming generation: SSE wrapper around the LangGraph emitting `token` events, terminal `sources` event, `done` event (even on refusal)
- [ ] 8.9 Unit tests: cite-or-refuse acceptance, regeneration on missing citations, fail-closed after second failure, out-of-range citation handling, low-confidence short-circuit, streaming event order

## 9. API Surface (FastAPI)

- [ ] 9.1 Bootstrap FastAPI app with versioned router `/v1`, lifespan setup (DB pool, OpenSearch client, Redis, OTLP exporter)
- [ ] 9.2 Implement OAuth2/OIDC bearer auth middleware; resolve `RequestContext` from token claims (`tenant_id`, `user_id`, `scopes`)
- [ ] 9.3 Implement `POST /v1/query` (validation: `question` 1–2000 chars, `top_k` ≤ 20); wire to retrieval + generation pipeline
- [ ] 9.4 Implement SSE streaming branch when `stream: true`
- [ ] 9.5 Implement `POST /v1/ingest` (enqueues Celery job, returns 202 + job_id); honor `Idempotency-Key` header with 24h dedupe table
- [ ] 9.6 Implement `GET /v1/jobs/{job_id}` returning status + counters + trace_id
- [ ] 9.7 Implement `GET /v1/sources/{chunk_id}` returning source metadata, scoped to tenant (404 on cross-tenant, never 403)
- [ ] 9.8 Implement `GET /v1/admin/usage` (admin-scoped) returning per-tenant daily token usage + estimated cost
- [ ] 9.9 Implement per-tenant rate limiter (`slowapi` or Redis token-bucket); add `Retry-After`, `X-RateLimit-Reset` headers on 429
- [ ] 9.10 Implement standard error envelope (`error`, `message`, `trace_id`, `details`) via global exception handlers
- [ ] 9.11 Ensure `/openapi.json` (OpenAPI 3.1) is correct and complete; add schema regression test
- [ ] 9.12 Endpoint tests: 401/403 paths, validation errors, idempotency, rate limiting, streaming event sequence, cross-tenant 404

## 10. Observability

- [ ] 10.1 Wire OpenTelemetry SDK + OTLP exporter; instrument FastAPI, SQLAlchemy, httpx, Celery
- [ ] 10.2 Add explicit spans for `embed_query`, `dense_retrieval`, `sparse_retrieval`, `rrf_fusion`, `rerank`, `prompt_build`, `llm_call`, `citation_validate` with required attributes (`tenant_id`, `chunk_count`, `latency_ms`)
- [ ] 10.3 Configure structured JSON logging (`structlog`) with default redaction of question/answer text at `INFO`; DEBUG-level PII redactor (regex for emails / SSNs / phone numbers)
- [ ] 10.4 Expose `/metrics` via `prometheus-client`; register all counters/histograms/gauges listed in the observability spec with `tenant_id` and `provider` labels
- [ ] 10.5 Implement `AuditLogger` writing one row per query (with `question_hash`, never plaintext) and per ingestion event; respect 90-day retention
- [ ] 10.6 Implement `/healthz` (liveness, always 200 if process up) and `/readyz` (verifies Postgres, OpenSearch, Redis, LLM provider reachable)
- [ ] 10.7 Author Prometheus alert rules in `infra/alerts/rag.rules.yml` (latency p95 > 3s/5m, citation failure > 5%/15m, retrieval degraded > 1%/10m, circuit breaker open > 2m); add unit test parsing the YAML

## 11. Evaluation Harness

- [ ] 11.1 Create `eval/datasets/golden_v1.jsonl` schema (`question`, `expected_chunk_ids`, `reference_answer`, `tags`) and a small seed dataset (≥ 50 questions)
- [ ] 11.2 Implement `eval.run` CLI: loads dataset, runs each question through the deployed pipeline, computes context precision, context recall, faithfulness, answer relevance via `ragas`
- [ ] 11.3 Emit `report.json` (per-question + aggregate) and `report.md` (PR-friendly summary table); slice aggregate metrics by `chunking_strategy` so the three strategies can be A/B-compared on the same corpus
- [ ] 11.4 Add CI job running eval against the ephemeral docker-compose stack on a pinned tiny dataset; fail the build if aggregate faithfulness drops > 5 points vs. previous green build (stored as a baseline artifact)
- [ ] 11.5 Add a `dedup_recall` check: a hand-labelled set of (chunk_a, chunk_b, is_duplicate) pairs; verify the configured threshold's precision/recall and surface the numbers in `report.md`

## 12. Documentation & Rollout

- [ ] 12.1 Write `README.md` covering local dev setup (docker-compose), env vars, common workflows (ingest a source, run a query, run evals)
- [ ] 12.2 Write `docs/api.md` deriving examples from the OpenAPI schema (request/response samples for every endpoint, including SSE)
- [ ] 12.3 Write `docs/operations.md`: dashboards, alert runbooks, common failure modes (sparse-store down, embedding provider outage, reconciler repair, budget exhaustion)
- [ ] 12.4 Add `rag_enabled` feature flag in `Settings`; default `false` in production until Phase 3
- [ ] 12.5 Provision real infra via IaC (`infra/terraform/`): Postgres+pgvector, OpenSearch, Redis, object storage, secrets; tag for cost attribution
- [ ] 12.6 Author Kubernetes deployment manifests (Helm chart in `infra/helm/rag/`) consuming the published API + worker images from task 1.6; include `Deployment`, `Service`, `HPA`, `PodDisruptionBudget`, `NetworkPolicy`, `ServiceMonitor` (Prometheus), and `ConfigMap`/`Secret` mounts wired to the `Settings` env vars
- [ ] 12.7 Phase-1 internal alpha: ingest pilot tenant; run eval offline; tune `RRF_K`, rerank cutoff, low-confidence threshold; record findings in `docs/tuning.md`
- [ ] 12.8 Phase-2 closed beta: enable flag for 5 tenants; monitor dashboards for 2 weeks; gate on SLO compliance (p95 < 3s, faithfulness ≥ baseline)
- [ ] 12.9 Phase-3 GA: flip default to `rag_enabled=true`; announce in changelog; enable self-service ingestion
