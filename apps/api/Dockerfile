# syntax=docker/dockerfile:1.7
# Backend image. Build context is the repo root (see docker-compose.yml).
# The small CPU models for search, reranking and claim checks. A separate stage
# keeps the download cached until the pinned file list changes.
FROM python:3.12-slim AS models
ARG WITH_SEMANTIC=true
WORKDIR /src
COPY apps/api/app/__init__.py apps/api/app/model_assets.py ./app/
COPY apps/api/scripts/fetch_semantic.py ./scripts/
RUN mkdir /models \
    && if [ "$WITH_SEMANTIC" = true ]; then PYTHONPATH=. python scripts/fetch_semantic.py --directory /models; fi

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    POETRY_VIRTUALENVS_CREATE=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install dependencies first for layer caching: this layer only rebuilds when
# the lock file changes, so source edits don't re-download every dependency.
# requirements.lock.txt pins exact versions (see the file for how to
# regenerate it) so a rebuild months from now cannot silently pull a newer,
# untested transitive dependency; pyproject.toml's `>=` bounds stay the
# source of truth for anyone installing this package as a library.
COPY apps/api/requirements.lock.txt apps/api/pyproject.toml apps/api/README.md ./
RUN pip install --upgrade pip \
    && pip install -r requirements.lock.txt

# Build with WITH_SEMANTIC=false for a smaller image that compares words only.
ARG WITH_SEMANTIC=true
COPY apps/api/requirements.semantic.lock.txt ./
RUN if [ "$WITH_SEMANTIC" = true ]; then pip install -r requirements.lock.txt -r requirements.semantic.lock.txt && pip check; fi

COPY --from=models /models /models
ENV MINILM_DIR=/models

COPY apps/api/app ./app
COPY apps/api/alembic ./alembic
COPY apps/api/alembic.ini ./alembic.ini

RUN pip install --no-deps .

# Run as a non-root user. Nothing under /app needs write access at runtime —
# Postgres is the only datastore — so a read-only ownership handoff is enough.
RUN groupadd --system --gid 1001 appgroup \
    && useradd --system --uid 1001 --gid appgroup --no-create-home appuser \
    && chown -R appuser:appgroup /app
USER appuser

EXPOSE 8000

# Run migrations on container start, then launch the API.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-keep-alive 15 --workers ${API_WORKERS:-1}"]
