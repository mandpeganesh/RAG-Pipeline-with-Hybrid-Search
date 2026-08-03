"""Request context propagated through every operation in the RAG pipeline.

``RequestContext`` is resolved once per request (from the bearer token in the
API, or injected directly in Celery tasks) and then threaded through every
repository call, retrieval step, and LLM invocation so that:

* Every SQL / ChromaDB query is automatically scoped to the correct tenant.
* Traces carry ``tenant_id`` and ``user_id`` attributes.
* Audit log entries are linked to a specific user and trace.

Usage::

    ctx = RequestContext(
        tenant_id=uuid.UUID("..."),
        user_id="user@example.com",
        scopes={"query", "ingest"},
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
    )
    chunks = await chunk_repo.list_for_document(doc_id, ctx=ctx)
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Immutable per-request context carrying identity and observability fields.

    Attributes:
        tenant_id:  UUID of the tenant making the request.  All repository
                    and vector-store calls use this to enforce row-level
                    isolation.
        user_id:    Opaque string identifying the end-user (e.g. an OIDC
                    ``sub`` claim).  Stored in audit log rows; never logged
                    at INFO level.
        scopes:     Set of OAuth2 scopes granted to this request (e.g.
                    ``{"query"}``, ``{"ingest"}``, ``{"admin"}``).
        trace_id:   W3C trace-id string (32 hex chars) used to correlate
                    spans across retrieval, generation, and audit log rows.
                    Defaults to a freshly generated random trace-id when not
                    provided by the caller.
    """

    tenant_id: uuid.UUID
    user_id: str
    scopes: frozenset[str]
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def has_scope(self, scope: str) -> bool:
        """Return ``True`` if *scope* is present in the granted scopes."""
        return scope in self.scopes

    def require_scope(self, scope: str) -> None:
        """Raise ``PermissionError`` if *scope* is not granted."""
        if scope not in self.scopes:
            msg = f"Required scope {scope!r} not granted (tenant={self.tenant_id})"
            raise PermissionError(msg)
