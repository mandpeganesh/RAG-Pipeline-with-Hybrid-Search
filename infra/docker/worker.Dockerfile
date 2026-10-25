# syntax=docker/dockerfile:1.9
#
# Production image for Celery ingestion + reconciliation workers.
# Shares the same dep layer as api.Dockerfile but starts a Celery process
# instead of uvicorn, and HEALTHCHECKs via `celery inspect ping`.

###############################################################################
# Stage 1 — builder: identical resolve step (uv-cached)
###############################################################################
FROM ghcr.io/astral-sh/uv:0.7.13-python3.12-bookworm-slim AS builder

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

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
# Stage 2 — runtime
###############################################################################
FROM python:3.12.7-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PATH="/opt/venv/bin:$PATH" \
    VIRTUAL_ENV=/opt/venv \
    CELERY_APP=workers.celery_app:celery_app \
    CELERY_CONCURRENCY=4 \
    CELERY_LOGLEVEL=INFO

RUN apt-get update \
 && apt-get install -y --no-install-recommends tini ca-certificates tesseract-ocr git \
 && rm -rf /var/lib/apt/lists/*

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

# Liveness: broker reachable + this worker responds to ping.
HEALTHCHECK --interval=20s --timeout=10s --start-period=30s --retries=3 \
    CMD celery -A "${CELERY_APP}" inspect ping -d "celery@$(hostname)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sh", "-c", "exec celery -A \"${CELERY_APP}\" worker --loglevel=${CELERY_LOGLEVEL} --concurrency=${CELERY_CONCURRENCY}"]
