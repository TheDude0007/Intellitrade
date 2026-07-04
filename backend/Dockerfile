FROM python:3.13-slim AS base

WORKDIR /app

# System deps — libpq for asyncpg, curl for health probing
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libpq-dev curl && rm -rf /var/lib/apt/lists/*

# ── Dependency layer (cached unless requirements.txt changes) ─────────────────
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── Application layer ─────────────────────────────────────────────────────────
COPY . .

# Make ML model directory (Fly volume mount point)
RUN mkdir -p ml/models

ENV PYTHONUNBUFFERED=1

EXPOSE 8000

# Fly.io checks /health — uvicorn runs a single worker since we use asyncio
# (multi-worker would duplicate background tasks: scanner, alert engine, causal)
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "1", \
     "--log-level", "info"]
