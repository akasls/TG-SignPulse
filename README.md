<h1 align="center">TG-SignPulse</h1>

<p align="center">
  Lightweight, low-RAM Telegram automation workflow studio & Web console built with Vue 3 and FastAPI.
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

- **Visual Workflow Canvas**: Supports scheduled daily runs, random time windows, fixed intervals (5–1440 min with quiet hours), multi-slot daily times (`08:00, 12:30, 21:00`), real-time keyword monitoring, and signed inbound webhooks.
- **Rich Automation Steps**: Send messages, click inline/reply buttons, auto-verify group joins (button/PM/math/AI vision), True/False dual-branch conditions, multi-target chaining (`switch_target`), outbound HTTP requests, regex extraction & variable templates, and AI summaries/replies.
- **AI Natural-Language Authoring & Safety Tools**: Generate or edit workflows from plain language, browse built-in templates & reusable macros, run pre-flight health validation, simulate workflows via Dry-Run, and auto-diagnose failures.
- **Multi-Account & Custom Variables**: QR/SMS/Session String login, account group tags (`@tag:group`), per-account proxies with connectivity matrix, per-account KV variables (`{var.key}`), circuit-breaker auto-pause, and fatal auth-revocation early abort.
- **Lightweight WebChat**: Single-slot low-RAM Telegram web client with configurable fetch limits & idle auto-release, folders/archive, forum topics, search/pin/forward/edit/delete/mark-read, and one-click "Create Monitor from Message" & "Copy Chat ID" handoffs.
- **Multi-Channel Push & Optional Control Bot**: Fan-out notifications across Telegram Bot, Bark, and 7 native Webhook presets (Custom JSON, ServerChan, PushPlus, ntfy, WeCom, Feishu, DingTalk) with alert cooldown deduplication, plus an opt-in Telegram Control Bot (`0` RAM when disabled).

---

## Quick Start (Docker Compose)

```bash
git clone https://github.com/akasls/TG-SignPulse.git
cd TG-SignPulse
cp .env.example .env
# Adjust PORT / CORS / security env vars in .env if needed
docker compose up -d
```

Open `http://<your-server-ip>:8080`, change the default admin password immediately, and enable **TOTP 2FA**.

### Local Development

```bash
# Backend
pip install -e ".[speedup]"
uvicorn backend.main:app --host 127.0.0.1 --port 8080 --reload

# Frontend
cd frontend
npm ci
npm run build
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8080` | HTTP listen port |
| `TZ` | `Asia/Shanghai` | Timezone for schedules and logs |
| `APP_DATA_DIR` | `/data` | Persistent data directory (SQLite, sessions, workflows, logs) |
| `APP_SECRET_KEY` | auto-generated | JWT signing key (auto-persisted with `0600` perms if empty) |
| `APP_CORS_ALLOW_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Allowed CORS origins (comma-separated) |
| `APP_TRUST_PROXY_HEADERS` | `false` | Set `true` behind Nginx/Caddy/Cloudflare reverse proxies |
| `APP_BLOCK_PRIVATE_WEBHOOKS` | `false` | Set `true` to block loopback/RFC1918 targets in outbound hooks |
| `APP_EMERGENCY_RESET_KEY` | empty | Optional emergency key for API TOTP reset (CLI-only when empty) |

---

## Security & Low-RAM Design

- **Defense-in-Depth**: Authenticated API & WebSocket endpoints, login & webhook brute-force rate limiting, password-fingerprint JWT revocation, SSRF defense (cloud metadata & obfuscated IPs), ReDoS regex guard, path traversal protection, and non-root Docker runtime with graceful `SIGTERM` handling.
- **VPS-Friendly Footprint**: SQLite WAL with indexed run history & checkpointing, `mtime`-based workflow/history caching, async chunk-split frontend bundles, and idle-evicted WebChat sessions (`mem_limit: 512m`).

---

## Credits & License

- Telegram MTProto integration originally inspired by [tg-signer](https://github.com/amchii/tg-signer).
- Licensed under [BSD-3-Clause](LICENSE). Intended for personal, compliant workflow automation and learning.
