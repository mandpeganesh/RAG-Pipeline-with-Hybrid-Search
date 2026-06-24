# rag-pipeline

Production-grade Retrieval-Augmented Generation (RAG) service.

> Scaffolding stub — full setup, env vars, and workflows will be documented in task **1.7**. See [`openspec/changes/implement-production-grade-rag-pipeline/`](openspec/changes/implement-production-grade-rag-pipeline/) for the active change.

## Quick start (dev)

```powershell
# 1. Install Python 3.12 if missing (uv will fetch it automatically based on .python-version)
uv python install 3.12

# 2. Resolve & install dependencies into a project-local venv
uv sync

# 3. Verify
uv run python -c "import fastapi, chromadb, langgraph; print('ok')"
```
