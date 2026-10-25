# hybrid-retrieval Specification

## Purpose
Run dense and sparse retrieval in parallel, fuse with RRF, and rerank with a cross-encoder to return citation-ready passages.

## Requirements

### Requirement: Parallel Dense and Sparse Retrieval
The system SHALL execute dense vector retrieval (cosine similarity over ChromaDB) and sparse keyword retrieval (BM25 via `rank_bm25`) in parallel for every query, each returning the top-50 chunks scoped to the requesting tenant.

#### Scenario: Both retrievers run concurrently
- **WHEN** a query is submitted
- **THEN** ChromaDB and BM25 retrieval are dispatched concurrently and their wall-clock latency is the max of the two (not the sum)

#### Scenario: One retriever fails
- **WHEN** the BM25 index lookup returns an error and ChromaDB returns results
- **THEN** the system continues with ChromaDB results only, logs the partial-failure with the trace ID, and emits a `retrieval_degraded` metric

### Requirement: Reciprocal Rank Fusion
The system SHALL fuse the dense and sparse result lists using Reciprocal Rank Fusion (RRF) with constant `k=60`, producing a unified ranked list deduplicated by `chunk_id`.

#### Scenario: A chunk appearing in both lists is boosted
- **WHEN** the same `chunk_id` appears at rank 3 in dense and rank 5 in sparse
- **THEN** its RRF score is `1/(60+3) + 1/(60+5)` and it ranks above any chunk appearing in only one list at the same individual rank

#### Scenario: Tie-breaking is deterministic
- **WHEN** two chunks have identical RRF scores
- **THEN** they are ordered by `chunk_id` lexicographic ascending so result order is stable across calls

### Requirement: Cross-Encoder Reranking
The system SHALL rerank the top-30 fused candidates with a cross-encoder reranker, producing the final top-k (default k=5) passages returned to the generation step.

#### Scenario: Rerank changes top-1
- **WHEN** the RRF top-1 chunk has weaker query relevance than a chunk at RRF rank 7 according to the cross-encoder
- **THEN** the cross-encoder's chosen chunk becomes the final top-1

#### Scenario: Reranker latency exceeds budget triggers fallback
- **WHEN** the reranker has not returned within the configured latency budget (default 400ms)
- **THEN** the system falls back to RRF top-k, marks the response `reranked: false`, and emits a `rerank_timeout` metric

### Requirement: Tenant Scoping in Retrieval
The system SHALL inject `tenant_id` as a mandatory filter into every dense and sparse query, and the retrieval layer SHALL reject any query whose context lacks a `tenant_id`.

#### Scenario: Tenant filter is applied
- **WHEN** tenant A issues a query
- **THEN** zero chunks belonging to any other tenant appear in the dense, sparse, fused, or reranked result sets

#### Scenario: Missing tenant context is rejected
- **WHEN** an internal caller invokes the retriever without a `tenant_id`
- **THEN** the retriever raises a `MissingTenantContext` error before issuing any store query

### Requirement: Low-Confidence Detection
The system SHALL compute a retrieval confidence signal from the top reranked score, and queries whose top reranked score falls below a configurable threshold (default 0.35) SHALL be flagged `low_confidence: true` for the generation step.

#### Scenario: Low top score flags low confidence
- **WHEN** the top reranked chunk has a cross-encoder score of 0.20
- **THEN** the retrieval result is annotated `low_confidence: true`

#### Scenario: Empty candidate set
- **WHEN** both dense and sparse retrieval return zero chunks for a tenant
- **THEN** the result is `low_confidence: true` with an empty `chunks` array

### Requirement: Query Embedding Caching
The system SHALL cache query embeddings keyed by `sha256(normalized_query)` with a configurable TTL (default 1 hour) to avoid repeat embedding calls for identical queries.

#### Scenario: Repeat query within TTL skips embedding call
- **WHEN** the same query string is issued twice within the cache TTL
- **THEN** the second call performs zero embedding API requests and reuses the cached vector

### Requirement: Result Provenance
Every retrieved chunk in the final reranked list SHALL include `chunk_id`, `doc_id`, `doc_title`, `source_url`, `score_dense`, `score_sparse`, `score_rrf`, `score_rerank`, and `snippet` so downstream consumers can render citations and debug retrieval quality.

#### Scenario: Provenance fields are present
- **WHEN** the retriever returns final results
- **THEN** every entry has all listed provenance fields populated and the values are JSON-serializable
