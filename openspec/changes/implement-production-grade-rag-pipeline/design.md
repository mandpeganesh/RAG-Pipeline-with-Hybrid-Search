## Context

The organization has tens of thousands of pages of internal documentation spread across Confluence, SharePoint, Git wikis, and PDF runbooks. Today employees rely on full-text search and word-of-mouth, and recent experiments with raw LLM chat have produced fabricated answers. We are building a greenfield Python service — there is no existing RAG infrastructure to integrate with. The system must be production-grade from day one: tenant-isolated, observable, evaluable, and resilient to upstream document churn.

**Constraints**
- Python 3.12, FastAPI, async-first (`anyio` / `httpx`).
- Must support pluggable LLM providers (OpenAI, Azure OpenAI, Bedrock) — no vendor lock-in.
- Must support on-prem / VPC deployment (no SaaS-only dependencies in the hot path).
- Initial corpus: ~500k chunks; design must scale to 5M chunks without re-architecting.

**Stakeholders**: Internal employees (consumers), Documentation Platform team (data owners), Security & Compliance (PII / access control), SRE (deployment & observability).

## Goals / Non-Goals

**Goals:**
- Sub-3s p95 end-to-end latency for non-streaming queries; first token < 1.5s for streaming.
- Answers are *grounded*: every factual claim must trace to a retrieved chunk via inline citation.
- Hybrid retrieval (dense + sparse + rerank) beats either modality alone on a golden eval set.
- Incremental ingestion: a single edited document re-indexes in < 60s end-to-end.
- Tenant isolation: no tenant can read another tenant's chunks under any retrieval path.
- Full observability: every query has a trace ID linking retrieval, rerank, generation, and citations.

**Non-Goals:**
- Building a chat UI — this change ships only the API + workers. UI is a downstream consumer.
- Multi-hop / agentic reasoning across multiple retrievals (single-shot retrieve-then-generate only).
- Fine-tuning embedding or LLM models — we use off-the-shelf models with prompt engineering.
- Real-time collaborative editing of source documents — ingestion is one-way (source → index).
- Image / table understanding beyond OCR text extraction (multimodal RAG is a follow-up).

## Decisions

### Decision 1: Hybrid retrieval = ChromaDB (dense) + rank_bm25 (sparse) + RRF + cross-encoder rerank

**Choice**: Run dense and sparse queries in parallel, fuse top-50 from each with Reciprocal Rank Fusion (k=60), then rerank top-30 fused candidates with a cross-encoder (`bge-reranker-v2-m3`) to produce final top-5. Dense vectors live in ChromaDB (persistent client, server mode in prod); the sparse index is an in-process `rank_bm25.BM25Okapi` built and persisted per tenant, mmap-loaded on worker startup, and incrementally rebuilt on ingestion deltas.

**Why**:
- RRF is parameter-free, robust across score distributions, and beats weighted sum fusion when score scales differ.
- Cross-encoder rerank consistently adds 10–20 points to NDCG@5 on internal eval sets vs. fusion alone.
- ChromaDB ships with a usable Python client, supports rich metadata filtering (`where={"tenant_id": ...}`), runs both embedded (dev) and as an HTTP server (prod), and avoids the operational cost of a full Postgres+pgvector deployment.
- `rank_bm25` keeps the sparse index in the same process as the retrieval service — no extra Elasticsearch/OpenSearch cluster to operate at v1 scale (≤ 5M chunks per tenant).

**Alternatives considered**:
- *pgvector + OpenSearch*: Rejected for v1 — doubles the operational surface for a system whose initial corpus fits comfortably in ChromaDB + in-process BM25.
- *Single dense store (Pinecone / Weaviate)*: Rejected — keyword search remains critical for acronyms, error codes, and exact identifiers common in internal docs.
- *LLM-based reranker (Cohere Rerank)*: Considered for future — pluggable behind a `Reranker` protocol, but cross-encoder chosen for v1 to keep the hot path on-prem.
- *Tantivy / Whoosh* (on-disk BM25): Considered as an upgrade path once a single tenant's corpus exceeds the in-process budget (~2GB serialized index); abstracted behind a `SparseIndex` protocol so the swap is non-breaking.

### Decision 2: Chunking = three switchable strategies behind a `Chunker` protocol; default = recursive-by-headers

**Choice**: Define a `Chunker` protocol with three concrete implementations, selectable per source via the `chunking_strategy` config:

1. **`fixed_size`** (baseline) — fixed-window character/token splits with overlap. Backed by `langchain_text_splitters.CharacterTextSplitter` (or `TokenTextSplitter`) with `chunk_size=512`, `chunk_overlap=64`.
2. **`recursive_by_headers`** (default, structure-aware) — `MarkdownHeaderTextSplitter` / `HTMLHeaderTextSplitter` for structural boundaries, then `RecursiveCharacterTextSplitter.from_tiktoken_encoder(chunk_size=512, chunk_overlap=64)` within each section. Header metadata is propagated into every chunk's `section_heading`.
3. **`semantic`** — topic-boundary splitter that embeds successive sentence groups with `text-embedding-3-small`, then cuts at points where adjacent embeddings drop below a cosine threshold (default `0.78`, configurable). Implemented via `langchain_experimental.text_splitter.SemanticChunker` (or an equivalent in-house wrapper using the project's `EmbeddingProvider`).

Every chunk records `chunking_strategy` in its metadata so retrieval quality can be A/B compared per strategy in the eval harness.

**Why**:
- Each strategy wins on different content shapes: fixed-size is the predictable baseline; recursive-by-headers preserves semantic units in well-structured docs; semantic chunking handles long-form prose (policy memos, runbooks) where headers are sparse.
- Strategy-level provenance enables data-driven tuning — the eval harness slices faithfulness and context-precision by `chunking_strategy` to pick the right default per source type.

**Alternatives**: Single hard-coded strategy (rejected — corpus is heterogeneous; one strategy regresses quality somewhere); LLM-driven chunking on every doc (rejected — cost-prohibitive at 500k chunks; reserved as a future tier).

### Decision 3: Embeddings = `text-embedding-3-small` (1536-dim) with provider abstraction

**Choice**: Default to OpenAI `text-embedding-3-small`; abstract behind an `EmbeddingProvider` protocol so Bedrock Titan / Azure equivalents are swap-in. The same provider is used for both chunk indexing and semantic chunking. Cache embeddings keyed by `sha256(normalized_text)` so re-ingestion is idempotent.

**Why**: `text-embedding-3-small` is ~5× cheaper than `text-embedding-3-large` and still tops MTEB for its size class, which makes the 3-strategy chunking experiments and the dedup pre-check affordable. The smaller dimensionality (1536 vs. 3072) halves the ChromaDB memory footprint per chunk. The provider abstraction preserves the option to upgrade per-tenant.

**Alternatives**: `text-embedding-3-large` (rejected for v1 default — 2× the storage cost for a modest quality bump; available as a per-tenant override); `bge-large-en-v1.5` self-hosted (rejected for v1 — GPU ops overhead).

### Decision 4: Citations = numbered footnote markers with structured `sources` array

**Choice**: The LLM emits answer text with `[^1]`, `[^2]` markers; the API response returns a parallel `sources: [{n, chunk_id, doc_id, doc_title, url, snippet, score}]` array. Citations are validated server-side: any marker referencing an index not in the retrieved set causes the answer to be rejected and regenerated once (then fail closed with a "low confidence" response).

**Why**: Decouples display format from model output, lets UIs render citations as links / popovers, and gives us a server-side hallucination guardrail.

**Alternatives**: Inline `<cite chunk_id="...">` XML (rejected — verbose, harder for models to emit consistently); post-hoc citation attribution (rejected — adds latency and a second model call).

### Decision 5: LLM orchestration = LangGraph state machine, not free-form LangChain chains

**Choice**: Use LangGraph for the retrieve → rerank → generate → validate-citations → (optional regenerate) flow. Each node is a typed function; state is a Pydantic model.

**Why**: Explicit graph makes the citation-validation retry loop debuggable, supports conditional edges (refuse on low retrieval confidence), and integrates cleanly with LangSmith / OpenTelemetry tracing.

**Alternatives**: Plain async function pipeline (rejected — loses observability hooks and conditional routing for free).

### Decision 6: Ingestion = Celery workers with hash-based idempotency

**Choice**: Each source document gets a `content_hash`. The ingestion task is idempotent: if `content_hash` is unchanged, skip embedding & indexing. Document deletes mark chunks `tombstoned` (soft delete) and a nightly compactor removes them from both stores. Workers are partitioned by tenant onto separate queues for noisy-neighbor isolation.

**Why**: Hash-based idempotency is the simplest correct strategy for "re-process this source" semantics. Soft delete preserves audit trails. Per-tenant queues prevent one tenant's bulk re-ingest from starving another's queries.

**Alternatives**: Stateful streaming ingestion (Kafka Connect) — rejected as overkill for v1 batch SLAs.

### Decision 7: Tenant isolation = row-level via mandatory `tenant_id` predicate, enforced in repository layer

**Choice**: Every chunk, document, and source row has a non-null `tenant_id`. The repository layer takes a `RequestContext` and *automatically* injects `WHERE tenant_id = :ctx.tenant_id` for SQL and `where={"tenant_id": ...}` for ChromaDB. Raw SQL or unfiltered Chroma queries are forbidden outside the repository module (lint rule).

**Why**: Defense-in-depth — even if a handler forgets the filter, the repository enforces it. Lint rule prevents regression.

**Alternatives**: Postgres RLS policies (kept as a *future* second layer once we move metadata to a tenant-per-schema model).

### Decision 8: Near-duplicate detection = cosine > 0.95 against existing tenant chunks, skip on insert

**Choice**: Before inserting a newly embedded chunk into ChromaDB and BM25, query ChromaDB for the top-1 nearest neighbour within the same `tenant_id` scope. If the cosine similarity exceeds `0.95` (configurable per source), mark the new chunk `duplicate_of: <existing_chunk_id>`, persist the metadata row for audit, and **skip** inserting it into either index. Duplicate decisions are recorded in the audit log with both `chunk_id` values and the similarity score.

**Why**:
- Internal documentation routinely contains copy-pasted boilerplate (legal headers, runbook stubs, onboarding snippets). Without dedup, retrieval wastes context-window slots on redundant content, which directly degrades faithfulness and answer quality.
- Doing the check at insert time is cheaper and more correct than post-hoc dedup at query time — the embedding already has to be computed for indexing, so the marginal cost is a single nearest-neighbour query.
- Preserving the duplicate's metadata row (without indexing it) keeps the audit trail and supports surfacing "this fact also appears in N other docs" in the UI.

**Alternatives**: Hash-based exact dedup only (rejected — misses paraphrased or re-formatted duplicates); LSH/MinHash on raw text (rejected — weaker than embedding cosine on prose, and we already have the embedding); query-time dedup on retrieved chunks (kept as a *secondary* safety net, but insert-time is primary).

## Risks / Trade-offs

- **Risk**: Cross-encoder rerank adds 150–300ms latency per query → **Mitigation**: Pin reranker to a CPU-optimized ONNX build; batch candidates; cap at top-30 inputs; add p95 SLO and fallback to RRF-only if reranker latency exceeds budget.
- **Risk**: LLM ignores "cite-or-refuse" instruction and hallucinates → **Mitigation**: Server-side citation validation regex + retrieval-coverage check; rejected answers trigger one regeneration with a stricter prompt, then fail closed with `low_confidence: true`.
- **Risk**: Embedding provider outage halts all queries → **Mitigation**: Query embeddings cached by question hash; circuit breaker on embedding provider returns a graceful 503 with retry-after; secondary provider configured as failover (Azure as backup for OpenAI).
- **Risk**: Hybrid index drift (ChromaDB and BM25 index out of sync after partial failures) → **Mitigation**: Ingestion writes are wrapped in a saga — both stores must ack or the chunk is marked `pending` and retried; nightly reconciliation job compares chunk-id sets between ChromaDB and the persisted BM25 index.
- **Risk**: Aggressive dedup threshold drops legitimately distinct chunks → **Mitigation**: Threshold (default 0.95) is configurable per source; every dedup decision is logged with both chunk_ids and the score so it's auditable and tunable; eval harness includes a `dedup_recall` check on a hand-labelled set.
- **Risk**: In-process BM25 index outgrows worker memory at high per-tenant chunk counts → **Mitigation**: `SparseIndex` is an abstraction; if a tenant exceeds the configured chunk threshold (default 1M), an operations runbook switches that tenant to the on-disk Tantivy implementation without touching application code.
- **Risk**: PII leakage via citations in answers → **Mitigation**: PII scrubber runs in the ingestion pipeline (Presidio); flagged chunks are tagged `sensitivity: restricted` and only retrievable for tenants with elevated scope.
- **Risk**: Cost blowout from large-context LLM calls → **Mitigation**: Per-tenant monthly token budget enforced in middleware; queries exceeding budget return `429 budget_exceeded`; observability dashboard surfaces top-10 spenders.
- **Trade-off**: Single-shot retrieval (no multi-hop) limits answers requiring synthesis across distant documents. Accepted for v1; multi-hop is a follow-up change.

## Migration Plan

Greenfield — no data migration. Rollout phases:

1. **Phase 0 — Infra provisioning**: Provision Postgres (metadata only, no pgvector), ChromaDB server, Redis, object storage; set up CI/CD; deploy empty API behind a feature flag (`rag_enabled=false`).
2. **Phase 1 — Internal alpha (1 tenant)**: Ingest 1 pilot tenant's documentation; run golden-question eval offline; tune hybrid weights and rerank cutoffs.
3. **Phase 2 — Closed beta (5 tenants)**: Enable for 5 internal tenants behind feature flag; monitor cost, latency, and answer-quality dashboards for 2 weeks.
4. **Phase 3 — General availability**: Remove feature flag default; publish API docs; onboard remaining tenants via self-service ingestion.

**Rollback**: Feature flag `rag_enabled` toggles the API surface off (returns 503). Indexes and workers remain in place — no destructive operations. A bad ingestion can be reverted by replaying from object-storage raw documents (full audit retained).

## Open Questions

- Which embedding model do we standardize on long-term? OpenAI `text-embedding-3-large` is the v1 choice, but does Security require a self-hosted model before GA? — *Owner: Security & ML Platform.*
- Should reranker run as a co-located CPU service or a separate microservice? Co-located is simpler; separate scales independently. — *Decide before Phase 2.*
- How do we handle source documents that change permissions after ingestion (e.g., a Confluence page that becomes restricted)? Pull-based permission sync vs. push webhooks from source systems. — *Owner: Documentation Platform team.*
- What is the contract for streaming citation events? Send citations after the final token or interleaved as tokens reference them? Affects UI complexity. — *Resolve with frontend consumers before API freeze.*
