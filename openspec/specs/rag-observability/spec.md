# rag-observability Specification

## Purpose
End-to-end tracing, metrics, structured logs, and an offline evaluation harness for retrieval and generation quality.

## Requirements

### Requirement: Distributed Tracing
The system SHALL emit OpenTelemetry traces for every query and ingestion request, with spans for `embed_query`, `dense_retrieval`, `sparse_retrieval`, `rrf_fusion`, `rerank`, `prompt_build`, `llm_call`, and `citation_validate`. Every span SHALL carry attributes `tenant_id`, `trace_id`, `chunk_count`, and `latency_ms`.

#### Scenario: End-to-end trace is emitted for a query
- **WHEN** a query is processed
- **THEN** a single trace contains all the listed spans in causal order with non-zero durations and the same root `trace_id`

#### Scenario: Trace ID propagates to response
- **WHEN** a query response is returned
- **THEN** the response includes the originating `trace_id` in both the body and an `X-Trace-Id` header

### Requirement: Structured Logging
The system SHALL emit JSON-structured logs for every request with fields `timestamp`, `level`, `tenant_id`, `trace_id`, `event`, `latency_ms`, and event-specific fields, and SHALL NOT emit raw question text or answer text at any level below `DEBUG`.

#### Scenario: Default log level excludes user content
- **WHEN** a query is processed at `INFO` log level
- **THEN** no log line contains the user's question text or the generated answer text

#### Scenario: DEBUG level includes content with redaction
- **WHEN** logging is set to `DEBUG`
- **THEN** question and answer text are logged but any text matching PII patterns (emails, SSNs, phone numbers) is redacted before emission

### Requirement: Prometheus Metrics
The system SHALL expose Prometheus metrics at `/metrics` including counters (`rag_queries_total`, `rag_ingest_jobs_total`, `rag_citation_validation_failures_total`), histograms (`rag_query_latency_seconds`, `rag_retrieval_latency_seconds`, `rag_rerank_latency_seconds`, `rag_llm_latency_seconds`, `rag_tokens_used`), and gauges (`rag_pending_chunks`, `rag_circuit_breaker_open`).

#### Scenario: Metrics endpoint is scrapable
- **WHEN** Prometheus scrapes `GET /metrics`
- **THEN** the response is HTTP 200 in the Prometheus exposition format containing all listed metric names with `tenant_id` and `provider` labels where applicable

### Requirement: Query Audit Log
The system SHALL persist an audit record for every query with `trace_id`, `tenant_id`, `user_id`, `question_hash`, `retrieved_chunk_ids`, `grounded`, `low_confidence`, `tokens_used`, `latency_ms`, and `created_at`, retained for the configured retention period (default 90 days).

#### Scenario: Audit record is written
- **WHEN** any query is processed (including refusals and errors)
- **THEN** exactly one audit record is persisted with the documented schema

#### Scenario: Audit record omits raw question text
- **WHEN** the audit record is written
- **THEN** the persisted row contains only `question_hash` (sha256), never the plaintext question

### Requirement: Offline Evaluation Harness
The system SHALL include an evaluation harness that runs a golden-question dataset against the deployed retriever and generator, computing context precision, context recall, faithfulness, and answer relevance (e.g., via `ragas`), and outputting a JSON report and a Markdown summary.

#### Scenario: Eval harness runs on a versioned dataset
- **WHEN** an engineer invokes `python -m eval.run --dataset golden_v1.jsonl --tenant pilot`
- **THEN** the harness produces `report.json` containing per-question metrics and an aggregate summary, plus a Markdown table for PR review

#### Scenario: Eval regression blocks deploy
- **WHEN** the CI eval job's aggregate faithfulness score drops more than 5 points below the previous green build
- **THEN** the CI job fails and the deploy pipeline is blocked

### Requirement: Health and Readiness Endpoints
The system SHALL expose `GET /healthz` (liveness, returns 200 if the process is running) and `GET /readyz` (readiness, returns 200 only when Postgres, OpenSearch, Redis, and the configured LLM provider are reachable).

#### Scenario: Readiness fails when a dependency is down
- **WHEN** the OpenSearch cluster is unreachable
- **THEN** `GET /readyz` returns HTTP 503 with a body listing the failed dependencies and `GET /healthz` continues to return 200

### Requirement: Cost Attribution per Tenant
The system SHALL aggregate token usage per tenant per day and expose it via `GET /v1/admin/usage` (admin-scoped), enabling cost attribution and quota enforcement.

#### Scenario: Admin retrieves daily usage
- **WHEN** an admin requests `/v1/admin/usage?tenant_id=A&from=2026-06-01&to=2026-06-15`
- **THEN** the response returns daily `tokens_used`, `queries`, and `estimated_cost_usd` per day in the range

### Requirement: Alerting Thresholds
The system SHALL define documented alert rules (delivered as Prometheus rule files in the repo) covering p95 query latency > 3s for 5 minutes, citation-validation failure rate > 5% over 15 minutes, retrieval degradation (`retrieval_degraded` rate > 1% over 10 minutes), and any open circuit breaker for more than 2 minutes.

#### Scenario: Latency alert fires on sustained breach
- **WHEN** p95 `rag_query_latency_seconds` exceeds 3.0 for 5 consecutive minutes
- **THEN** the corresponding alert rule fires with severity `page` and includes the `tenant_id` label
