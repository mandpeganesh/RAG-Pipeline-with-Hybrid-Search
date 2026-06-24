# syntax=docker/dockerfile:1.9
#
# Production image for the FastAPI HTTP surface.
# Multi-stage: deterministic dep install via uv → slim runtime, non-root.

###############################################################################
# Stage 1 — builder: resolve & install deps with uv into a relocatable venv
###############################################################################
FROM ghcr.io/astral-sh/uv:0.7.13-python3.12-bookworm-slim AS builder

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Install deps first (cached layer) — only re-run when lockfile changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Now copy source and install the project itself.
COPY app ./app
COPY core ./core
COPY ingestion ./ingestion
COPY retrieval ./retrieval
COPY generation ./generation
COPY workers ./workers
COPY eval ./eval
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

###############################################################################
# Stage 2 — runtime: python-slim, non-root, only the venv + source
###############################################################################
FROM python:3.12.7-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PATH="/opt/venv/bin:$PATH" \
    VIRTUAL_ENV=/opt/venv \
    PORT=8080

# curl is needed for HEALTHCHECK; tini gives us PID 1 with signal forwarding.
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl tini ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Non-root user (uid/gid 10001 — well outside any host UID range).
RUN groupadd --system --gid 10001 app \
 && useradd  --system --uid 10001 --gid app --home /home/app --shell /sbin/nologin app \
 && mkdir -p /app /home/app \
 && chown -R app:app /app /home/app

WORKDIR /app

COPY --from=builder --chown=app:app /opt/venv /opt/venv
COPY --chown=app:app app ./app
COPY --chown=app:app core ./core
COPY --chown=app:app ingestion ./ingestion
COPY --chown=app:app retrieval ./retrieval
COPY --chown=app:app generation ./generation
COPY --chown=app:app workers ./workers
COPY --chown=app:app eval ./eval

USER app

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/healthz" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8080", \
     "--proxy-headers", \
     "--forwarded-allow-ips", "*", \
     "--no-access-log"]
