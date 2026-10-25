# grounded-generation Specification

## Purpose
Generate answers strictly grounded in retrieved passages with inline citations, refusal on insufficient context, and configurable system prompts per use case.

## Requirements

### Requirement: Grounded Prompt Construction
The system SHALL construct the LLM prompt from retrieved chunks using a deterministic template that includes a numbered context block (one entry per chunk with `[n]`, `title`, `text`) and a system instruction requiring the model to answer only from the provided context and emit `[^n]` citation markers for every factual claim.

#### Scenario: Prompt includes all retrieved chunks
- **WHEN** retrieval returns 5 chunks
- **THEN** the constructed prompt contains a context block with exactly 5 numbered entries `[1]` through `[5]` in retrieval order

#### Scenario: System instruction enforces grounding
- **WHEN** the prompt is constructed
- **THEN** the system message contains an explicit instruction to answer only from the provided context and to refuse with a stated phrase if the context is insufficient

### Requirement: Cite-or-Refuse Behavior
The generation SHALL produce either (a) an answer containing at least one `[^n]` citation marker referencing a chunk in the provided context, or (b) an explicit refusal message indicating insufficient context. Answers without citations SHALL be rejected as ungrounded.

#### Scenario: Answer with valid citations is accepted
- **WHEN** the model returns text containing `[^1]` and `[^3]` and both indices exist in the context block
- **THEN** the answer is accepted and the response carries `grounded: true`

#### Scenario: Answer with no citations is rejected and regenerated once
- **WHEN** the model returns text with no `[^n]` markers
- **THEN** the system regenerates once with a stricter prompt; if the second attempt also lacks citations the system returns a low-confidence refusal with `grounded: false`

#### Scenario: Insufficient-context refusal is honored
- **WHEN** the model returns the configured refusal phrase (e.g., "I don't have enough information…")
- **THEN** the response carries `grounded: false` and no citation validation is performed

### Requirement: Citation Validation
The system SHALL parse `[^n]` markers from the generated answer and validate that every `n` corresponds to an index in the provided context block. Answers referencing out-of-range indices SHALL be regenerated once; if the regeneration also fails validation the answer SHALL be rejected with `grounded: false` and a `citation_validation_failed` error code.

#### Scenario: Out-of-range citation triggers regeneration
- **WHEN** the model returns `[^9]` but only 5 chunks were provided
- **THEN** the system regenerates the answer once with a corrective instruction citing the valid range

#### Scenario: Repeated validation failure fails closed
- **WHEN** both the original and regenerated answers cite out-of-range indices
- **THEN** the system returns `grounded: false`, `error: "citation_validation_failed"`, and does not surface the ungrounded text as an answer

### Requirement: Low-Confidence Routing
When the retrieval step flags `low_confidence: true`, the generation step SHALL emit the configured refusal message without calling the LLM (or with a short, deterministic refusal template) to save tokens and prevent hallucination.

#### Scenario: Low-confidence query short-circuits generation
- **WHEN** retrieval returns `low_confidence: true`
- **THEN** the LLM is not invoked, the response is the deterministic refusal text, and `tokens_used.generation = 0`

### Requirement: Structured Response Schema
Every response from the generation layer SHALL conform to a schema containing `answer` (string), `grounded` (boolean), `low_confidence` (boolean), `sources` (array of `{n, chunk_id, doc_id, doc_title, url, snippet, score}` ordered by `n`), `model` (string), `tokens_used` (`{prompt, completion}`), and `trace_id` (string).

#### Scenario: Response shape matches schema
- **WHEN** the generation layer returns a result
- **THEN** the response validates against the documented Pydantic schema with no missing required fields

### Requirement: Streaming Generation with Deferred Citation Resolution
The system SHALL support streaming answers token-by-token over Server-Sent Events. Token events SHALL stream as produced; a terminal `sources` event SHALL be emitted after the final token containing the resolved `sources` array.

#### Scenario: Streaming emits tokens then sources
- **WHEN** a client subscribes to a streaming query
- **THEN** the client receives a sequence of `token` events followed by exactly one `sources` event followed by a `done` event

#### Scenario: Streaming refusal still emits sources event
- **WHEN** a streaming query results in a refusal (low confidence or ungrounded)
- **THEN** the stream still emits a `sources` event with an empty array and `grounded: false`, followed by `done`

### Requirement: Pluggable LLM Provider
The generation layer SHALL invoke the LLM through an `LLMProvider` protocol (OpenAI, Azure OpenAI, Bedrock), with provider selection driven by configuration and per-tenant overrides.

#### Scenario: Tenant override selects provider
- **WHEN** tenant B has a configured override `llm_provider: bedrock`
- **THEN** queries from tenant B are routed to the Bedrock provider regardless of the global default

#### Scenario: Provider outage falls over to secondary
- **WHEN** the primary LLM provider returns 5xx for the request and a secondary is configured
- **THEN** the system retries once against the secondary provider and labels the response `provider: <secondary_id>`

### Requirement: Per-Tenant Token Budget
The system SHALL track monthly token consumption per tenant and SHALL reject generation when the tenant's budget is exhausted, returning HTTP 429 with error `budget_exceeded`.

#### Scenario: Budget exhausted blocks generation
- **WHEN** tenant C's month-to-date `tokens_used.total` exceeds its configured monthly budget
- **THEN** the query returns HTTP 429 with body containing `error: "budget_exceeded"` and `reset_at: <ISO-8601>`
