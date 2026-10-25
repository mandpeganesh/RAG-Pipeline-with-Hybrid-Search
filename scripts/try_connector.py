# ruff: noqa: T201  (a CLI: printing is its output)
"""Try a source connector end to end: list -> fetch -> normalize, printing each document.

Run from the repo root (see docs/connectors.md for every connector's options):
    uv run --env-file .env python -m scripts.try_connector local_fs root=openspec/specs
    uv run --env-file .env python -m scripts.try_connector s3 bucket=rag-raw-docs \
        endpoint_url=http://localhost:9000 region=us-east-1
Add --show to print each document's Markdown body.
"""

import io
import sys
import uuid

from core.context import RequestContext
from ingestion.connectors.registry import build_connector
from ingestion.normalizer import Normalizer

if isinstance(sys.stdout, io.TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8")  # Windows console defaults to cp1252 (no emoji)

connector_type = sys.argv[1]
config = dict(arg.split("=", 1) for arg in sys.argv[2:] if "=" in arg)
show = "--show" in sys.argv

connector = build_connector(connector_type, config)
ctx = RequestContext(tenant_id=uuid.uuid4(), user_id="local", scopes=frozenset({"ingest"}))
source_id = uuid.uuid4()

count = 0
for ref in connector.list_documents(since=None):
    doc = Normalizer().normalize(ref, connector.fetch(ref), ctx=ctx, source_id=source_id)
    if doc is None:
        continue  # skipped; the audit warning above says why
    count += 1
    print(f"{ref.uri:50} {doc.metadata['mime_type']:20} {doc.content_hash[:12]}  {doc.title!r}")
    if show:
        print(doc.body_markdown, "\n" + "-" * 80)
print(f"\n{count} document(s) loaded")
