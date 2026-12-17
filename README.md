<h1 align="center">TG-SignPulse</h1>

<p align="center">
  Lightweight, security-first, low-RAM Telegram automation workflow studio & Web console built with Vue 3 and FastAPI.
</p>

<p align="center">
  <a href="README_ZH.md">中文文档</a> ·
  <a href="#key-features">Features</a> ·
  <a href="#quick-start-docker-compose">Quick Start</a> ·
  <a href="#environment-variables">Environment</a> ·
  <a href="#security--low-ram-design">Security</a>
</p>

---

## Key Features

- **Dark-Glow Visual Workflow Canvas**: Full-bleed dot-grid workflow studio on desktop and adaptive vertical flow editor on mobile, supporting scheduled daily runs, random time windows, fixed intervals (5–1440 min with quiet hours), multi-slot daily times (`08:00, 12:30, 21:00`), real-time keyword monitoring, and signed inbound webhooks, complete with undo/redo, unsaved-change guards, and a collapsible live execution log drawer.
- **Rich Automation Steps**: Send messages, click inline/reply buttons, auto-verify group joins (button/PM/math/AI vision), True/False dual-branch conditions, multi-target chaining (`switch_target`), outbound Webhook HTTP requests, regex extraction & variable templates, AI summaries, and push notifications.
- **AI Natural-Language Flow Generation**: Click **AI** on the canvas toolbar to describe your automation in plain language and generate nodes & edges directly (falls back to local smart parsing if no AI API key is configured), then run live debug trials right from the canvas.
- **Multi-Account & Custom Variables**: QR/SMS/Session String import login (**Session String export is permanently disabled**), account group tags (`@tag:group`), per-account proxies with health checks, per-account KV variables (`{var.key}`), circuit-breaker auto-pause, and fatal auth-revocation early abort.
- **Multi-Channel Push & Optional Control Bot**: Fan-out notifications across Telegram Bot, Bark, and 7 native Webhook presets (Custom JSON, ServerChan, PushPlus, ntfy, WeCom, Feishu, DingTalk) with alert cooldown deduplication, plus an opt-in Telegram Control Bot (`0` RAM when disabled).
- **AI Agent Open REST API & Native MCP Server**: Issue scoped API keys (`tgsp_...` with `read`, `control`, or `write` permissions and expiry) in **Settings → AI Agent API / MCP** with built-in invocation audit logging. Connect Claude Desktop, Cursor, OpenClaw, or custom agents via Streamable HTTP MCP (`/mcp`, 18 scoped tools including `validate_workflow` & `dry_run_workflow` + 4 resources), local stdio bridge (`python -m backend.mcp_stdio`), or the OpenAPI 3.1 REST API (`/api/agent/*`, `/api/agent/openapi.json`). All agent responses scrub credentials and never expose Telegram sessions.
- **Encrypted Snapshots, Rolling SQLite Backups & Audit Logs**: One-click encrypted local config snapshots & rollback, automated daily SQLite hot backups (7-day rolling retention), secret-scrubbed manual JSON exports, execution logs & points ledger CSV export, TOTP one-time recovery codes, multi-device session revocation, and login audit trail.

---

## Quick Start (Docker Compose)

```bash
git clone https://github.com/akasls/TG-SignPulse.git
cd TG-SignPulse
cp .env.example .env
# Adjust PORT / CORS / security env vars in .env if needed
docker compose up -d
```

Open `http://<your-server-ip>:8080`:
- On first boot, an admin account is initialized with a `0600` bootstrap password file `.admin_bootstrap_password` (or `ADMIN_PASSWORD` if provided).
- Immediately update your password in **Settings → Account & Security** (which automatically deletes the bootstrap password file) and enable **TOTP 2FA**.

### Local Development

```bash
# Backend
pip install -e ".[speedup]"
uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload

# Frontend
cd frontend
npm ci
npm test        # Vitest unit tests
npm run build   # Typecheck + production bundle

# Backend tests
pytest tests -q
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8080` | HTTP listen port |
| `TZ` | `Asia/Shanghai` | Timezone for schedules and logs |
| `APP_DATA_DIR` | `/data` | Persistent data directory (SQLite, sessions, workflows, logs) |
| `APP_SECRET_KEY` | auto-generated | Master key for JWT signing & at-rest Fernet encryption (persisted with `0600` perms if empty) |
| `APP_CORS_ALLOW_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Allowed CORS origins (comma-separated) |
| `APP_TRUST_PROXY_HEADERS` | `false` | Set `true` behind Nginx/Caddy/Cloudflare reverse proxies |
| `APP_BLOCK_PRIVATE_WEBHOOKS` | `false` | Set `true` to block loopback/RFC1918 targets in outbound hooks |
| `APP_EMERGENCY_RESET_KEY` | empty | Optional emergency key for API TOTP reset (CLI-only when empty) |

---

## Security & Low-RAM Design

- **Defense-in-Depth**:
  - **Zero Credential Export & At-Rest Encryption**: Account Session String export is permanently blocked (`403`), exported config JSON and Agent API/MCP outputs scrub all secrets, and `.session_string`, AI API keys, Telegram API hashes, notification secrets, and local rollback snapshots are transparently Fernet-encrypted at rest with `0600` permissions.
  - **Minimal Attack Surface**: All retired WebChat messaging/media endpoints return `410 Gone`; only read-only chat picker lookups remain for workflow target selection.
  - **Hardened Web Stack**: Strict `Content-Security-Policy` (`form-action 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `COOP`, `X-Request-ID` request tracing, sanitized global 500 error responses, API `Cache-Control: no-store, private`, automatic log & traceback secret redaction (`Bearer`, `tgsp_` keys, Bot tokens, OpenAI keys, proxy passwords), brute-force rate limiting across login/password/2FA/Webhook/Agent API/MCP endpoints, header-only setup-time TOTP QR auth with one-time recovery codes, per-session & global JWT revocation, bootstrap password auto-destruction on password change, SSRF/ReDoS/path-traversal & import size guards, real DB+scheduler `/readyz` readiness probes, and non-root `appuser` Docker execution.
- **VPS-Friendly Footprint**: SQLite WAL with `8 MB` per-connection cache cap (`cache_size=-8000`), indexed run history, event-driven SSE log streaming (zero idle DB polling), `mtime`-cached file reads, GZip compression, chunk-split Vue bundles, and a 3-second frontend read micro-cache (`mem_limit: 512m`).

---

## Credits & License

- Telegram MTProto integration originally inspired by [tg-signer](https://github.com/amchii/tg-signer).
- Licensed under [BSD-3-Clause](LICENSE). Intended for personal, compliant workflow automation and learning.
