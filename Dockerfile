# ==========================================
# Stage 1: Build Frontend (Vue 3 + Vite)
# ==========================================
FROM node:22-alpine AS frontend-builder

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# ==========================================
# Stage 2: Build Python Wheels (with TgCrypto C speedup)
# ==========================================
FROM python:3.12-slim-bookworm AS backend-builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY backend/ ./backend/
COPY tg_signer/ ./tg_signer/
COPY tools/ ./tools/

ARG INSTALL_BROWSER=false

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip wheel \
    && if [ "$INSTALL_BROWSER" = "true" ]; then \
         /opt/venv/bin/pip install --no-cache-dir ".[speedup,browser]"; \
       else \
         /opt/venv/bin/pip install --no-cache-dir ".[speedup]"; \
       fi

# ==========================================
# Stage 3: Minimal Production Runtime (Non-Root, Graceful SIGTERM)
# ==========================================
FROM python:3.12-slim-bookworm

ARG INSTALL_BROWSER=false

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    APP_DATA_DIR=/data \
    TZ=Asia/Shanghai \
    PORT=8080

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid 1000 --shell /usr/sbin/nologin --create-home appuser \
    && mkdir -p /data /web /ms-playwright \
    && chown -R appuser:appuser /app /data /web /ms-playwright

COPY --from=backend-builder --chown=appuser:appuser /opt/venv /opt/venv
RUN if [ "$INSTALL_BROWSER" = "true" ]; then \
      /opt/venv/bin/playwright install --with-deps chromium \
      && chown -R appuser:appuser /ms-playwright; \
    fi
COPY --chown=appuser:appuser backend/ ./backend/
COPY --chown=appuser:appuser tg_signer/ ./tg_signer/
COPY --chown=appuser:appuser tools/ ./tools/
COPY --from=frontend-builder --chown=appuser:appuser /app/frontend/dist /web

USER appuser

EXPOSE 8080

VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8080\")}/readyz').read()"

# Use exec so uvicorn becomes PID 1 and handles SIGTERM gracefully (flushing scheduler & Telegram clients)
CMD ["sh", "-c", "PROXY_FLAG=''; case \"${APP_TRUST_PROXY_HEADERS:-false}\" in 1|true|TRUE|yes|YES) PROXY_FLAG='--proxy-headers';; esac; exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080} ${PROXY_FLAG}"]
