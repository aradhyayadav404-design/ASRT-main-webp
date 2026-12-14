# Multi-stage ARM64/AMD64 production Dockerfile for ASRT FastAPI Backend
FROM python:3.12-slim AS builder

WORKDIR /build

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m pip install --no-cache-dir pip==26.3 \
 && python -m pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt pip==26.3

FROM python:3.12-slim AS runner

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEB_CONCURRENCY=2 \
    FORWARDED_ALLOW_IPS="*"

RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1001 asrt \
 && useradd --system --uid 1001 --gid 1001 --create-home asrt

COPY --from=builder /wheels /wheels
RUN pip install --no-index --no-cache-dir /wheels/* && rm -rf /wheels

COPY --chown=asrt:asrt . .
RUN mkdir -p /app/storage/uploads && chown -R asrt:asrt /app/storage

USER asrt

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/v1/health || exit 1

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --no-access-log"]
