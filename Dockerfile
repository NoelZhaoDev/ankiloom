# Stage 1: Build static React + Tailwind v4 frontend
FROM node:22-slim AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Minimal Python 3.13 runtime with uv + ffmpeg
FROM python:3.13-slim AS runtime

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

WORKDIR /app

# Install production Python dependencies cleanly into /app/.venv
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

# Copy pre-built static frontend, built-in demo dictionaries & config template
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist
COPY assets ./assets
COPY config.template.yaml ./config.template.yaml

RUN mkdir -p /app/data/dicts /app/data/exports /app/data/snapshots /app/data/tts_cache /app/data/media

ENV ANKILOOM_HOST=0.0.0.0 \
    ANKILOOM_PORT=8766 \
    PYTHONUNBUFFERED=1

EXPOSE 8766

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD /app/.venv/bin/python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/api/health', timeout=3)" || exit 1

CMD ["uv", "run", "--no-sync", "ankiloom", "serve"]
