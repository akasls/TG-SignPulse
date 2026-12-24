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

ARG INSTALL_BROWSER=false
ARG INSTALL_SCRIPT_DEPS=false

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY backend/ ./backend/
COPY tg_signer/ ./tg_signer/
COPY tools/ ./tools/

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip wheel \
    && EXTRAS="speedup" \
    && if [ "$INSTALL_BROWSER" = "true" ]; then EXTRAS="${EXTRAS},browser"; fi \
    && if [ "$INSTALL_SCRIPT_DEPS" = "true" ]; then EXTRAS="${EXTRAS},scripts"; fi \
    && /opt/venv/bin/pip install --no-cache-dir ".[${EXTRAS}]"

# ==========================================
# Stage 3: Minimal Production Runtime (Non-Root, Graceful SIGTERM)
# ==========================================
FROM python:3.12-slim-bookworm

ARG INSTALL_BROWSER=false
ARG INSTALL_SCRIPT_DEPS=false

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers \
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
    && mkdir -p /data /web \
    && chown -R appuser:appuser /app /data /web

COPY --from=backend-builder --chown=appuser:appuser /opt/venv /opt/venv
RUN if [ "$INSTALL_BROWSER" = "true" ] || [ "$INSTALL_SCRIPT_DEPS" = "true" ]; then \
      apt-get update \
      && if [ "$INSTALL_SCRIPT_DEPS" = "true" ]; then apt-get install -y --no-install-recommends nodejs libgomp1; fi \
      && if [ "$INSTALL_BROWSER" = "true" ]; then \
           apt-get install -y --no-install-recommends libatomic1 \
           && mkdir -p /opt/pw-browsers \
           && /opt/venv/bin/playwright install --with-deps chromium \
           && CHROME_BIN=$(find /opt/pw-browsers -type f \( -name chrome -o -name headless_shell \) | head -n 1) \
           && if [ -n "$CHROME_BIN" ]; then \
                ln -sf "$CHROME_BIN" /usr/local/bin/chromium \
                && ln -sf "$CHROME_BIN" /usr/local/bin/google-chrome; \
              fi \
           && chown -R appuser:appuser /opt/pw-browsers; \
         fi \
      && rm -rf /var/lib/apt/lists/*; \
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
CMD ["sh", "-c", "PROXY_ARGS=''; case \"${APP_TRUST_PROXY_HEADERS:-false}\" in 1|true|TRUE|yes|YES) F_IPS=\"${FORWARDED_ALLOW_IPS:-127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16}\"; PROXY_ARGS=\"--proxy-headers --forwarded-allow-ips=${F_IPS}\";; esac; exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8080} ${PROXY_ARGS}"]
