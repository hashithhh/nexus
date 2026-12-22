# syntax=docker/dockerfile:1.7
# Model gateway image. Build context is the repo root (see docker-compose.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY apps/gateway/requirements.lock.txt ./
RUN pip install -r requirements.lock.txt

COPY apps/gateway/pyproject.toml apps/gateway/README.md ./
COPY apps/gateway/gateway ./gateway
RUN pip install --no-deps .

RUN groupadd --system --gid 1001 appgroup \
    && useradd --system --uid 1001 --gid appgroup --no-create-home appuser
USER appuser

EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz', timeout=2).read()"

CMD ["python", "-m", "gateway"]
