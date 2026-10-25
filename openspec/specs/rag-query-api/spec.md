# rag-query-api Specification

## Purpose
Public HTTP surface for querying the RAG system, triggering ingestion, and resolving citation sources, with auth, tenancy, rate limits, and streaming.

## Requirements

### Requirement: Query Endpoint
The system SHALL expose `POST /v1/query` that accepts a JSON body with `question` (string, required, 1–2000 chars), `top_k` (int, optional, default 5, max 20), `stream` (bool, optional, default false), and `tenant_overrides` (object, optional), and returns the grounded answer schema.

#### Scenario: Valid non-streaming query returns answer
- **WHEN** an authenticated request is posted with a valid `question`
- **THEN** the response is HTTP 200 with the documented grounded answer schema and a `trace_id` header

#### Scenario: Streaming query returns SSE stream
- **WHEN** the request body sets `stream: true`
- **THEN** the response uses `Content-Type: text/event-stream` and emits `token`, `sources`, and `done` events

#### Scenario: Invalid question is rejected
- **WHEN** `question` is empty or exceeds 2000 characters
- **THEN** the response is HTTP 422 with a per-field validation error envelope

### Requirement: Ingestion Endpoint
The system SHALL expose `POST /v1/ingest` that accepts `source_id` (required) and optional `force_refresh` (bool, default false), enqueues an ingestion job, and returns HTTP 202 with `job_id` and a polling URL `/v1/jobs/{job_id}`.

#### Scenario: Ingestion request enqueues a job
- **WHEN** an authenticated operator posts a valid `source_id`
- **THEN** the response is HTTP 202 with `job_id`, `status: queued`, and `Location: /v1/jobs/{job_id}`

#### Scenario: Unknown source returns 404
- **WHEN** the posted `source_id` does not exist for the requesting tenant
- **THEN** the response is HTTP 404 with error `source_not_found`

### Requirement: Job Status Endpoint
The system SHALL expose `GET /v1/jobs/{job_id}` returning the job's `status` (`queued`, `running`, `succeeded`, `failed`, `partial`), counters (`documents_processed`, `chunks_indexed`, `errors`), and a `trace_id`.

#### Scenario: Job in progress returns running state
- **WHEN** a job is currently executing
- **THEN** the endpoint returns HTTP 200 with `status: "running"` and incrementing counters

### Requirement: Source Resolution Endpoint
The system SHALL expose `GET /v1/sources/{chunk_id}` returning the chunk's source `doc_id`, `doc_title`, `url`, `snippet`, and `last_modified`, scoped to the tenant context.

#### Scenario: Citation drill-down resolves source
- **WHEN** a UI sends a chunk_id from a prior answer's `sources` array
- **THEN** the endpoint returns HTTP 200 with the source metadata

#### Scenario: Cross-tenant access is denied
- **WHEN** tenant A requests a `chunk_id` belonging to tenant B
- **THEN** the endpoint returns HTTP 404 (not 403, to avoid existence-leak)

### Requirement: Authentication and Tenant Resolution
Every endpoint SHALL require a valid bearer token (OAuth2 / OIDC), resolve `tenant_id` and `scopes` from token claims, and reject unauthenticated requests with HTTP 401.

#### Scenario: Missing token is rejected
- **WHEN** a request omits the `Authorization` header
- **THEN** the response is HTTP 401 with `WWW-Authenticate: Bearer`

#### Scenario: Token without tenant claim is rejected
- **WHEN** the token validates but lacks a `tenant_id` claim
- **THEN** the response is HTTP 403 with error `missing_tenant_claim`

### Requirement: Rate Limiting per Tenant
The system SHALL enforce a per-tenant rate limit (default 60 queries/minute, configurable) and SHALL return HTTP 429 with `Retry-After` and `X-RateLimit-Reset` headers when exceeded.

#### Scenario: Tenant exceeds rate limit
- **WHEN** tenant A sends 61 queries in 60 seconds with default limits
- **THEN** the 61st response is HTTP 429 with `Retry-After` in seconds and an error code `rate_limited`

### Requirement: Idempotent Ingestion Requests
The system SHALL support an optional `Idempotency-Key` header on `POST /v1/ingest`; requests with the same key within a 24-hour window SHALL return the original `job_id` rather than enqueuing a duplicate job.

#### Scenario: Duplicate request returns same job
- **WHEN** a client sends two identical ingestion requests with the same `Idempotency-Key` within 24 hours
- **THEN** both responses return the same `job_id` and the second does not enqueue an additional job

### Requirement: Versioned and OpenAPI-Documented API
All endpoints SHALL be served under the `/v1/` prefix, and an OpenAPI 3.1 schema SHALL be published at `/openapi.json` describing every endpoint, request body, response body, and error envelope.

#### Scenario: OpenAPI schema is served
- **WHEN** a client fetches `GET /openapi.json`
- **THEN** the response is HTTP 200 with `application/json` containing a valid OpenAPI 3.1 document including all `/v1/*` paths

### Requirement: Consistent Error Envelope
Every error response SHALL conform to the schema `{ "error": "<machine_code>", "message": "<human_text>", "trace_id": "<uuid>", "details": <optional object> }` with the appropriate HTTP status code.

#### Scenario: Validation error returns standard envelope
- **WHEN** any endpoint rejects a request due to validation failure
- **THEN** the response body matches the documented error envelope and includes per-field details under `details.fields`
