# document-ingestion Specification

## Purpose
Load, normalize, chunk, embed, and index documents from heterogeneous sources into hybrid (vector + keyword) stores with metadata and incremental updates.

## Requirements

### Requirement: Source Connector Registration
The system SHALL support pluggable source connectors registered by type (`local_fs`, `s3`, `confluence`, `sharepoint`, `git`), each configured via a typed Pydantic config block per source, and discoverable through a `SourceConnector` protocol.

#### Scenario: Operator registers an S3 source
- **WHEN** an operator submits a source registration with `type: s3`, a bucket, prefix, and credentials reference
- **THEN** the system persists the source, validates connectivity by listing one object, and returns a `source_id` with status `active`

#### Scenario: Unknown connector type is rejected
- **WHEN** an operator submits a source with `type: dropbox` and no Dropbox connector is registered
- **THEN** the system rejects the request with HTTP 400 and an error code `unknown_connector_type`

### Requirement: Document Loading and Normalization
The system SHALL load raw documents from registered sources, extract text from supported formats (Markdown, HTML, PDF, DOCX, plain text, and PNG/JPEG images via OCR), and produce a canonical normalized representation containing `doc_id`, `source_id`, `tenant_id`, `title`, `body_markdown`, `metadata` (author, last-modified, URL), and `content_hash` (sha256 of body).

#### Scenario: A PDF is ingested and normalized
- **WHEN** the loader processes a PDF document from a registered source
- **THEN** the system extracts text via OCR-aware parsing, produces a normalized record with non-empty `body_markdown` and a deterministic `content_hash`

#### Scenario: An image is ingested via OCR
- **WHEN** the loader processes a PNG or JPEG image from a registered source
- **THEN** the system extracts its text via OCR and produces a normalized record; an image with no recognizable text is skipped with audit reason `empty_document`

#### Scenario: Unsupported format is skipped with audit
- **WHEN** the loader encounters a file with an unsupported MIME type (e.g., `application/zip`)
- **THEN** the system skips ingestion, records an audit entry with reason `unsupported_format`, and continues processing the remaining documents

### Requirement: Configurable Chunking Strategies
The system SHALL support three chunking strategies selectable per source via a `chunking_strategy` config value, all exposed behind a common `Chunker` protocol:

- `fixed_size`: fixed-window splits of 512 tokens with 64-token overlap (baseline).
- `recursive_by_headers`: structural splitter on Markdown / HTML headers (and PDF page boundaries), then recursive character splitting (512 tokens, 64 overlap) within each section. This is the default.
- `semantic`: topic-boundary splitter that embeds successive sentence groups and cuts at points where adjacent embedding cosine drops below a configurable threshold (default `0.78`).

Every emitted chunk SHALL carry `chunk_id`, `doc_id`, `tenant_id`, `chunk_index` (zero-based position within the document), `section_heading` (nullable for `fixed_size`), `text`, `token_count`, `char_count`, and `chunking_strategy` (one of the three values above).

#### Scenario: Operator selects fixed-size strategy
- **WHEN** a source is configured with `chunking_strategy: fixed_size` and a document is ingested
- **THEN** the document is split into fixed 512-token windows with 64-token overlap, every chunk's `chunking_strategy` metadata is `"fixed_size"`, and `section_heading` is `null`

#### Scenario: Default recursive-by-headers preserves section boundaries
- **WHEN** a Markdown document with multiple `##` sections is ingested with the default `recursive_by_headers` strategy
- **THEN** chunks do not cross `##` section boundaries, every chunk's `section_heading` matches its parent heading text, and `chunking_strategy` is `"recursive_by_headers"`

#### Scenario: Semantic strategy cuts on topic shift
- **WHEN** a long-form prose document is ingested with `chunking_strategy: semantic` and the configured cosine threshold is 0.78
- **THEN** chunk boundaries are placed where adjacent sentence-group embedding cosine drops below 0.78, and every chunk's `chunking_strategy` is `"semantic"`

#### Scenario: Unknown strategy is rejected at config time
- **WHEN** a source is registered with `chunking_strategy: experimental_new`
- **THEN** the registration is rejected with HTTP 400 and error code `unknown_chunking_strategy`

### Requirement: Embedding with Provider Abstraction and Caching
The system SHALL embed chunks via a pluggable `EmbeddingProvider` interface (OpenAI, Azure OpenAI, Bedrock) defaulting to OpenAI `text-embedding-3-small` (1536-dim), batch requests to the provider, and cache embeddings keyed by `sha256(normalized_text)` so re-ingestion of unchanged chunks does not re-call the provider.

#### Scenario: Default provider uses text-embedding-3-small
- **WHEN** a tenant has no embedding override and a chunk is embedded
- **THEN** the request is sent to OpenAI `text-embedding-3-small` and the resulting vector has length 1536

#### Scenario: Re-ingesting an unchanged document skips embedding calls
- **WHEN** a document is re-ingested and its `content_hash` is unchanged
- **THEN** zero embedding API calls are made and existing embeddings are reused

#### Scenario: Embedding provider outage triggers circuit breaker
- **WHEN** the embedding provider returns 5xx errors for 5 consecutive requests
- **THEN** the circuit breaker opens, in-flight chunks are marked `pending_embedding`, and the worker pauses for the configured cool-down before retrying

### Requirement: Near-Duplicate Detection on Insert
Before inserting a newly embedded chunk into ChromaDB or BM25, the system SHALL query ChromaDB for the top-1 nearest neighbour scoped to the same `tenant_id`, and if cosine similarity exceeds the configured threshold (default `0.95`, per-source override allowed) the chunk SHALL be flagged as a duplicate, persisted in the metadata DB with `duplicate_of: <existing_chunk_id>` and `dedup_score: <float>`, and SHALL NOT be indexed in either store.

#### Scenario: Highly similar chunk is skipped
- **WHEN** a candidate chunk's top-1 cosine similarity against an existing tenant chunk is 0.97
- **THEN** the candidate is recorded with `duplicate_of` pointing at the existing chunk and `dedup_score: 0.97`, and zero writes are made to ChromaDB or BM25 for the candidate

#### Scenario: Below-threshold chunk is indexed normally
- **WHEN** a candidate chunk's top-1 cosine similarity is 0.82 (below default 0.95)
- **THEN** the chunk is indexed into both ChromaDB and BM25 and its metadata row carries `duplicate_of: null`

#### Scenario: Cross-tenant similarity does not trigger dedup
- **WHEN** a candidate chunk's nearest neighbour with cosine 0.98 belongs to a different tenant
- **THEN** the candidate is indexed normally (dedup is strictly per-tenant) and the metadata row carries `duplicate_of: null`

#### Scenario: Dedup decision is audited
- **WHEN** any insert is skipped due to dedup
- **THEN** an audit log entry is written containing both `chunk_id` values, `dedup_score`, `tenant_id`, and `source_id`

### Requirement: Dual-Store Indexing with Saga Consistency
The system SHALL index each non-duplicate chunk into both ChromaDB (dense vector store) and a `rank_bm25.BM25Okapi` index (sparse, per-tenant, persisted to object storage as a versioned snapshot). The ChromaDB record SHALL include metadata: `tenant_id`, `doc_id`, `doc_title`, `source_id`, `chunk_index`, `section_heading`, `chunking_strategy`, `char_count`, `token_count`, `sensitivity`, and `content_hash`. Both writes SHALL succeed before the chunk is marked `indexed`; if either fails the chunk SHALL be marked `pending` and retried, and a nightly reconciliation job SHALL detect and repair drift between stores.

#### Scenario: Both stores acknowledge a chunk write
- **WHEN** a chunk is written to ChromaDB and the BM25 index and both return success
- **THEN** the chunk's status transitions to `indexed` in the metadata database and the ChromaDB record carries all listed metadata fields

#### Scenario: Sparse store write fails
- **WHEN** the dense write succeeds but the BM25 index update returns an error
- **THEN** the chunk status is set to `pending`, an error is logged with the chunk_id, and the chunk is re-queued for retry with exponential backoff

#### Scenario: Reconciliation detects orphan chunks
- **WHEN** the nightly reconciliation job runs and finds a chunk present in ChromaDB but missing from the BM25 snapshot
- **THEN** the job re-indexes the chunk into the sparse store and emits a `reconciliation_repair` metric

### Requirement: Incremental Re-Indexing on Document Change
The system SHALL detect upstream document changes by comparing the new `content_hash` to the stored hash, and SHALL update only chunks whose section content actually changed rather than re-indexing the entire document.

#### Scenario: Edit to one section re-indexes only affected chunks
- **WHEN** a document is re-ingested and only one `##` section's text has changed
- **THEN** only chunks belonging to that section are re-embedded and re-indexed; all other chunks retain their original `chunk_id` and embeddings

#### Scenario: Document deletion soft-deletes chunks
- **WHEN** a document is removed from its upstream source
- **THEN** all its chunks are marked `tombstoned: true` and become invisible to retrieval immediately, and a nightly compactor physically removes them after 30 days

### Requirement: Tenant Isolation in Ingestion
The system SHALL enforce non-null `tenant_id` on every source, document, and chunk record, and SHALL reject ingestion writes that lack a tenant context.

#### Scenario: Worker without tenant context is rejected
- **WHEN** an ingestion task is enqueued without a `tenant_id` in its payload
- **THEN** the task fails fast with error `missing_tenant_context` and does not write to either store

### Requirement: PII Scrubbing on Ingestion
The system SHALL run a PII detector (e.g., Presidio) over normalized document text during ingestion, and chunks containing detected PII SHALL be tagged with `sensitivity: restricted` and surfaced only to tenants holding the `restricted_read` scope.

#### Scenario: Chunk containing an SSN is tagged restricted
- **WHEN** a normalized document section contains a US Social Security Number
- **THEN** the resulting chunks are tagged `sensitivity: restricted` and the audit log records the PII categories detected

#### Scenario: Restricted chunk is filtered for unauthorized tenant
- **WHEN** a query is issued by a tenant lacking the `restricted_read` scope
- **THEN** chunks with `sensitivity: restricted` are excluded from both the dense and sparse retrieval result sets before fusion
