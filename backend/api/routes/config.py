"""Configuration API routes."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.core.auth import get_current_user
from backend.core.logging_utils import redact_sensitive_text
from backend.models.user import User
from backend.services.config import get_config_service
from backend.utils.storage import is_writable_dir

router = APIRouter()
logger = logging.getLogger("backend.config.routes")
_PROCESS_START_MONOTONIC = time.monotonic()
_DETECT_CHAT_ID_MAX_BYTES = 256 * 1024
_TG_BOT_TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$")


def _hit_probe_rate_limit(
    http_request: Optional[Request], scope: str, detail: str
) -> None:
    if http_request is None:
        return
    from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter

    get_rate_limiter().hit(
        scope=scope,
        key=compose_rate_limit_key(http_request),
        max_attempts=15,
        window_seconds=60,
        block_seconds=120,
        detail=detail,
    )


def _clear_sign_task_cache() -> None:
    try:
        from backend.services.sign_tasks import get_sign_task_service

        get_sign_task_service()._tasks_cache = None
    except Exception:
        # Best-effort cache invalidation; import should still succeed.
        pass


class ExportTaskResponse(BaseModel):
    task_name: str
    task_type: str
    config_json: str


class ImportTaskRequest(BaseModel):
    config_json: str = Field(..., min_length=2, max_length=262_144)
    task_name: Optional[str] = Field(default=None, max_length=128)
    account_name: Optional[str] = Field(default=None, max_length=128)


class ImportTaskResponse(BaseModel):
    success: bool
    task_name: str
    message: str


class ImportAllRequest(BaseModel):
    config_json: str = Field(..., min_length=2, max_length=2_097_152)
    overwrite: bool = False


class ImportAllResponse(BaseModel):
    signs_imported: int
    signs_skipped: int
    monitors_imported: int
    monitors_skipped: int
    workflows_imported: int = 0
    workflows_skipped: int = 0
    redeem_rules_imported: int = 0
    proxies_imported: int = 0
    settings_imported: int
    errors: list[str]
    message: str


class TaskListResponse(BaseModel):
    sign_tasks: list[str]
    monitor_tasks: list[str]
    total: int


@router.get("/tasks", response_model=TaskListResponse)
def list_all_tasks(current_user: User = Depends(get_current_user)):
    try:
        sign_tasks = get_config_service().list_sign_tasks()
        monitor_tasks = get_config_service().list_monitor_tasks()
        return TaskListResponse(
            sign_tasks=sign_tasks,
            monitor_tasks=monitor_tasks,
            total=len(sign_tasks) + len(monitor_tasks),
        )
    except Exception as e:
        logger.exception("Failed to list tasks")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list tasks: {redact_sensitive_text(str(e))}",
        )


@router.get("/export/sign/{task_name}")
def export_sign_task(
    task_name: str,
    account_name: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    try:
        config_json = get_config_service().export_sign_task(
            task_name, account_name=account_name
        )
        if config_json is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task {task_name} not found",
            )

        return Response(
            content=config_json.encode("utf-8"),
            media_type="application/json; charset=utf-8",
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=redact_sensitive_text(str(e)))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to export task")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export task: {redact_sensitive_text(str(e))}",
        )


@router.post("/import/sign", response_model=ImportTaskResponse)
async def import_sign_task(
    request: ImportTaskRequest, current_user: User = Depends(get_current_user)
):
    try:
        service = get_config_service()
        if not await asyncio.to_thread(is_writable_dir, service.signs_dir):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Data directory is not writable: {service.signs_dir}",
            )

        success = await asyncio.to_thread(
            service.import_sign_task,
            request.config_json,
            request.task_name,
            request.account_name,
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid task config",
            )

        data = json.loads(request.config_json)
        final_task_name = request.task_name or data.get("task_name", "imported_task")

        from backend.scheduler import sync_jobs

        _clear_sign_task_cache()
        await sync_jobs()
        try:
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().restart_from_tasks()
        except Exception:
            pass

        return ImportTaskResponse(
            success=True,
            task_name=final_task_name,
            message=f"Task {final_task_name} imported",
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to import task")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to import task: {redact_sensitive_text(str(e))}",
        )


@router.get("/export/all")
def export_all_configs(current_user: User = Depends(get_current_user)):
    try:
        config_json = get_config_service().export_all_configs()
        return Response(
            content=config_json.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="tg_signer_all_configs.json"'
            },
        )
    except Exception as e:
        logger.exception("Failed to export all configs")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to export all configs: {redact_sensitive_text(str(e))}",
        )


@router.post("/import/all", response_model=ImportAllResponse)
async def import_all_configs(
    request: ImportAllRequest, current_user: User = Depends(get_current_user)
):
    try:
        result = await asyncio.to_thread(
            get_config_service().import_all_configs,
            request.config_json,
            request.overwrite,
        )

        message_parts = []
        if result.get("signs_imported", 0) > 0:
            message_parts.append(f"sign tasks imported: {result['signs_imported']}")
        if result.get("signs_skipped", 0) > 0:
            message_parts.append(f"sign tasks skipped: {result['signs_skipped']}")
        if result.get("monitors_imported", 0) > 0:
            message_parts.append(
                f"monitor tasks imported: {result['monitors_imported']}"
            )
        if result.get("monitors_skipped", 0) > 0:
            message_parts.append(f"monitor tasks skipped: {result['monitors_skipped']}")
        if result.get("workflows_imported", 0) > 0:
            message_parts.append(f"workflows imported: {result['workflows_imported']}")
        if result.get("workflows_skipped", 0) > 0:
            message_parts.append(f"workflows skipped: {result['workflows_skipped']}")
        if result.get("settings_imported", 0) > 0:
            message_parts.append(f"settings imported: {result['settings_imported']}")

        message = "; ".join(message_parts) if message_parts else "No config imported"

        from backend.scheduler import sync_jobs

        _clear_sign_task_cache()
        await sync_jobs()
        try:
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().restart_from_tasks()
        except Exception:
            pass

        return ImportAllResponse(
            signs_imported=int(result.get("signs_imported", 0)),
            signs_skipped=int(result.get("signs_skipped", 0)),
            monitors_imported=int(result.get("monitors_imported", 0)),
            monitors_skipped=int(result.get("monitors_skipped", 0)),
            workflows_imported=int(result.get("workflows_imported", 0)),
            workflows_skipped=int(result.get("workflows_skipped", 0)),
            settings_imported=int(result.get("settings_imported", 0)),
            errors=[redact_sensitive_text(str(item)) for item in result.get("errors", [])],
            message=message,
        )
    except Exception as e:
        logger.exception("Failed to import all configs")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to import all configs: {redact_sensitive_text(str(e))}",
        )


@router.delete("/sign/{task_name}")
async def delete_sign_task(
    task_name: str,
    account_name: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    try:
        success = await asyncio.to_thread(
            get_config_service().delete_sign_config,
            task_name,
            account_name=account_name,
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task {task_name} not found",
            )

        from backend.scheduler import sync_jobs

        _clear_sign_task_cache()
        await sync_jobs()

        return {"success": True, "message": f"Task {task_name} deleted"}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=redact_sensitive_text(str(e)))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to delete task")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete task: {redact_sensitive_text(str(e))}",
        )


class AIConfigRequest(BaseModel):
    api_key: Optional[str] = Field(default=None, max_length=512)
    base_url: Optional[str] = Field(default=None, max_length=512)
    model: Optional[str] = Field(default=None, max_length=128)


class AIConfigResponse(BaseModel):
    has_config: bool
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key_masked: Optional[str] = None


class AIConfigSaveResponse(BaseModel):
    success: bool
    message: str


class AITestResponse(BaseModel):
    success: bool
    message: str
    model_used: Optional[str] = None


@router.get("/ai", response_model=AIConfigResponse)
def get_ai_config(current_user: User = Depends(get_current_user)):
    try:
        config = get_config_service().get_ai_config()
        if not config:
            return AIConfigResponse(has_config=False)

        api_key = config.get("api_key", "")
        if api_key:
            masked = (
                api_key[:4] + "*" * (len(api_key) - 8) + api_key[-4:]
                if len(api_key) > 8
                else "****"
            )
        else:
            masked = None

        return AIConfigResponse(
            has_config=True,
            base_url=config.get("base_url"),
            model=config.get("model"),
            api_key_masked=masked,
        )
    except Exception as e:
        logger.exception("Failed to read AI config")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read AI config: {redact_sensitive_text(str(e))}",
        )


@router.post("/ai", response_model=AIConfigSaveResponse)
def save_ai_config(
    request: AIConfigRequest, current_user: User = Depends(get_current_user)
):
    try:
        get_config_service().save_ai_config(
            api_key=request.api_key,
            base_url=request.base_url,
            model=request.model,
        )
        return AIConfigSaveResponse(success=True, message="AI config saved")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save AI config: {redact_sensitive_text(str(e))}",
        )


@router.post("/ai/test", response_model=AITestResponse)
async def test_ai_connection(
    current_user: User = Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_probe_rate_limit(http_request, "config.ai_test", "AI 连接测试过于频繁，请稍后再试")
    try:
        result = await get_config_service().test_ai_connection()
        return AITestResponse(**result)
    except Exception as e:
        return AITestResponse(
            success=False,
            message=f"AI test failed: {redact_sensitive_text(str(e))}",
        )


@router.delete("/ai", response_model=AIConfigSaveResponse)
def delete_ai_config(current_user: User = Depends(get_current_user)):
    try:
        get_config_service().delete_ai_config()
        return AIConfigSaveResponse(success=True, message="AI config deleted")
    except Exception as e:
        logger.exception("Failed to delete AI config")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete AI config: {redact_sensitive_text(str(e))}",
        )


class GlobalSettingsRequest(BaseModel):
    sign_interval: Optional[int] = Field(default=None, ge=0, le=86400)
    log_retention_days: int = Field(default=7, ge=1, le=365)
    data_dir: Optional[str] = Field(default=None, max_length=512)
    global_proxy: Optional[str] = Field(default=None, max_length=512)
    tg_global_concurrency: Optional[int] = Field(default=None, ge=1, le=20)
    web_chat_dialog_limit: Optional[int] = Field(default=None, ge=5, le=80)
    web_chat_message_limit: Optional[int] = Field(default=None, ge=5, le=60)
    web_chat_idle_ttl_seconds: Optional[int] = Field(default=None, ge=15, le=1800)
    telegram_bot_notify_enabled: bool = False
    telegram_bot_login_notify_enabled: bool = False
    telegram_bot_task_failure_enabled: bool = True
    telegram_bot_token: Optional[str] = Field(default=None, max_length=256)
    telegram_bot_chat_id: Optional[str] = Field(default=None, max_length=64)
    telegram_bot_message_thread_id: Optional[int] = None
    notify_channel: Optional[str] = Field(default=None, max_length=32)
    notify_channels: Optional[list[str]] = Field(default=None, max_length=10)
    notify_bark_url: Optional[str] = Field(default=None, max_length=1024)
    notify_webhook_url: Optional[str] = Field(default=None, max_length=1024)
    notify_webhook_preset: Optional[str] = Field(default=None, max_length=32)
    notify_cooldown_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    notify_quiet_hours: Optional[str] = Field(default=None, max_length=32)
    notify_title_prefix: Optional[str] = Field(default=None, max_length=80)
    captcha_provider: Optional[str] = Field(default=None, max_length=64)
    captcha_api_key: Optional[str] = Field(default=None, max_length=512)
    captcha_proxy: Optional[str] = Field(default=None, max_length=512)
    captcha_base_url: Optional[str] = Field(default=None, max_length=512)
    control_bot_enabled: Optional[bool] = None
    telegram_login_enabled: Optional[bool] = None
    telegram_login_temp_minutes: Optional[int] = Field(default=None, ge=5, le=10080)
    preferred_login_method: Optional[str] = Field(default=None, max_length=16)
    daily_digest_enabled: bool = False
    daily_digest_time: Optional[str] = Field(default=None, max_length=16)
    account_health_check_enabled: bool = False
    account_health_check_time: Optional[str] = Field(default=None, max_length=16)
    daily_catchup_enabled: bool = False
    daily_catchup_time: Optional[str] = Field(default=None, max_length=16)
    proxy_strict_no_direct: bool = False
    proxy_auto_failover: bool = True
    proxy_health_check_enabled: bool = False
    proxy_health_check_interval_hours: int = Field(default=6, ge=1, le=72)
    spambot_check_enabled: bool = False
    humanize_typing: bool = False
    daily_account_action_budget: int = Field(default=0, ge=0, le=5000)
    alpha_radar_enabled: bool = False
    alpha_radar_chats: str = Field(default="", max_length=2000)
    alpha_radar_min_score: int = Field(default=5, ge=1, le=10)
    alpha_radar_push_min_score: int = Field(default=8, ge=1, le=10)
    warmup_enabled: bool = Field(default=False)
    warmup_channels: str = Field(default="@telegram", max_length=500)
    warmup_interval_hours: int = Field(default=24, ge=6, le=168)
    warmup_react_enabled: bool = Field(default=True)
    account_breaker_threshold: int = Field(default=3, ge=0, le=20)
    account_breaker_cooldown_hours: int = Field(default=12, ge=1, le=168)
    loot_auto_redeem_retry_enabled: bool = Field(default=True)


class GlobalSettingsResponse(BaseModel):
    sign_interval: Optional[int] = None
    log_retention_days: int = 7
    data_dir: Optional[str] = None
    global_proxy: Optional[str] = None
    tg_global_concurrency: Optional[int] = 1
    web_chat_dialog_limit: int = 25
    web_chat_message_limit: int = 20
    web_chat_idle_ttl_seconds: int = 90
    telegram_bot_notify_enabled: bool = False
    telegram_bot_login_notify_enabled: bool = False
    telegram_bot_task_failure_enabled: bool = True
    telegram_bot_token: Optional[str] = None
    telegram_bot_chat_id: Optional[str] = None
    telegram_bot_message_thread_id: Optional[int] = None
    notify_channel: str = "telegram"
    notify_channels: list[str] = []
    notify_bark_url: Optional[str] = None
    notify_webhook_url: Optional[str] = None
    notify_webhook_preset: str = "custom"
    notify_cooldown_minutes: int = 0
    notify_quiet_hours: str = ""
    notify_title_prefix: str = ""
    captcha_provider: Optional[str] = None
    captcha_api_key: Optional[str] = None
    captcha_proxy: Optional[str] = None
    captcha_base_url: Optional[str] = None
    control_bot_enabled: bool = False
    telegram_login_enabled: bool = False
    telegram_login_temp_minutes: int = 120
    preferred_login_method: str = "password"
    daily_digest_enabled: bool = False
    daily_digest_time: str = "22:00"
    account_health_check_enabled: bool = False
    account_health_check_time: str = "07:30"
    daily_catchup_enabled: bool = False
    daily_catchup_time: str = "21:30"
    proxy_strict_no_direct: bool = False
    proxy_auto_failover: bool = True
    proxy_health_check_enabled: bool = False
    proxy_health_check_interval_hours: int = Field(default=6, ge=1, le=72)
    spambot_check_enabled: bool = False
    humanize_typing: bool = False
    daily_account_action_budget: int = Field(default=0, ge=0, le=5000)
    alpha_radar_enabled: bool = False
    alpha_radar_chats: str = ""
    alpha_radar_min_score: int = Field(default=5, ge=1, le=10)
    alpha_radar_push_min_score: int = Field(default=8, ge=1, le=10)
    warmup_enabled: bool = Field(default=False)
    warmup_channels: str = Field(default="@telegram", max_length=500)
    warmup_interval_hours: int = Field(default=24, ge=6, le=168)
    warmup_react_enabled: bool = Field(default=True)
    account_breaker_threshold: int = Field(default=3, ge=0, le=20)
    account_breaker_cooldown_hours: int = Field(default=12, ge=1, le=168)
    loot_auto_redeem_retry_enabled: bool = Field(default=True)


class ProxyTestRequest(BaseModel):
    proxy: Optional[str] = Field(default=None, max_length=512)


class ProxyTestResponse(BaseModel):
    ok: bool
    latency_ms: Optional[int] = None
    message: str


class RuntimeStatusResponse(BaseModel):
    rss_mb: float
    web_chat_connected: bool
    web_chat_active_account: Optional[str] = None
    web_chat_idle_seconds: int = 0
    active_monitor_workflows: int = 0
    active_workflow_runs: int = 0
    scheduled_jobs: int = 0
    uptime_seconds: int = 0
    storage_mb: float = 0.0
    expired_accounts_count: int = 0
    failed_workflows_count: int = 0


class StorageCategoryStat(BaseModel):
    key: str
    label: str
    bytes: int = 0
    file_count: int = 0


class StorageStatsResponse(BaseModel):
    workdir: str
    total_bytes: int = 0
    total_mb: float = 0.0
    file_count: int = 0
    reclaimable_bytes: int = 0
    categories: list[StorageCategoryStat] = []


class StorageCleanupRequest(BaseModel):
    clear_cache: bool = True
    trim_history_days: Optional[int] = None
    vacuum_db: bool = True


class StorageCleanupResponse(BaseModel):
    ok: bool
    freed_bytes: int = 0
    removed_files: int = 0
    pruned_entries: int = 0
    vacuumed: bool = False
    stats: StorageStatsResponse


class RuntimeReleaseResponse(BaseModel):
    ok: bool
    before_rss_mb: float
    after_rss_mb: float
    status: RuntimeStatusResponse


class DetectBotChatIdRequest(BaseModel):
    telegram_bot_token: Optional[str] = Field(default=None, max_length=256)


class DetectBotChatIdResponse(BaseModel):
    ok: bool
    chat_id: str = ""
    message_thread_id: Optional[int] = None
    chat_title: str = ""
    chats: list[dict[str, Any]] = Field(default_factory=list)
    message: str


class TestCaptchaRequest(BaseModel):
    captcha_provider: Optional[str] = Field(default=None, max_length=64)
    captcha_api_key: Optional[str] = Field(default=None, max_length=512)
    captcha_base_url: Optional[str] = Field(default=None, max_length=512)


class TestCaptchaResponse(BaseModel):
    ok: bool
    provider: str = ""
    base_url: str = ""
    balance: Optional[float] = None
    unit: str = ""
    message: str


class TestPushRequest(BaseModel):
    notify_channel: Optional[str] = Field(default=None, max_length=32)
    telegram_bot_token: Optional[str] = Field(default=None, max_length=256)
    telegram_bot_chat_id: Optional[str] = Field(default=None, max_length=64)
    telegram_bot_message_thread_id: Optional[int] = None
    notify_bark_url: Optional[str] = Field(default=None, max_length=1024)
    notify_webhook_url: Optional[str] = Field(default=None, max_length=1024)
    notify_webhook_preset: Optional[str] = Field(default=None, max_length=32)


@router.get("/settings", response_model=GlobalSettingsResponse)
def get_global_settings(current_user: User = Depends(get_current_user)):
    try:
        settings = get_config_service().get_global_settings()
        return GlobalSettingsResponse(**settings)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read global settings: {redact_sensitive_text(str(e))}",
        )


@router.post("/settings", response_model=AIConfigSaveResponse)
async def save_global_settings(
    request: GlobalSettingsRequest, current_user: User = Depends(get_current_user)
):
    try:
        if hasattr(request, "model_fields_set"):
            fields_set = request.model_fields_set
        else:
            fields_set = request.__fields_set__

        settings: dict = {}
        direct_fields = (
            "sign_interval",
            "log_retention_days",
            "data_dir",
            "global_proxy",
            "tg_global_concurrency",
            "telegram_bot_notify_enabled",
            "telegram_bot_login_notify_enabled",
            "telegram_bot_task_failure_enabled",
            "telegram_bot_token",
            "telegram_bot_chat_id",
            "telegram_bot_message_thread_id",
            "notify_bark_url",
            "notify_webhook_url",
            "captcha_provider",
            "captcha_api_key",
            "captcha_proxy",
            "captcha_base_url",
            "control_bot_enabled",
            "telegram_login_enabled",
            "telegram_login_temp_minutes",
            "preferred_login_method",
            "daily_digest_enabled",
            "daily_digest_time",
            "account_health_check_enabled",
            "account_health_check_time",
            "daily_catchup_enabled",
            "daily_catchup_time",
            "proxy_strict_no_direct",
            "proxy_auto_failover",
            "proxy_health_check_enabled",
            "proxy_health_check_interval_hours",
            "spambot_check_enabled",
            "humanize_typing",
            "daily_account_action_budget",
            "alpha_radar_enabled",
            "alpha_radar_chats",
            "alpha_radar_min_score",
            "alpha_radar_push_min_score",
            "warmup_enabled",
            "warmup_channels",
            "warmup_interval_hours",
            "warmup_react_enabled",
            "account_breaker_threshold",
            "account_breaker_cooldown_hours",
            "loot_auto_redeem_retry_enabled",
        )
        for field_name in direct_fields:
            if field_name in fields_set:
                settings[field_name] = getattr(request, field_name)
        if "daily_digest_time" in settings and settings["daily_digest_time"] is not None:
            settings["daily_digest_time"] = str(settings["daily_digest_time"]).strip() or "22:00"
        if "account_health_check_time" in settings and settings["account_health_check_time"] is not None:
            settings["account_health_check_time"] = str(settings["account_health_check_time"]).strip() or "07:30"
        if "daily_catchup_time" in settings and settings["daily_catchup_time"] is not None:
            settings["daily_catchup_time"] = str(settings["daily_catchup_time"]).strip() or "21:30"
        if "notify_channel" in fields_set and request.notify_channel is not None:
            ch = str(request.notify_channel).strip().lower()
            if ch not in ("telegram", "bark", "webhook"):
                raise ValueError("不支持的推送渠道")
            settings["notify_channel"] = ch
        if "notify_channels" in fields_set:
            raw_chs = request.notify_channels or []
            clean_chs: list[str] = []
            for item in raw_chs:
                c = str(item or "").strip().lower()
                if c in ("telegram", "bark", "webhook") and c not in clean_chs:
                    clean_chs.append(c)
            settings["notify_channels"] = clean_chs
        if "notify_webhook_preset" in fields_set and request.notify_webhook_preset is not None:
            from backend.services.push_notifications import SUPPORTED_WEBHOOK_PRESETS

            preset = str(request.notify_webhook_preset).strip().lower()
            if preset not in SUPPORTED_WEBHOOK_PRESETS:
                raise ValueError("不支持的 Webhook 预设平台")
            settings["notify_webhook_preset"] = preset
        if "notify_cooldown_minutes" in fields_set and request.notify_cooldown_minutes is not None:
            settings["notify_cooldown_minutes"] = max(0, min(int(request.notify_cooldown_minutes), 1440))
        if "notify_quiet_hours" in fields_set:
            from backend.services.push_notifications import normalize_quiet_hours

            settings["notify_quiet_hours"] = normalize_quiet_hours(request.notify_quiet_hours)
        if "notify_title_prefix" in fields_set:
            settings["notify_title_prefix"] = str(request.notify_title_prefix or "").strip()[:40]
        if "captcha_provider" in fields_set:
            from backend.services.captcha_solver import (
                SUPPORTED_PROVIDERS,
                normalize_provider,
            )

            raw_provider = str(request.captcha_provider or "").strip().lower()
            if raw_provider and not normalize_provider(raw_provider):
                raise ValueError(
                    f"不支持的打码平台，仅支持 {' / '.join(SUPPORTED_PROVIDERS)}"
                )
            settings["captcha_provider"] = normalize_provider(raw_provider)
        if "captcha_api_key" in fields_set:
            settings["captcha_api_key"] = str(request.captcha_api_key or "").strip() or None
        if "captcha_proxy" in fields_set:
            settings["captcha_proxy"] = str(request.captcha_proxy or "").strip() or None
        if "notify_bark_url" in fields_set:
            bark_url = str(request.notify_bark_url or "").strip()
            if bark_url:
                from backend.utils.url_safety import is_safe_outbound_url_async

                if not await is_safe_outbound_url_async(bark_url):
                    raise ValueError("Bark 推送地址不安全或格式无效")
            settings["notify_bark_url"] = bark_url or None
        if "notify_webhook_url" in fields_set:
            webhook_url = str(request.notify_webhook_url or "").strip()
            if webhook_url:
                from backend.utils.url_safety import is_safe_outbound_url_async

                if not await is_safe_outbound_url_async(webhook_url):
                    raise ValueError("Webhook 推送地址不安全或格式无效")
            settings["notify_webhook_url"] = webhook_url or None
        if "captcha_base_url" in fields_set:
            from backend.services.captcha_solver import (
                CaptchaSolveError,
                normalize_base_url_async,
            )

            raw_base = str(request.captcha_base_url or "").strip()
            try:
                settings["captcha_base_url"] = await normalize_base_url_async(raw_base) or None
            except CaptchaSolveError as exc:
                raise ValueError(str(exc)) from exc
        if "web_chat_dialog_limit" in fields_set and request.web_chat_dialog_limit is not None:
            settings["web_chat_dialog_limit"] = max(5, min(int(request.web_chat_dialog_limit), 80))
        if "web_chat_message_limit" in fields_set and request.web_chat_message_limit is not None:
            settings["web_chat_message_limit"] = max(5, min(int(request.web_chat_message_limit), 60))
        if "web_chat_idle_ttl_seconds" in fields_set and request.web_chat_idle_ttl_seconds is not None:
            settings["web_chat_idle_ttl_seconds"] = max(15, min(int(request.web_chat_idle_ttl_seconds), 1800))

        if (
            "telegram_login_enabled" in settings
            or "preferred_login_method" in settings
            or "telegram_bot_token" in settings
            or "telegram_bot_chat_id" in settings
        ):
            existing_cfg = await asyncio.to_thread(get_config_service().get_global_settings)
            eff_enabled = (
                bool(settings["telegram_login_enabled"])
                if "telegram_login_enabled" in settings and settings["telegram_login_enabled"] is not None
                else bool(existing_cfg.get("telegram_login_enabled", False))
            )
            eff_token = str(
                settings["telegram_bot_token"]
                if "telegram_bot_token" in settings
                else existing_cfg.get("telegram_bot_token") or ""
            ).strip()
            eff_chat_id = str(
                settings["telegram_bot_chat_id"]
                if "telegram_bot_chat_id" in settings
                else existing_cfg.get("telegram_bot_chat_id") or ""
            ).strip()
            if eff_enabled and (not eff_token or not eff_chat_id):
                raise ValueError("请先配置 Telegram Bot Token 与 Chat ID 再开启 Telegram 审批登录")
            if "preferred_login_method" in settings and settings["preferred_login_method"] is not None:
                pref = str(settings["preferred_login_method"]).strip().lower()
                if pref not in ("password", "passkey", "telegram"):
                    raise ValueError("不支持的默认登录方式")
                if pref == "telegram" and not eff_enabled:
                    raise ValueError("请先开启 Telegram 审批登录再设为默认登录方式")
                if pref == "passkey":
                    from backend.core.database import get_session_local
                    from backend.models.passkey_credential import PasskeyCredential

                    db_chk = get_session_local()()
                    try:
                        has_pk = db_chk.query(PasskeyCredential.id).first() is not None
                    finally:
                        db_chk.close()
                    if not has_pk:
                        raise ValueError("请先在「个人中心 → Passkey」绑定至少一个密钥再设为默认登录方式")
                settings["preferred_login_method"] = pref
            elif not eff_enabled and str(existing_cfg.get("preferred_login_method") or "password") == "telegram":
                settings["preferred_login_method"] = "password"

        await asyncio.to_thread(get_config_service().save_global_settings, settings)
        if fields_set & {
            "control_bot_enabled",
            "telegram_login_enabled",
            "telegram_bot_notify_enabled",
            "telegram_bot_login_notify_enabled",
            "telegram_bot_token",
            "telegram_bot_chat_id",
            "global_proxy",
        }:
            try:
                from backend.services.telegram_control_bot import get_control_bot_service

                await get_control_bot_service().sync_from_settings()
            except Exception:
                pass
        if fields_set & {
            "daily_digest_enabled",
            "daily_digest_time",
            "account_health_check_enabled",
            "account_health_check_time",
            "daily_catchup_enabled",
            "daily_catchup_time",
            "warmup_enabled",
            "warmup_interval_hours",
            "proxy_health_check_enabled",
            "proxy_health_check_interval_hours",
        }:
            try:
                from backend.scheduler import sync_jobs

                await sync_jobs()
            except Exception:
                pass
        if fields_set & {
            "alpha_radar_enabled",
            "alpha_radar_chats",
            "alpha_radar_min_score",
            "alpha_radar_push_min_score",
            "global_proxy",
            "proxy_strict_no_direct",
            "proxy_auto_failover",
        }:
            try:
                from backend.services.keyword_monitor import get_keyword_monitor_service

                await get_keyword_monitor_service().restart_from_tasks()
            except Exception:
                pass
        return AIConfigSaveResponse(success=True, message="Global settings saved")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save global settings: {redact_sensitive_text(str(e))}",
        )


class GlobalVarsUpdateRequest(BaseModel):
    vars: dict[str, str] = Field(default_factory=dict)


@router.get("/global-vars")
def get_global_vars_route(current_user: User = Depends(get_current_user)):
    del current_user
    return {"vars": get_config_service().get_global_vars()}


@router.put("/global-vars")
def save_global_vars_route(
    payload: GlobalVarsUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        saved = get_config_service().save_global_vars(payload.vars)
        return {"ok": True, "count": len(saved), "vars": saved}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/settings/detect-bot-chat-id", response_model=DetectBotChatIdResponse)
async def detect_telegram_bot_chat_id(
    request: Optional[DetectBotChatIdRequest] = None,
    current_user: User = Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    """Auto-detect Telegram Bot Chat ID via Bot API getUpdates so users don't need @userinfobot."""
    del current_user
    import httpx
    from urllib.parse import urlparse
    from backend.utils.url_safety import is_safe_proxy_host_async

    _hit_probe_rate_limit(
        http_request,
        "config.detect_bot_chat_id",
        "自动获取 Chat ID 过于频繁，请稍后再试",
    )

    saved = dict(await asyncio.to_thread(get_config_service().get_global_settings))
    token = str(
        (request.telegram_bot_token if request and request.telegram_bot_token else None)
        or saved.get("telegram_bot_token")
        or ""
    ).strip()
    if not token:
        return DetectBotChatIdResponse(
            ok=False,
            message="请先填入 Bot Token（向 @BotFather 申请）",
        )
    if not _TG_BOT_TOKEN_RE.match(token):
        return DetectBotChatIdResponse(
            ok=False,
            message="Bot Token 格式无效（示例：123456789:AAH...）",
        )

    raw_proxy = str(saved.get("global_proxy") or "").strip()
    proxy_url: Optional[str] = None
    if raw_proxy:
        try:
            parsed_proxy = urlparse(raw_proxy)
            proxy_scheme = (parsed_proxy.scheme or "").lower()
            proxy_host = (parsed_proxy.hostname or "").strip()
            proxy_port = parsed_proxy.port or (1080 if proxy_scheme.startswith("socks") else 8080)
        except ValueError:
            return DetectBotChatIdResponse(ok=False, message="全局代理地址格式无效")
        if proxy_scheme not in ("http", "https", "socks5", "socks5h", "socks4") or not proxy_host or not (1 <= int(proxy_port) <= 65535):
            return DetectBotChatIdResponse(ok=False, message="全局代理地址格式无效")
        if not await is_safe_proxy_host_async(proxy_host, int(proxy_port)):
            return DetectBotChatIdResponse(
                ok=False,
                message="全局代理地址指向受限目标（元数据/链路本地地址），已拦截连接",
            )
        proxy_url = raw_proxy.replace("socks5h://", "socks5://")

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        client_kwargs: dict[str, Any] = {
            "timeout": 15.0,
            "follow_redirects": False,
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url
        async with httpx.AsyncClient(**client_kwargs) as client:
            if hasattr(client, "stream"):
                async with client.stream("GET", url, params={"limit": 25}) as resp:
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > _DETECT_CHAT_ID_MAX_BYTES:
                            raise ValueError("Telegram Bot API 响应过大")
                        chunks.append(chunk)
                    data = json.loads(b"".join(chunks).decode("utf-8", errors="replace"))
            else:
                resp = await client.get(url, params={"limit": 25})
                data = resp.json()
    except Exception as exc:
        return DetectBotChatIdResponse(
            ok=False,
            message=f"请求 Telegram Bot API 失败：{redact_sensitive_text(str(exc))}",
        )

    if not isinstance(data, dict) or not data.get("ok"):
        desc = redact_sensitive_text(str((data or {}).get("description") or "Token 无效或网络不可达"))
        return DetectBotChatIdResponse(ok=False, message=f"获取失败：{desc}")

    updates = data.get("result") or []
    chats: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, Optional[int]]] = set()
    for upd in reversed(updates):
        if not isinstance(upd, dict):
            continue
        msg = (
            upd.get("message")
            or upd.get("edited_message")
            or upd.get("channel_post")
            or (upd.get("callback_query") or {}).get("message")
            or upd.get("my_chat_member")
        )
        if not isinstance(msg, dict):
            continue
        chat = msg.get("chat")
        if not isinstance(chat, dict) or chat.get("id") is None:
            continue
        cid = str(chat["id"])
        thread_raw = msg.get("message_thread_id")
        thread_id = int(thread_raw) if isinstance(thread_raw, int) and thread_raw > 0 else None
        key = (cid, thread_id)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        title = str(
            chat.get("title")
            or " ".join(p for p in [chat.get("first_name"), chat.get("last_name")] if p)
            or (f"@{chat.get('username')}" if chat.get("username") else "")
            or cid
        ).strip()
        chats.append(
            {
                "chat_id": cid,
                "message_thread_id": thread_id,
                "chat_title": title,
                "chat_type": str(chat.get("type") or ""),
            }
        )

    if not chats:
        return DetectBotChatIdResponse(
            ok=False,
            message="未发现最近对话：请先在 Telegram 里给你的机器人发一条 /start 或任意消息，然后再点「自动获取」",
        )

    latest = chats[0]
    title_suffix = f"（{latest['chat_title']}）" if latest.get("chat_title") else ""
    thread_suffix = f" · 话题 {latest['message_thread_id']}" if latest.get("message_thread_id") else ""
    return DetectBotChatIdResponse(
        ok=True,
        chat_id=latest["chat_id"],
        message_thread_id=latest["message_thread_id"],
        chat_title=latest["chat_title"],
        chats=chats[:10],
        message=f"已自动获取 Chat ID: {latest['chat_id']}{title_suffix}{thread_suffix}",
    )


@router.post("/settings/test-captcha", response_model=TestCaptchaResponse)
async def test_captcha_provider(
    request: Optional[TestCaptchaRequest] = None,
    current_user: User = Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_probe_rate_limit(
        http_request,
        "config.test_captcha",
        "打码平台测试过于频繁，请稍后再试",
    )
    try:
        from backend.services.captcha_solver import (
            CaptchaSolveError,
            check_balance,
            resolve_captcha_config,
        )

        merged = dict(await asyncio.to_thread(get_config_service().get_global_settings))
        if request is not None:
            if request.captcha_provider is not None:
                merged["captcha_provider"] = request.captcha_provider
            if request.captcha_api_key is not None and request.captcha_api_key.strip():
                merged["captcha_api_key"] = request.captcha_api_key
            if request.captcha_base_url is not None:
                merged["captcha_base_url"] = request.captcha_base_url
        cfg = resolve_captcha_config(merged)
        res = await check_balance(
            cfg.get("provider", ""),
            cfg.get("api_key", ""),
            base_url=cfg.get("base_url", ""),
        )
        return TestCaptchaResponse(
            ok=True,
            provider=str(res.get("provider") or ""),
            base_url=str(res.get("base_url") or ""),
            balance=res.get("balance"),
            unit=str(res.get("unit") or ""),
            message=str(res.get("message") or "连接成功"),
        )
    except CaptchaSolveError as e:
        return TestCaptchaResponse(ok=False, message=str(e))
    except Exception as e:
        from backend.core.logging_utils import redact_sensitive_text

        return TestCaptchaResponse(
            ok=False,
            message=f"打码平台连接失败: {redact_sensitive_text(str(e))}",
        )


@router.post("/settings/test-push", response_model=AIConfigSaveResponse)
async def test_push_notification(
    request: Optional[TestPushRequest] = None,
    current_user: User = Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_probe_rate_limit(
        http_request,
        "config.test_push",
        "推送测试过于频繁，请稍后再试",
    )
    try:
        from backend.services.push_notifications import send_test_notification

        merged = dict(await asyncio.to_thread(get_config_service().get_global_settings))
        if request is not None:
            for url_key, label in (
                ("notify_bark_url", "Bark 推送地址"),
                ("notify_webhook_url", "Webhook 推送地址"),
            ):
                supplied_url = str(getattr(request, url_key, None) or "").strip()
                if supplied_url:
                    from backend.utils.url_safety import is_safe_outbound_url_async

                    if not await is_safe_outbound_url_async(supplied_url):
                        raise ValueError(f"{label}不安全或格式无效")
            for key in (
                "notify_channel",
                "telegram_bot_token",
                "telegram_bot_chat_id",
                "telegram_bot_message_thread_id",
                "notify_bark_url",
                "notify_webhook_url",
                "notify_webhook_preset",
            ):
                val = getattr(request, key, None)
                if val is not None:
                    merged[key] = val
        await send_test_notification(merged)
        return AIConfigSaveResponse(success=True, message="测试推送已发送")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"测试推送失败: {redact_sensitive_text(str(e))}",
        )


def _get_process_rss_mb() -> float:
    """Read current process RSS memory in MB using native OS APIs (zero extra deps)."""
    import os
    import sys

    try:
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        return round(kb / 1024.0, 1)
    except Exception:
        pass

    if sys.platform == "win32":
        try:
            import ctypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi.GetProcessMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
            ]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_bool
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return round(counters.WorkingSetSize / (1024.0 * 1024.0), 1)
        except Exception:
            pass

    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
        return round(usage / divisor, 1)
    except Exception:
        return 0.0


def _collect_runtime_status() -> RuntimeStatusResponse:
    wc_status = {"connected": False, "active_account": None, "idle_seconds": 0}
    try:
        from backend.services.web_chat import get_web_chat_service

        wc_status = get_web_chat_service().get_status()
    except Exception:
        pass

    active_monitors = 0
    try:
        from backend.services.keyword_monitor import get_keyword_monitor_service

        km = get_keyword_monitor_service()
        active_monitors = len(getattr(km, "_active_workflow_ids", set()) or set())
    except Exception:
        pass

    active_runs = 0
    failed_workflows_count = 0
    try:
        from backend.services.workflows import get_workflow_service

        wf_svc = get_workflow_service()
        active_runs = sum(
            1 for t in (getattr(wf_svc, "_active_tasks", {}) or {}).values() if not t.done()
        )
        for wf in wf_svc.list_workflows():
            lr = wf.get("last_run") or {}
            if not lr or lr.get("state") in ("running", "cancelled"):
                continue
            if int(lr.get("failed_count") or 0) > 0 or lr.get("success") is False:
                failed_workflows_count += 1
    except Exception:
        pass

    expired_accounts_count = 0
    try:
        from backend.services.telegram import get_telegram_service

        for acc in get_telegram_service().list_accounts() or []:
            if acc.get("needs_relogin") or acc.get("status") == "invalid":
                expired_accounts_count += 1
    except Exception:
        pass

    scheduled_jobs = 0
    try:
        from backend.scheduler import scheduler as _sched

        if _sched is not None:
            scheduled_jobs = len(_sched.get_jobs())
    except Exception:
        pass

    return RuntimeStatusResponse(
        rss_mb=_get_process_rss_mb(),
        web_chat_connected=bool(wc_status.get("connected")),
        web_chat_active_account=wc_status.get("active_account"),
        web_chat_idle_seconds=int(wc_status.get("idle_seconds") or 0),
        active_monitor_workflows=active_monitors,
        active_workflow_runs=active_runs,
        scheduled_jobs=scheduled_jobs,
        uptime_seconds=max(0, int(time.monotonic() - _PROCESS_START_MONOTONIC)),
        storage_mb=_collect_storage_stats().total_mb,
        expired_accounts_count=expired_accounts_count,
        failed_workflows_count=failed_workflows_count,
    )


_STORAGE_STATS_CACHE: tuple[str, float, Optional[StorageStatsResponse]] = ("", 0.0, None)
_STORAGE_STATS_TTL_SECONDS = 30.0
_STORAGE_STATS_LOCK = threading.Lock()


def _iter_files_fast(root: str, max_files: int):
    """Iterative os.scandir traversal yielding (dir_parts_lower, name_lower, size_bytes)."""
    stack: list[tuple[str, tuple[str, ...]]] = [(root, ())]
    yielded = 0
    while stack and yielded < max_files:
        cur_dir, rel_parts = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    if yielded >= max_files:
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((entry.path, (*rel_parts, entry.name.lower())))
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            yielded += 1
                            yield rel_parts, entry.name.lower(), int(st.st_size)
                    except OSError:
                        continue
        except OSError:
            continue


def _collect_storage_stats(*, force: bool = False) -> StorageStatsResponse:
    """Scan active workdir & sessions dir with bounded os.scandir traversal and workdir-keyed TTL cache."""
    global _STORAGE_STATS_CACHE
    from pathlib import Path

    cfg_svc = get_config_service()
    workdir = Path(cfg_svc.workdir)
    cache_key = str(workdir)

    with _STORAGE_STATS_LOCK:
        now_mono = time.monotonic()
        cached_key, cached_ts, cached_val = _STORAGE_STATS_CACHE
        if (
            not force
            and cached_val is not None
            and cached_key == cache_key
            and (now_mono - cached_ts) < _STORAGE_STATS_TTL_SECONDS
        ):
            return cached_val

        roots: list[Path] = []
        seen_roots: set[str] = set()
        for cand in [workdir, workdir.parent / "sessions"]:
            try:
                r = cand.resolve()
                key = str(r).lower()
                if r.exists() and r.is_dir() and key not in seen_roots:
                    if any(
                        str(r).lower().startswith(existing + "\\")
                        or str(r).lower().startswith(existing + "/")
                        for existing in seen_roots
                    ):
                        continue
                    seen_roots.add(key)
                    roots.append(r)
            except Exception:
                continue

        buckets: dict[str, dict[str, int]] = {
            "sessions": {"bytes": 0, "count": 0},
            "logs_history": {"bytes": 0, "count": 0},
            "backups": {"bytes": 0, "count": 0},
            "cache": {"bytes": 0, "count": 0},
            "configs_db": {"bytes": 0, "count": 0},
        }
        labels = {
            "sessions": "账号 Session",
            "logs_history": "执行日志与历史",
            "backups": "配置快照备份",
            "cache": "头像与临时缓存",
            "configs_db": "数据库与配置",
        }

        total_bytes = 0
        file_count = 0
        reclaimable = 0
        max_files = 4000

        for root in roots:
            remaining = max_files - file_count
            if remaining <= 0:
                break
            for rel_parts, name_low, size in _iter_files_fast(str(root), remaining):
                total_bytes += size
                file_count += 1

                if name_low.endswith(
                    (".session", ".session-journal", ".session-wal", ".session-shm", ".session_string")
                ):
                    cat = "sessions"
                elif "backups" in rel_parts:
                    cat = "backups"
                elif (
                    any(d in ("avatars", "avatar_cache", "cache") for d in rel_parts)
                    or name_low.endswith((".tmp", ".bak"))
                ):
                    cat = "cache"
                    reclaimable += size
                elif (
                    "history" in rel_parts
                    or name_low.endswith(".log")
                    or "record" in name_low
                    or "history" in name_low
                ):
                    cat = "logs_history"
                else:
                    cat = "configs_db"

                buckets[cat]["bytes"] += size
                buckets[cat]["count"] += 1

        categories = [
            StorageCategoryStat(
                key=k,
                label=labels[k],
                bytes=buckets[k]["bytes"],
                file_count=buckets[k]["count"],
            )
            for k in ("sessions", "logs_history", "backups", "cache", "configs_db")
        ]
        res = StorageStatsResponse(
            workdir=str(workdir),
            total_bytes=total_bytes,
            total_mb=round(total_bytes / (1024.0 * 1024.0), 2),
            file_count=file_count,
            reclaimable_bytes=reclaimable,
            categories=categories,
        )
        _STORAGE_STATS_CACHE = (cache_key, time.monotonic(), res)
        return res


@router.get("/storage-stats", response_model=StorageStatsResponse)
def get_storage_stats(current_user: User = Depends(get_current_user)):
    del current_user
    return _collect_storage_stats(force=True)


@router.post("/storage-cleanup", response_model=StorageCleanupResponse)
def run_storage_cleanup(
    payload: Optional[StorageCleanupRequest] = None,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from datetime import datetime, timedelta
    from pathlib import Path

    req = payload or StorageCleanupRequest()
    before_stats = _collect_storage_stats(force=True)
    removed_files = 0
    pruned_entries = 0
    vacuumed = False

    workdir = Path(get_config_service().workdir).resolve()
    stale_tmp_cutoff = time.time() - 300.0  # Never delete active atomic-write temp files (<5 min old)

    # 1. Clear safe cache/stale-tmp files strictly inside relative cache dirs (never touch sessions, db, or configs)
    if req.clear_cache and workdir.exists():
        stack: list[tuple[str, tuple[str, ...]]] = [(str(workdir), ())]
        while stack:
            cur_dir, rel_parts = stack.pop()
            try:
                with os.scandir(cur_dir) as it:
                    entries = list(it)
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((entry.path, (*rel_parts, entry.name.lower())))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    name_low = entry.name.lower()
                    if name_low.endswith(
                        (".session", ".session_string", ".db", ".sqlite", ".sqlite3", ".json")
                    ) or name_low.startswith(".app_"):
                        continue
                    in_cache_dir = any(d in ("avatars", "avatar_cache", "cache") for d in rel_parts)
                    is_stale_tmp = (
                        name_low.endswith((".tmp", ".bak"))
                        and entry.stat(follow_symlinks=False).st_mtime < stale_tmp_cutoff
                    )
                    if in_cache_dir or is_stale_tmp:
                        os.unlink(entry.path)
                        removed_files += 1
                except OSError:
                    continue

    # 2. Optionally prune workflow history entries older than trim_history_days
    if req.trim_history_days is not None:
        keep_days = max(1, min(int(req.trim_history_days), 365))
        cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat()
        try:
            from backend.services.workflows import get_workflow_service
            from tg_signer.utils import atomic_write_json

            wf_svc = get_workflow_service()
            hist_dir = wf_svc._workflows_dir() / "history"
            if hist_dir.exists():
                for hp in hist_dir.glob("*.json"):
                    try:
                        with open(hp, "r", encoding="utf-8") as f:
                            rows = json.load(f)
                        if not isinstance(rows, list):
                            continue
                        kept = [
                            r
                            for r in rows
                            if str((r or {}).get("finished_at") or (r or {}).get("started_at") or "") >= cutoff
                        ]
                        diff = len(rows) - len(kept)
                        if diff > 0:
                            atomic_write_json(hp, kept, indent=2)
                            pruned_entries += diff
                    except Exception:
                        continue
        except Exception:
            pass

    # 3. SQLite WAL checkpoint + VACUUM + process memory trim
    if req.vacuum_db:
        try:
            from sqlalchemy import text
            from backend.core.database import get_engine

            with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
                conn.execute(text("VACUUM"))
            vacuumed = True
        except Exception:
            vacuumed = False

    try:
        from backend.utils.memory import trim_memory

        trim_memory()
    except Exception:
        pass

    after_stats = _collect_storage_stats(force=True)
    freed = max(0, before_stats.total_bytes - after_stats.total_bytes)
    return StorageCleanupResponse(
        ok=True,
        freed_bytes=freed,
        removed_files=removed_files,
        pruned_entries=pruned_entries,
        vacuumed=vacuumed,
        stats=after_stats,
    )


@router.get("/runtime-status", response_model=RuntimeStatusResponse)
def get_runtime_status(current_user: User = Depends(get_current_user)):
    del current_user
    return _collect_runtime_status()


@router.post("/runtime-release", response_model=RuntimeReleaseResponse)
async def release_runtime_resources(current_user: User = Depends(get_current_user)):
    del current_user
    before = _get_process_rss_mb()
    try:
        from backend.services.web_chat import get_web_chat_service

        await get_web_chat_service().disconnect()
    except Exception:
        pass
    try:
        from backend.utils.memory import trim_memory

        await asyncio.to_thread(trim_memory)
    except Exception:
        pass
    after_status = await asyncio.to_thread(_collect_runtime_status)
    return RuntimeReleaseResponse(
        ok=True,
        before_rss_mb=before,
        after_rss_mb=after_status.rss_mb,
        status=after_status,
    )


@router.post("/proxy/test", response_model=ProxyTestResponse)
async def test_proxy_connectivity(
    http_request: Request,
    request: Optional[ProxyTestRequest] = None,
    current_user: User = Depends(get_current_user),
):
    del current_user
    import asyncio
    import time
    from urllib.parse import urlparse
    from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter

    get_rate_limiter().hit(
        scope="config.proxy_test",
        key=compose_rate_limit_key(http_request),
        max_attempts=20,
        window_seconds=60,
        block_seconds=60,
        detail="代理测试过于频繁，请稍后再试",
    )

    raw_proxy = (
        (request.proxy if request and request.proxy is not None else None)
        or (await asyncio.to_thread(get_config_service().get_global_settings)).get("global_proxy")
        or ""
    ).strip()
    if not raw_proxy:
        return ProxyTestResponse(ok=False, message="请先填写代理地址（如 socks5://127.0.0.1:1080）")

    try:
        parsed = urlparse(raw_proxy)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").strip()
        port = parsed.port or (1080 if scheme.startswith("socks") else 8080)
    except ValueError:
        return ProxyTestResponse(ok=False, message="代理地址或端口格式无效")
    if scheme not in ("http", "https", "socks5", "socks5h", "socks4"):
        return ProxyTestResponse(
            ok=False,
            message=f"不支持的代理协议「{scheme or '空'}」，仅支持 http / https / socks5 / socks4",
        )
    if not host or not (1 <= int(port) <= 65535):
        return ProxyTestResponse(ok=False, message="代理主机或端口格式无效")
    from backend.utils.url_safety import _resolve_pinned_safe_ip

    try:
        pinned_ip = await asyncio.to_thread(
            _resolve_pinned_safe_ip, host, int(port), strict_private=False
        )
    except ValueError:
        return ProxyTestResponse(ok=False, message="禁止探测云服务元数据或链路本地地址")

    start = time.monotonic()
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(pinned_ip, port), timeout=6.0)
        try:
            if scheme in ("socks5", "socks5h"):
                writer.write(b"\x05\x02\x00\x02")
                await asyncio.wait_for(writer.drain(), timeout=3.0)
                reply = await asyncio.wait_for(reader.readexactly(2), timeout=3.0)
                if reply[0] != 5:
                    return ProxyTestResponse(ok=False, message="目标端口已连通，但未返回标准 SOCKS5 握手响应")
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass
        latency_ms = max(1, int((time.monotonic() - start) * 1000))
        return ProxyTestResponse(
            ok=True,
            latency_ms=latency_ms,
            message=f"代理 {scheme}://{host}:{port} 连通正常（{latency_ms}ms）",
        )
    except asyncio.TimeoutError:
        return ProxyTestResponse(ok=False, message=f"连接代理 {host}:{port} 超时（>6s）")
    except OSError as exc:
        return ProxyTestResponse(
            ok=False,
            message=f"无法连接代理 {host}:{port}: {redact_sensitive_text(str(exc))}",
        )


@router.post("/digest/send", response_model=AIConfigSaveResponse)
async def trigger_daily_digest(current_user: User = Depends(get_current_user)):
    del current_user
    try:
        from backend.services.push_notifications import send_daily_digest

        settings = await asyncio.to_thread(get_config_service().get_global_settings)
        res = await send_daily_digest(settings, force=True)
        return AIConfigSaveResponse(
            success=True,
            message=f"已发送 {res.get('date')} 每日汇总（成功 {res.get('success', 0)} / 失败 {res.get('failed', 0)}）",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc)))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"发送每日汇总失败: {redact_sensitive_text(str(exc))}",
        )


class TelegramConfigRequest(BaseModel):
    api_id: str = Field(..., min_length=1, max_length=32)
    api_hash: str = Field(..., min_length=1, max_length=128)


class TelegramConfigResponse(BaseModel):
    api_id: str
    api_hash: str
    is_custom: bool
    default_api_id: str
    default_api_hash: str


class TelegramConfigSaveResponse(BaseModel):
    success: bool
    message: str


@router.get("/telegram", response_model=TelegramConfigResponse)
def get_telegram_config(current_user: User = Depends(get_current_user)):
    try:
        config = get_config_service().get_telegram_config()
        service = get_config_service()
        return TelegramConfigResponse(
            api_id=config.get("api_id", ""),
            api_hash=config.get("api_hash", ""),
            is_custom=bool(config.get("is_custom", False)),
            default_api_id=service.DEFAULT_TG_API_ID,
            default_api_hash=service.DEFAULT_TG_API_HASH,
        )
    except Exception as e:
        logger.exception("Failed to read Telegram config")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read Telegram config: {redact_sensitive_text(str(e))}",
        )


@router.post("/telegram", response_model=TelegramConfigSaveResponse)
def save_telegram_config(
    request: TelegramConfigRequest, current_user: User = Depends(get_current_user)
):
    try:
        if not request.api_id or not request.api_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="api_id and api_hash are required",
            )
        clean_api_id = str(request.api_id).strip()
        if not clean_api_id.isdigit() or int(clean_api_id) <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="api_id 必须为正整数",
            )

        success = get_config_service().save_telegram_config(
            api_id=clean_api_id,
            api_hash=str(request.api_hash).strip(),
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save Telegram config",
            )
        return TelegramConfigSaveResponse(success=True, message="Telegram config saved")
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to save Telegram config")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save Telegram config: {redact_sensitive_text(str(e))}",
        )


@router.delete("/telegram", response_model=TelegramConfigSaveResponse)
def reset_telegram_config(current_user: User = Depends(get_current_user)):
    try:
        get_config_service().reset_telegram_config()
        return TelegramConfigSaveResponse(success=True, message="Telegram config reset")
    except Exception as e:
        logger.exception("Failed to reset Telegram config")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to reset Telegram config: {redact_sensitive_text(str(e))}",
        )


# ============ 配置快照与一键回滚 ============


class ConfigSnapshotItem(BaseModel):
    id: str
    label: str = ""
    created_at: str
    size_bytes: int = 0
    workflows_count: int = 0
    sign_tasks_count: int = 0
    monitor_tasks_count: int = 0


class CreateSnapshotRequest(BaseModel):
    label: Optional[str] = Field(default="", max_length=120)


class DeleteSnapshotResponse(BaseModel):
    success: bool
    message: str


@router.get("/backups", response_model=list[ConfigSnapshotItem])
def list_config_backups(current_user: User = Depends(get_current_user)):
    del current_user
    try:
        rows = get_config_service().list_config_snapshots()
        return [ConfigSnapshotItem(**row) for row in rows]
    except Exception as exc:
        logger.exception("Failed to list snapshots")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list snapshots: {redact_sensitive_text(str(exc))}",
        )


@router.post("/backups", response_model=ConfigSnapshotItem)
def create_config_backup(
    request: Optional[CreateSnapshotRequest] = None,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        label = request.label if request and request.label else ""
        item = get_config_service().create_config_snapshot(label=label)
        return ConfigSnapshotItem(**item)
    except Exception as exc:
        logger.exception("Failed to create snapshot")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create snapshot: {redact_sensitive_text(str(exc))}",
        )


@router.post("/backups/{snapshot_id}/restore", response_model=ImportAllResponse)
async def restore_config_backup(
    snapshot_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        result = await asyncio.to_thread(
            get_config_service().restore_config_snapshot, snapshot_id
        )
        from backend.scheduler import sync_jobs

        _clear_sign_task_cache()
        await sync_jobs()
        try:
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().restart_from_tasks()
        except Exception:
            pass

        return ImportAllResponse(
            signs_imported=int(result.get("signs_imported", 0)),
            signs_skipped=int(result.get("signs_skipped", 0)),
            monitors_imported=int(result.get("monitors_imported", 0)),
            monitors_skipped=int(result.get("monitors_skipped", 0)),
            workflows_imported=int(result.get("workflows_imported", 0)),
            workflows_skipped=int(result.get("workflows_skipped", 0)),
            settings_imported=int(result.get("settings_imported", 0)),
            errors=[redact_sensitive_text(str(item)) for item in result.get("errors", [])],
            message=f"已回滚至快照 {snapshot_id}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc)))
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SNAPSHOT_NOT_FOUND")
    except Exception as exc:
        logger.exception("Failed to restore snapshot")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to restore snapshot: {redact_sensitive_text(str(exc))}",
        )


@router.delete("/backups/{snapshot_id}", response_model=DeleteSnapshotResponse)
def delete_config_backup(
    snapshot_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        ok = get_config_service().delete_config_snapshot(snapshot_id)
        if not ok:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SNAPSHOT_NOT_FOUND")
        return DeleteSnapshotResponse(success=True, message=f"已删除快照 {snapshot_id}")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc)))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Failed to delete snapshot")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete snapshot: {redact_sensitive_text(str(exc))}",
        )


class SqliteBackupItem(BaseModel):
    filename: str
    size_bytes: int
    modified_at: str


class SqliteBackupCreateResponse(BaseModel):
    success: bool
    created: Optional[SqliteBackupItem] = None
    items: list[SqliteBackupItem] = []


@router.get("/db-backups", response_model=list[SqliteBackupItem])
def get_sqlite_backups(current_user: User = Depends(get_current_user)):
    del current_user
    from backend.core.database import list_sqlite_backups

    return [SqliteBackupItem(**it) for it in list_sqlite_backups()]


@router.post("/db-backups", response_model=SqliteBackupCreateResponse)
def trigger_sqlite_backup(
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    from backend.core.database import backup_sqlite_database, list_sqlite_backups
    from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter

    get_rate_limiter().hit(
        scope="config.db_backup",
        key=compose_rate_limit_key(http_request, str(current_user.id)),
        max_attempts=6,
        window_seconds=300,
        block_seconds=300,
        detail="数据库热备过于频繁，请稍后再试",
    )
    created_path = backup_sqlite_database(max_backups=7)
    items = [SqliteBackupItem(**it) for it in list_sqlite_backups()]
    created_item = next((it for it in items if created_path and it.filename == created_path.name), None)
    return SqliteBackupCreateResponse(
        success=created_path is not None,
        created=created_item,
        items=items,
    )


class SqliteBackupRestoreResponse(BaseModel):
    success: bool
    restored: str
    safety_backup: Optional[str] = None
    items: list[SqliteBackupItem] = []


@router.delete("/db-backups/{filename}")
def remove_sqlite_backup(
    filename: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.core.database import delete_sqlite_backup, list_sqlite_backups

    try:
        removed = delete_sqlite_backup(filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="数据库热备文件不存在")
    return {
        "success": True,
        "filename": filename,
        "items": [SqliteBackupItem(**it) for it in list_sqlite_backups()],
    }


@router.post("/db-backups/{filename}/restore", response_model=SqliteBackupRestoreResponse)
def restore_sqlite_db_backup(
    filename: str,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    from backend.core.database import list_sqlite_backups, restore_sqlite_backup
    from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter

    get_rate_limiter().hit(
        scope="config.db_restore",
        key=compose_rate_limit_key(http_request, str(current_user.id)),
        max_attempts=3,
        window_seconds=300,
        block_seconds=300,
        detail="数据库恢复操作过于频繁，请稍后再试",
    )
    try:
        res = restore_sqlite_backup(filename)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc
    try:
        from backend.services.workflows import get_workflow_service

        get_workflow_service().rebuild_history_index()
    except Exception as exc:
        import logging

        logging.getLogger("backend.config").warning(
            "Workflow history index rebuild after DB restore failed: %s", exc
        )
    return SqliteBackupRestoreResponse(
        success=True,
        restored=str(res.get("restored") or filename),
        safety_backup=res.get("safety_backup"),
        items=[SqliteBackupItem(**it) for it in list_sqlite_backups()],
    )


@router.post("/db-backups/rebuild-index")
def rebuild_workflow_history_index_route(current_user: User = Depends(get_current_user)):
    del current_user
    from backend.services.workflows import get_workflow_service

    indexed_rows = get_workflow_service().rebuild_history_index()
    return {"success": True, "indexed_rows": indexed_rows}


def _build_disaster_backup_zip_bytes() -> tuple[str, bytes]:
    import io
    import json
    import sqlite3
    import tempfile
    import zipfile
    from datetime import datetime, timezone
    from pathlib import Path

    from backend.core.config import get_settings
    from tg_signer import __version__

    settings = get_settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"tg-signpulse-backup-{stamp}.zip"
    included: list[str] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Consistent SQLite online backup (never raw-copy live WAL db)
        db_path = Path(settings.resolve_db_path())
        if db_path.exists() and db_path.is_file():
            with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
                src = sqlite3.connect(str(db_path))
                dst = sqlite3.connect(str(tmp_path))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
                zf.write(tmp_path, arcname="db.sqlite")
                included.append("db.sqlite")
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

        # 2. Workflows definition file (if present, redacted of webhook_secret)
        wf_path = Path(settings.resolve_workdir()) / "workflows" / "workflows.json"
        if wf_path.exists() and wf_path.is_file():
            try:
                raw_wfs = json.loads(wf_path.read_text(encoding="utf-8"))

                def _scrub_wf_list(items: list) -> list:
                    out = []
                    for wf in items:
                        if isinstance(wf, dict):
                            item = dict(wf)
                            item.pop("webhook_secret", None)
                            out.append(item)
                        else:
                            out.append(wf)
                    return out

                scrubbed_payload = None
                if isinstance(raw_wfs, dict) and isinstance(raw_wfs.get("workflows"), list):
                    scrubbed_payload = dict(raw_wfs)
                    scrubbed_payload["workflows"] = _scrub_wf_list(raw_wfs["workflows"])
                elif isinstance(raw_wfs, list):
                    scrubbed_payload = _scrub_wf_list(raw_wfs)
                if scrubbed_payload is not None:
                    zf.writestr(
                        "workflows.json",
                        json.dumps(scrubbed_payload, ensure_ascii=False, indent=2),
                    )
                    included.append("workflows.json")
            except (OSError, json.JSONDecodeError):
                pass

        # 3. Redacted configuration export (zero plaintext secrets or sessions)
        config_json = get_config_service().export_all_configs(include_secrets=False)
        zf.writestr("config_export.json", config_json)
        included.append("config_export.json")

        # 4. Manifest metadata
        manifest = {
            "version": __version__,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": included,
            "redacted": False,
            "contains_db_snapshot": "db.sqlite" in included,
            "workflows_redacted": "workflows.json" in included,
            "config_export_redacted": "config_export.json" in included,
            "excludes_sessions": True,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        included.append("manifest.json")

    return filename, buf.getvalue()


@router.get("/disaster-backup/download")
async def download_disaster_backup(
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    from fastapi.responses import Response

    from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter

    get_rate_limiter().hit(
        scope="config.disaster_backup",
        key=compose_rate_limit_key(http_request, str(current_user.id)),
        max_attempts=6,
        window_seconds=300,
        block_seconds=300,
        detail="灾备包导出过于频繁，请稍后再试",
    )
    filename, zip_bytes = await asyncio.to_thread(_build_disaster_backup_zip_bytes)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, private",
        },
    )


@router.post("/catchup/run")
async def trigger_daily_catchup(
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.services.workflow_modules.catchup import run_daily_catchup_sweep

    return await run_daily_catchup_sweep()


@router.post("/warmup/run")
async def trigger_account_warmup(
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.services.warmup import run_account_warmup_sweep

    return await run_account_warmup_sweep()
