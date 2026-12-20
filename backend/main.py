from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import sqlite3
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
from backend.core.logging_utils import install_log_redaction  # noqa: E402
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
    Base.metadata.create_all(bind=get_engine())
    from backend.core.database import ensure_schema_migrations

    ensure_schema_migrations(get_engine())
    with get_session_local()() as db:
        ensure_admin(db)
    await init_scheduler(sync_on_startup=False)

    # Pre-export session strings from .session files to avoid SQLite locks during task execution
    _pre_export_session_strings()

    async def _post_startup() -> None:
        try:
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


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    if isinstance(exc.__cause__, _RequestTooLargeError) or isinstance(
        exc.__context__, _RequestTooLargeError
    ):
        raise _RequestTooLargeError()
    return JSONResponse(
        status_code=422,
        content={"detail": exc.errors()},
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

app.add_middleware(GZipMiddleware, minimum_size=500)



app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
                    content_length = int(v.decode("ascii", errors="ignore").strip())
                except ValueError:
                    content_length = None
            elif kl == b"x-forwarded-proto":
                forwarded_proto = v.decode("ascii", errors="ignore").split(",")[0].strip().lower()

        req_id = incoming_req_id or uuid.uuid4().hex[:12]
        scope.setdefault("state", {})["request_id"] = req_id
        req_id_bytes = req_id.encode("ascii")

        trust_proxy = os.getenv("APP_TRUST_PROXY_HEADERS", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        is_https = (scope.get("scheme") == "https") or (
            trust_proxy and forwarded_proto == "https"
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
            nonlocal response_started
            if too_large:
                return
            if message["type"] == "http.response.start":
                response_started = True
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
    cleaned_path = full_path.lstrip("/")
    if cleaned_path == "api" or cleaned_path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=status.HTTP_404_NOT_FOUND)

    # 检查是否是静态文件请求（严格防御路径穿越）
    if web_dir.exists():
        try:
            resolved_web = web_dir.resolve()
            file_path = (web_dir / full_path).resolve()
            if file_path.is_relative_to(resolved_web) and file_path.is_file():
                resp = FileResponse(file_path)
                if file_path.name in ("sw.js", "registerSW.js", "index.html"):
                    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                elif "assets" in file_path.relative_to(resolved_web).parts:
                    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                return resp

            html_path = (web_dir / f"{full_path}.html").resolve()
            if html_path.is_relative_to(resolved_web) and html_path.is_file():
                return FileResponse(html_path)

            index_path = resolved_web / "index.html"
            if index_path.exists() and index_path.is_file():
                resp = FileResponse(index_path)
                resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                return resp
        except Exception:
            pass

    # 如果 index.html 也不存在，开发模式下重定向到前端开发服务器，生产环境返回 404
    if os.getenv("FRONTEND_DEV_SERVER_URL"):
        normalized_path = full_path if full_path.startswith("/") else f"/{full_path}"
        if not normalized_path:
            normalized_path = "/"

        parsed_frontend = urlsplit(frontend_dev_url)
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
