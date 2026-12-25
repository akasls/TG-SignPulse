from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import text

# Monkeypatch sqlite3.connect to increase default timeout
_original_sqlite3_connect = sqlite3.connect


def _patched_sqlite3_connect(*args, **kwargs):
    # Force timeout to be at least 10 seconds, even if Pyrogram sets it to 1
    if "timeout" in kwargs:
        if kwargs["timeout"] < 10:
            kwargs["timeout"] = 10
    else:
        kwargs["timeout"] = 30
    return _original_sqlite3_connect(*args, **kwargs)


sqlite3.connect = _patched_sqlite3_connect

from backend.api import router as api_router  # noqa: E402
from backend.core.config import get_settings  # noqa: E402
from backend.core.database import (  # noqa: E402
    Base,
    get_engine,
    get_session_local,
    init_engine,
)
from backend.core.logging_utils import install_log_redaction, redact_sensitive_text  # noqa: E402
from backend.core.rate_limit import _is_trusted_proxy_peer  # noqa: E402
from backend.scheduler import (  # noqa: E402
    init_scheduler,
    shutdown_scheduler,
    sync_jobs,
)
from backend.services.users import ensure_admin  # noqa: E402
from backend.utils.paths import ensure_data_dirs  # noqa: E402
from tg_signer import __version__ as APP_VERSION  # noqa: E402
from tg_signer.async_utils import create_logged_task  # noqa: E402


# Silence /health check logs
class HealthCheckFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return (
            "/health" not in msg
            and "/healthz" not in msg
            and "/readyz" not in msg
        )


logging.getLogger("uvicorn.access").addFilter(HealthCheckFilter())
install_log_redaction()

settings = get_settings()
_error_logger = logging.getLogger("backend.errors")
_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,64}$")


@contextlib.asynccontextmanager
async def lifespan(app_instance: FastAPI):
    ensure_data_dirs(settings)
    init_engine()
    import backend.models  # noqa: F401
    Base.metadata.create_all(bind=get_engine())
    from backend.core.database import ensure_schema_migrations

    ensure_schema_migrations(get_engine())
    with get_session_local()() as db:
        ensure_admin(db)
    await init_scheduler(sync_on_startup=False)

    async def _post_startup() -> None:
        try:
            # Pre-export session strings off the startup critical path
            await asyncio.to_thread(_pre_export_session_strings)
            await sync_jobs()
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().restart_from_tasks()
            from backend.services.telegram_control_bot import get_control_bot_service

            await get_control_bot_service().sync_from_settings()
        except Exception as exc:
            logging.getLogger("backend.startup").error(
                f"Delayed scheduler sync failed: {exc}"
            )
        finally:
            app_instance.state.ready = True

    app_instance.state.startup_task = create_logged_task(
        _post_startup(),
        logger=logging.getLogger("backend.startup"),
        description="backend delayed startup sync",
    )
    try:
        yield
    finally:
        startup_task = getattr(app_instance.state, "startup_task", None)
        if startup_task is not None and not startup_task.done():
            startup_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await startup_task
        shutdown_scheduler()
        try:
            from backend.services.workflows import get_workflow_service

            await get_workflow_service().shutdown()
        except Exception:
            pass
        try:
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().stop()
        except Exception:
            pass
        try:
            from backend.services.telegram_control_bot import get_control_bot_service

            await get_control_bot_service().stop()
        except Exception:
            pass
        try:
            from backend.services.web_chat import get_web_chat_service

            await get_web_chat_service().shutdown()
        except Exception:
            pass
        try:
            from backend.services.telegram import get_telegram_service

            await get_telegram_service().reap_expired_login_sessions(ttl_seconds=0)
        except Exception:
            pass
        try:
            from backend.services.push_notifications import close_http_client

            await close_http_client()
        except Exception:
            pass
        try:
            from backend.services.captcha_solver import (
                close_http_client as close_captcha_http_client,
            )

            await close_captcha_http_client()
        except Exception:
            pass
        try:
            from tg_signer.core import close_all_clients

            await close_all_clients()
        except Exception:
            pass
        try:
            from backend.services.workflow_modules.webapp_browser import (
                close_shared_browser_pool,
            )

            await close_shared_browser_pool()
        except Exception:
            pass
        from backend.utils.memory import trim_memory

        trim_memory()


app = FastAPI(
    title=settings.app_name,
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.state.ready = False


_SENSITIVE_VALIDATION_KEYS = frozenset(
    {
        "password",
        "old_password",
        "new_password",
        "totp_code",
        "totp_secret",
        "emergency_key",
        "token",
        "access_token",
        "api_key",
        "secret",
        "webhook_secret",
        "session_string",
        "proxy",
        "authorization",
        "cookie",
    }
)


def _sanitize_validation_errors(errors: list) -> list[dict]:
    """Strip sensitive inputs and non-serializable context from 422 validation errors."""
    sanitized: list[dict] = []
    for err in errors[:50]:
        if not isinstance(err, dict):
            continue
        loc = err.get("loc") or ()
        loc_lower = {str(part).lower() for part in loc}
        item: dict = {
            "type": str(err.get("type") or "value_error"),
            "loc": list(loc),
            "msg": redact_sensitive_text(str(err.get("msg") or "Invalid input"))[:300],
        }
        if "input" in err and not (loc_lower & _SENSITIVE_VALIDATION_KEYS):
            raw_in = err["input"]
            if isinstance(raw_in, (int, float, bool)) or raw_in is None:
                item["input"] = raw_in
            elif isinstance(raw_in, str):
                item["input"] = redact_sensitive_text(raw_in)[:120]
        ctx = err.get("ctx")
        if isinstance(ctx, dict):
            safe_ctx = {}
            for ck, cv in ctx.items():
                if isinstance(cv, (int, float, bool)) or cv is None:
                    safe_ctx[str(ck)] = cv
                elif isinstance(cv, str):
                    safe_ctx[str(ck)] = redact_sensitive_text(cv)[:160]
            if safe_ctx:
                item["ctx"] = safe_ctx
        sanitized.append(item)
    return sanitized


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    if isinstance(exc.__cause__, _RequestTooLargeError) or isinstance(
        exc.__context__, _RequestTooLargeError
    ):
        raise _RequestTooLargeError()
    return JSONResponse(
        status_code=422,
        content={"detail": _sanitize_validation_errors(list(exc.errors()))},
    )


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, _RequestTooLargeError):
        raise exc
    req_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
    _error_logger.exception(
        "Unhandled server error [req=%s] %s %s: %s",
        req_id,
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


class _SelectiveGZipMiddleware:
    """GZip compression middleware that strictly bypasses SSE and streaming responses."""

    _EXCLUDED_CONTENT_TYPES = frozenset(
        {
            "text/event-stream",
            "application/gzip",
            "application/x-gzip",
            "application/zip",
            "application/octet-stream",
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "image/avif",
            "font/woff",
            "font/woff2",
        }
    )

    def __init__(self, asgi_app, minimum_size: int = 500, compresslevel: int = 6):
        self.app = asgi_app
        try:
            self._gzip = GZipMiddleware(
                asgi_app,
                minimum_size=minimum_size,
                compresslevel=compresslevel,
                exclude_content_types=tuple(self._EXCLUDED_CONTENT_TYPES),
            )
        except TypeError:
            self._gzip = GZipMiddleware(
                asgi_app,
                minimum_size=minimum_size,
                compresslevel=compresslevel,
            )

    @staticmethod
    def _should_bypass_request(scope) -> bool:
        path = (scope.get("path") or "").lower()
        if (
            path == "/api/events"
            or path.startswith("/api/events/")
            or path.endswith("/stream")
            or path.endswith("/sse")
        ):
            return True
        for k, v in scope.get("headers") or ():
            if k.lower() == b"accept" and b"text/event-stream" in v.lower():
                return True
        return False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self._should_bypass_request(scope):
            await self.app(scope, receive, send)
            return
        await self._gzip(scope, receive, send)


app.add_middleware(_SelectiveGZipMiddleware, minimum_size=500, compresslevel=6)

_cors_origins = settings.cors_allow_origins
_cors_has_wildcard = any(origin == "*" for origin in _cors_origins)
if _cors_has_wildcard:
    logging.getLogger("backend.security").warning(
        "Wildcard CORS origin '*' detected; disabling allow_credentials for safety"
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=not _cors_has_wildcard,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "X-Request-ID",
        "Mcp-Session-Id",
        "Accept",
        "Origin",
    ],
    expose_headers=[
        "X-Request-ID",
        "Mcp-Session-Id",
        "Content-Disposition",
        "Retry-After",
    ],
)


class _RequestTooLargeError(Exception):
    """Internal sentinel raised when a streamed HTTP request exceeds the body cap."""


class _SecurityHeadersMiddleware:
    """Zero-overhead pure ASGI middleware for security headers, HSTS, request IDs, and body cap."""

    _MAX_REQUEST_BODY_BYTES = 4 * 1024 * 1024  # 4 MiB global anti-OOM ceiling
    _HSTS_HEADER = (b"strict-transport-security", b"max-age=31536000; includeSubDomains")

    _EXTRA_HEADERS = (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"same-origin"),
        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
        (b"cross-origin-opener-policy", b"same-origin"),
        (
            b"content-security-policy",
            b"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            b"img-src 'self' data: blob:; font-src 'self' data:; "
            b"connect-src 'self' ws: wss:; worker-src 'self'; "
            b"frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'",
        ),
    )

    def __init__(self, asgi_app):
        self.app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path_str = scope.get("path") or ""
        is_api = path_str.startswith("/api/") or path_str == "/mcp"
        incoming_req_id = ""
        content_length: int | None = None
        invalid_content_length = False
        forwarded_proto = ""
        for k, v in scope.get("headers") or ():
            kl = k.lower()
            if kl == b"x-request-id":
                try:
                    candidate = v.decode("ascii", errors="ignore").strip()
                    if _SAFE_REQ_ID_RE.match(candidate):
                        incoming_req_id = candidate
                except Exception:
                    pass
            elif kl == b"content-length":
                try:
                    parsed_len = int(v.decode("ascii", errors="ignore").strip())
                    if parsed_len < 0 or (
                        content_length is not None and content_length != parsed_len
                    ):
                        invalid_content_length = True
                    else:
                        content_length = parsed_len
                except ValueError:
                    invalid_content_length = True
            elif kl == b"x-forwarded-proto":
                forwarded_proto = v.decode("ascii", errors="ignore").split(",")[0].strip().lower()

        req_id = incoming_req_id or uuid.uuid4().hex[:12]
        scope.setdefault("state", {})["request_id"] = req_id
        req_id_bytes = req_id.encode("ascii")
        method_str = str(scope.get("method") or "GET")
        start_mono = time.monotonic()
        response_status_code = 0

        client_info = scope.get("client")
        peer_host = str(client_info[0]) if isinstance(client_info, (tuple, list)) and client_info else ""
        is_https = (scope.get("scheme") == "https") or (
            forwarded_proto == "https" and _is_trusted_proxy_peer(peer_host)
        )

        async def _send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                existing_keys = {k.lower() for k, _ in headers}
                for key, val in self._EXTRA_HEADERS:
                    if key not in existing_keys:
                        headers.append((key, val))
                if is_https and b"strict-transport-security" not in existing_keys:
                    headers.append(self._HSTS_HEADER)
                if b"x-request-id" not in existing_keys:
                    headers.append((b"x-request-id", req_id_bytes))
                if is_api and b"cache-control" not in existing_keys:
                    headers.append((b"cache-control", b"no-store, private"))
                message = {**message, "headers": headers}
            await send(message)

        if invalid_content_length:
            resp = JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": "Invalid Content-Length header", "request_id": req_id},
            )
            await resp(scope, receive, _send_with_headers)
            return

        if content_length is not None and content_length > self._MAX_REQUEST_BODY_BYTES:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Request body too large (max 4 MiB)", "request_id": req_id},
            )
            await resp(scope, receive, _send_with_headers)
            return

        received_bytes = 0
        response_started = False
        too_large = False

        async def _tracking_send(message):
            nonlocal response_started, response_status_code
            if too_large:
                return
            if message["type"] == "http.response.start":
                response_started = True
                response_status_code = int(message.get("status") or 0)
            await _send_with_headers(message)

        async def _bounded_receive():
            nonlocal received_bytes, too_large
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body") or b""
                received_bytes += len(chunk)
                if received_bytes > self._MAX_REQUEST_BODY_BYTES:
                    too_large = True
                    raise _RequestTooLargeError()
            return message

        try:
            await self.app(scope, _bounded_receive, _tracking_send)
        except _RequestTooLargeError:
            pass
        if too_large and not response_started:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Request body too large (max 4 MiB)", "request_id": req_id},
            )
            await resp(scope, receive, _send_with_headers)
        elif (
            response_started
            and response_status_code != 101
            and not path_str.startswith("/api/events")
        ):
            try:
                threshold_ms = float(os.getenv("APP_SLOW_REQUEST_MS", "2500") or "2500")
            except ValueError:
                threshold_ms = 2500.0
            elapsed_ms = (time.monotonic() - start_mono) * 1000.0
            if threshold_ms >= 0 and elapsed_ms >= threshold_ms:
                logging.getLogger("backend.perf").warning(
                    "Slow request %s %s -> %s in %.1fms [req_id=%s]",
                    method_str,
                    path_str,
                    response_status_code,
                    elapsed_ms,
                    req_id,
                )


app.add_middleware(_SecurityHeadersMiddleware)

# API 路由必须在静态文件挂载之前注册，并使用 /api 前缀
app.include_router(api_router, prefix="/api")

# Native MCP Streamable HTTP 端点 (/mcp)，供 Claude / Cursor / Windsurf / Antigravity 等 AI 客户端直连
from backend.api.routes.agent import mcp_router as _mcp_router  # noqa: E402

app.include_router(_mcp_router, tags=["mcp"])


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/healthz")
def health_checkz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def ready_check(response: Response) -> dict[str, str]:
    from backend import scheduler as scheduler_mod

    db_ok = False
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False

    sched = scheduler_mod.scheduler
    sched_running = bool(sched and getattr(sched, "running", False))

    if app.state.ready and db_ok and sched_running:
        return {
            "status": "ready",
            "db": "ok",
            "scheduler": "running",
            "version": APP_VERSION,
        }
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "starting" if not app.state.ready else "degraded",
        "db": "ok" if db_ok else "error",
        "scheduler": "running" if sched_running else "stopped",
        "version": APP_VERSION,
    }


# 静态前端托管（Mode A: 单容器，FastAPI 提供静态文件）
web_dir = Path("/web")
if not web_dir.exists():
    local_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if local_dist.exists():
        web_dir = local_dist

frontend_dev_url = os.getenv("FRONTEND_DEV_SERVER_URL", "http://127.0.0.1:3000")


# Catch-all 路由：处理所有前端路由，返回 index.html
@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    """
    SPA fallback: 对于所有非 API 路由，返回 index.html
    这样刷新页面时不会 404
    """
    if "\x00" in full_path or "\\" in full_path:
        return Response(content="Not Found", status_code=status.HTTP_404_NOT_FOUND)
    cleaned_path = full_path.lstrip("/")
    if cleaned_path == "api" or cleaned_path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=status.HTTP_404_NOT_FOUND)
    if any(seg == ".." for seg in cleaned_path.split("/")):
        return Response(content="Not Found", status_code=status.HTTP_404_NOT_FOUND)

    # 检查是否是静态文件请求（严格防御路径穿越）
    if web_dir.exists():
        try:
            resolved_web = web_dir.resolve()
            file_path = (resolved_web / cleaned_path).resolve()
            if file_path.is_relative_to(resolved_web) and file_path.is_file():
                resp = FileResponse(file_path)
                rel_parts = file_path.relative_to(resolved_web).parts
                if file_path.name in ("sw.js", "registerSW.js", "index.html") or file_path.suffix.lower() == ".html":
                    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                elif rel_parts and rel_parts[0] == "assets":
                    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                return resp

            if cleaned_path:
                html_path = (resolved_web / f"{cleaned_path}.html").resolve()
                if html_path.is_relative_to(resolved_web) and html_path.is_file():
                    resp = FileResponse(html_path)
                    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                    return resp

            index_path = resolved_web / "index.html"
            if index_path.exists() and index_path.is_file():
                resp = FileResponse(index_path)
                resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                return resp
        except Exception:
            pass

    # 如果 index.html 也不存在，开发模式下重定向到前端开发服务器，生产环境返回 404
    dev_server = (os.getenv("FRONTEND_DEV_SERVER_URL") or "").strip()
    if dev_server:
        normalized_path = "/" + cleaned_path.lstrip("/\\")
        parsed_frontend = urlsplit(dev_server)
        if parsed_frontend.scheme in ("http", "https") and parsed_frontend.netloc:
            redirect_target = urlunsplit(
                (
                    parsed_frontend.scheme,
                    parsed_frontend.netloc,
                    normalized_path,
                    "",
                    "",
                )
            )
            return RedirectResponse(url=redirect_target, status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    return Response(content="Not Found", status_code=status.HTTP_404_NOT_FOUND)


def _pre_export_session_strings() -> None:
    """Export session strings from all .session files at startup to enable in-memory mode."""
    from backend.utils.tg_session import (
        get_session_mode,
        load_session_string_file,
    )

    session_dir = settings.resolve_session_dir()
    logger = logging.getLogger("backend.startup")

    # Clean up any stray "*" directories (legacy bug from update_task wildcard handling)
    try:
        signs_dir = settings.resolve_workdir() / "signs"
        wildcard_dir = signs_dir / "*"
        if wildcard_dir.exists() and wildcard_dir.is_dir():
            import shutil
            shutil.rmtree(wildcard_dir)
            logger.info("Cleaned up stray '*' task directory")
    except Exception as exc:
        logger.warning(f"Failed to clean wildcard dir: {exc}")

    # Only needed in file mode - string mode already has session strings
    if get_session_mode() == "string":
        return

    # Export for all accounts that have .session files
    exported = 0
    for session_file in session_dir.glob("*.session"):
        account_name = session_file.stem
        # load_session_string_file will auto-export if .session_string doesn't exist
        result = load_session_string_file(session_dir, account_name)
        if result:
            exported += 1

    if exported:
        logger.info(f"Pre-exported {exported} session strings for in-memory task execution")
