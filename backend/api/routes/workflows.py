"""Workflow CRUD, execution, history, and real-time log streaming API routes."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from backend.core.auth import authenticate_websocket, get_current_user
from backend.core.logging_utils import redact_sensitive_text
from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter
from backend.services.workflows import (
    get_builtin_templates,
    get_workflow_service,
    match_monitor_message,
)

router = APIRouter()
_ACTIVE_WS_CONNECTIONS: set[int] = set()
_MAX_WORKFLOW_WS_CONNECTIONS = 100


def _hit_workflow_rate_limit(
    http_request: Optional[Request],
    scope: str,
    detail: str,
    *,
    max_attempts: int = 20,
    window_seconds: int = 60,
    block_seconds: int = 120,
) -> None:
    if http_request is None:
        return
    get_rate_limiter().hit(
        scope=scope,
        key=compose_rate_limit_key(http_request),
        max_attempts=max_attempts,
        window_seconds=window_seconds,
        block_seconds=block_seconds,
        detail=detail,
    )


async def _sync_all_runtime() -> None:
    from backend.scheduler import sync_jobs

    await sync_jobs()
    try:
        from backend.services.keyword_monitor import get_keyword_monitor_service

        await get_keyword_monitor_service().restart_from_tasks()
    except Exception:
        pass


class WorkflowCreate(BaseModel):
    name: str = Field(..., description="Workflow name")
    description: str = Field("", description="Optional workflow description")
    category: Optional[str] = Field(None, description="scheduled | monitor | workflow")
    tags: List[str] = Field(default_factory=list, description="Optional workflow #tags for grouping")
    account_names: List[str] = Field(default_factory=lambda: ["*"], description="Target accounts or ['*']")
    account_interval: str = Field("2-5", description="Delay between accounts (seconds or min-max)")
    shuffle_accounts: bool = Field(False, description="Shuffle multi-account execution order per run")
    max_accounts_per_run: int = Field(0, ge=0, le=500, description="Max pending accounts per wave run (0=unlimited)")
    referral_mode: str = Field("off", description="Multi-account mutual-help mode: off | star | ring")
    referral_var: str = Field("ref_link", max_length=32, description="Account variable holding referral code/link")
    auto_reschedule_cooldown: bool = Field(False, description="Auto-reschedule once after parsed Bot cooldown")
    snipe_enabled: bool = Field(False, description="Pre-warm connection 5s early for exact second launch")
    snipe_time: str = Field("", max_length=12, description="Optional HH:MM:SS precision snipe time")
    target_bot: str = Field("", description="Default target bot/chat URL or @username")
    target_bots: Optional[List[str]] = Field(default=None, description="Multiple target bots/chats for batch execution")
    target_interval: str = Field("2-5", description="Delay between targets when multiple targets are configured")
    continue_on_target_error: bool = Field(True, description="Continue to next target if one target fails")
    auto_start_target: bool = Field(False, description="Send /start automatically to target_bot before steps")
    trigger_mode: str = Field("manual", description="manual | daily | range | interval | monitor")
    schedule_time: str = Field("08:00", description="HH:MM for daily mode")
    daily_times: Optional[List[str]] = Field(default=None, description="Optional multiple HH:MM slots for daily mode")
    range_start: str = Field("08:00", description="HH:MM for range mode start")
    range_end: str = Field("09:00", description="HH:MM for range mode end")
    interval_minutes: int = Field(60, ge=5, le=1440, description="Interval minutes for interval mode")
    quiet_hours: str = Field("", max_length=15, description="Optional quiet hours HH:MM-HH:MM")
    schedule_days: List[int] = Field(default_factory=list, description="0=Mon..6=Sun; empty=every day")
    retry_failed_after_minutes: int = Field(0, ge=0, le=120, description="Auto-retry failed accounts once after N minutes (0=off)")
    max_consecutive_failures: int = Field(0, ge=0, le=20, description="Auto-pause workflow after N consecutive failed runs (0=off)")
    webhook_enabled: bool = Field(False, description="Enable signed inbound webhook trigger URL")
    monitor_config: Optional[Dict[str, Any]] = Field(default=None, description="Monitor trigger rules")
    enabled: bool = Field(True, description="Whether scheduled/monitor execution is enabled")
    pinned: bool = Field(False, description="Pin workflow to top of list")
    steps: List[Dict[str, Any]] = Field(..., description="Ordered workflow steps")
    edges: Optional[List[Dict[str, Any]]] = Field(default=None, description="Optional visual canvas edges")


class WorkflowUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[List[str]] = None
    account_names: Optional[List[str]] = None
    account_interval: Optional[str] = None
    shuffle_accounts: Optional[bool] = None
    max_accounts_per_run: Optional[int] = Field(default=None, ge=0, le=500)
    referral_mode: Optional[str] = None
    referral_var: Optional[str] = Field(default=None, max_length=32)
    auto_reschedule_cooldown: Optional[bool] = None
    snipe_enabled: Optional[bool] = None
    snipe_time: Optional[str] = Field(default=None, max_length=12)
    target_bot: Optional[str] = None
    target_bots: Optional[List[str]] = None
    target_interval: Optional[str] = None
    continue_on_target_error: Optional[bool] = None
    auto_start_target: Optional[bool] = None
    trigger_mode: Optional[str] = None
    schedule_time: Optional[str] = None
    daily_times: Optional[List[str]] = None
    range_start: Optional[str] = None
    range_end: Optional[str] = None
    interval_minutes: Optional[int] = Field(default=None, ge=5, le=1440)
    quiet_hours: Optional[str] = Field(default=None, max_length=15)
    schedule_days: Optional[List[int]] = None
    retry_failed_after_minutes: Optional[int] = Field(default=None, ge=0, le=120)
    max_consecutive_failures: Optional[int] = Field(default=None, ge=0, le=20)
    webhook_enabled: Optional[bool] = None
    monitor_config: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None
    pinned: Optional[bool] = None
    steps: Optional[List[Dict[str, Any]]] = None
    edges: Optional[List[Dict[str, Any]]] = None


class WorkflowRunRequest(BaseModel):
    account_names: Optional[List[str]] = None


class MonitorTestRequest(BaseModel):
    sample_text: str = Field(..., min_length=1, max_length=4096)
    is_self: bool = False
    is_bot: bool = False


class MonitorPreviewRequest(BaseModel):
    monitor_config: Dict[str, Any] = Field(default_factory=dict)
    sample_text: str = Field(..., min_length=1, max_length=4096)
    is_self: bool = False
    is_bot: bool = False


class InspectTargetRequest(BaseModel):
    account_name: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1, max_length=256)
    limit: int = Field(3, ge=1, le=8)
    send_start: bool = False


class MigrateLegacyTaskRequest(BaseModel):
    task_name: str = Field(..., min_length=1)
    account_name: Optional[str] = None


class AIGenerateWorkflowRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=1500)
    preferred_category: Optional[str] = Field(default=None, description="scheduled | monitor | workflow")


class NLEditWorkflowRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=1200)
    apply: bool = Field(True, description="Persist changes immediately")


class DryRunWorkflowRequest(BaseModel):
    sample_reply: str = Field("", max_length=4000)
    account_name: str = Field("", max_length=128)
    sample_is_self: bool = False
    sample_is_bot: bool = False


class InstantiateTemplateRequest(BaseModel):
    name: Optional[str] = None
    target_bot: Optional[str] = None
    target_bots: Optional[List[str]] = None
    account_names: Optional[List[str]] = None
    schedule_time: Optional[str] = None
    range_start: Optional[str] = None
    range_end: Optional[str] = None
    keywords: Optional[str] = None
    listen_chats: Optional[str] = None
    enabled: bool = True


class WorkflowBatchActionRequest(BaseModel):
    workflow_ids: List[str] = Field(..., min_length=1, max_length=200)
    action: str = Field(..., description="enable | disable | delete | export")


class StaggerSchedulesRequest(BaseModel):
    gap_minutes: int = Field(5, ge=2, le=60)
    dry_run: bool = Field(False, description="Preview stagger changes without persisting")


class CreateMacroRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    description: str = Field("", max_length=200)
    category: str = Field("workflow")
    steps: List[Dict[str, Any]] = Field(..., min_length=1, max_length=20)


class AutoFixWorkflowRequest(BaseModel):
    patch_id: str = Field(..., min_length=2, max_length=64)


class ImportWorkflowsBatchRequest(BaseModel):
    workflows: List[Dict[str, Any]] = Field(..., min_length=1, max_length=100)
    conflict_mode: str = Field("rename", description="rename | skip | overwrite")


class ImportRecipeRequest(BaseModel):
    recipe: str = Field(..., min_length=10, max_length=32768)
    name: Optional[str] = Field(default=None, max_length=100)
    enabled: bool = False


@router.get("")
async def list_workflows(
    tag: Optional[str] = Query(default=None, max_length=64),
    current_user=Depends(get_current_user),
):
    del current_user
    workflows = await asyncio.to_thread(get_workflow_service().list_workflows)
    if tag is not None and tag.strip():
        needle = tag.strip().lstrip("#").lower()
        if needle:
            workflows = [
                wf
                for wf in workflows
                if any(
                    str(t).strip().lstrip("#").lower() == needle
                    for t in (wf.get("tags") or [])
                )
            ]
    return workflows


@router.get("/templates")
def list_workflow_templates(current_user=Depends(get_current_user)):
    return get_builtin_templates()


@router.post("/from-template/{template_id}", status_code=status.HTTP_201_CREATED)
async def create_workflow_from_template(
    template_id: str,
    payload: Optional[InstantiateTemplateRequest] = Body(default=None),
    current_user=Depends(get_current_user),
):
    del current_user
    templates = {t["id"]: t for t in get_builtin_templates()}
    tpl = templates.get(template_id)
    if not tpl:
        raise HTTPException(status_code=404, detail="模板不存在")
    req = payload or InstantiateTemplateRequest()
    target_bots = req.target_bots if req.target_bots is not None else list(tpl.get("target_bots") or [])
    target_bot = (req.target_bot or "").strip() or (target_bots[0] if target_bots else str(tpl.get("target_bot") or ""))
    if target_bot and not target_bots:
        target_bots = [target_bot]

    mon_cfg = dict(tpl.get("monitor_config") or {}) if tpl.get("monitor_config") else None
    if mon_cfg is not None:
        if req.keywords is not None and req.keywords.strip():
            mon_cfg["keywords"] = req.keywords.strip()
        if req.listen_chats is not None:
            mon_cfg["listen_chats"] = req.listen_chats.strip()

    wf_name = (req.name or "").strip() or str(tpl.get("name_zh") or template_id)
    raw_steps = []
    for raw_step in tpl.get("steps") or []:
        step_copy = dict(raw_step)
        st_type = str(step_copy.get("type") or "")
        if st_type == "switch_target" and not str(step_copy.get("target") or "").strip():
            step_copy["target"] = target_bot or "@SecondBot"
        elif st_type == "join_chat" and not str(step_copy.get("targets") or "").strip():
            if target_bot:
                step_copy["targets"] = target_bot
            else:
                step_copy["auto_extract_from_reply"] = True
        elif st_type == "start_bot" and not str(step_copy.get("targets") or step_copy.get("bot_url") or "").strip():
            step_copy["targets"] = target_bot or "@example_bot"
        raw_steps.append(step_copy)
    try:
        created = await asyncio.to_thread(
            get_workflow_service().create_workflow,
            name=wf_name,
            description=str(tpl.get("description_zh") or ""),
            category=tpl.get("category"),
            account_names=req.account_names or ["*"],
            shuffle_accounts=bool(tpl.get("shuffle_accounts", False)),
            max_accounts_per_run=max(0, min(500, int(tpl.get("max_accounts_per_run") or 0))),
            referral_mode=str(tpl.get("referral_mode") or "off"),
            referral_var=str(tpl.get("referral_var") or "ref_link"),
            auto_reschedule_cooldown=bool(tpl.get("auto_reschedule_cooldown", False)),
            snipe_enabled=bool(tpl.get("snipe_enabled", False)),
            snipe_time=str(tpl.get("snipe_time") or ""),
            target_bot=target_bot,
            target_bots=target_bots,
            auto_start_target=bool(tpl.get("auto_start_target", False)),
            trigger_mode=str(tpl.get("trigger_mode") or "manual"),
            schedule_time=req.schedule_time or str(tpl.get("schedule_time") or "08:00"),
            range_start=req.range_start or str(tpl.get("range_start") or "08:00"),
            range_end=req.range_end or str(tpl.get("range_end") or "09:30"),
            monitor_config=mon_cfg,
            enabled=req.enabled,
            steps=raw_steps,
        )
        await _sync_all_runtime()
        return created
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/test-monitor-preview")
def preview_monitor_rule(
    payload: MonitorPreviewRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        matched = match_monitor_message(
            payload.monitor_config or {},
            payload.sample_text,
            is_self=payload.is_self,
            is_bot=payload.is_bot,
        )
        return {
            "matched": matched is not None,
            "match_info": matched,
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/inspect-target")
async def inspect_workflow_target(
    payload: InspectTargetRequest,
    current_user=Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_workflow_rate_limit(
        http_request,
        "workflow.inspect_target",
        "探测目标会话过于频繁，请稍后再试",
        max_attempts=20,
    )
    try:
        return await get_workflow_service().inspect_target_messages(
            account_name=payload.account_name,
            target=payload.target,
            limit=payload.limit,
            send_start=payload.send_start,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"读取目标会话失败: {redact_sensitive_text(str(exc) or type(exc).__name__)}",
        ) from exc


@router.post("/ai-generate")
async def ai_generate_workflow(
    payload: AIGenerateWorkflowRequest,
    current_user=Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_workflow_rate_limit(
        http_request,
        "workflow.ai_generate",
        "AI 生成工作流过于频繁，请稍后再试",
        max_attempts=20,
    )
    try:
        return await get_workflow_service().generate_workflow_draft(
            payload.prompt,
            preferred_category=payload.preferred_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/macros")
def list_workflow_macros(current_user=Depends(get_current_user)):
    del current_user
    return get_workflow_service().list_macros()


@router.post("/macros", status_code=status.HTTP_201_CREATED)
def create_workflow_macro(
    payload: CreateMacroRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        return get_workflow_service().create_macro(
            name=payload.name,
            description=payload.description,
            category=payload.category,
            steps=payload.steps,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/macros/{macro_id}")
def delete_workflow_macro(
    macro_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        ok = get_workflow_service().delete_macro(macro_id)
        if not ok:
            raise HTTPException(status_code=404, detail="动作宏不存在")
        return {"ok": True, "id": macro_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/schedule-overview")
def get_schedule_overview(current_user=Depends(get_current_user)):
    del current_user
    return get_workflow_service().get_schedule_overview()


@router.post("/stagger-schedules")
async def stagger_workflow_schedules(
    payload: Optional[StaggerSchedulesRequest] = Body(default=None),
    current_user=Depends(get_current_user),
):
    del current_user
    gap = payload.gap_minutes if payload else 5
    dry_run = bool(payload.dry_run) if payload else False
    res = await asyncio.to_thread(
        get_workflow_service().stagger_schedules,
        gap_minutes=gap,
        dry_run=dry_run,
    )
    if not dry_run and res["updated_count"] > 0:
        await _sync_all_runtime()
    return res


@router.post("/import-batch")
async def import_workflows_batch(
    payload: ImportWorkflowsBatchRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        res = await asyncio.to_thread(
            get_workflow_service().import_workflows_batch,
            payload.workflows,
            conflict_mode=payload.conflict_mode,
        )
        if res["imported"] > 0:
            await _sync_all_runtime()
        return res
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/import-recipe", status_code=status.HTTP_201_CREATED)
async def import_workflow_recipe(
    payload: ImportRecipeRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.workflow_modules.recipes import decode_workflow_recipe

    try:
        wf_dict = decode_workflow_recipe(payload.recipe)
        if payload.name and payload.name.strip():
            wf_dict["name"] = payload.name.strip()[:100]
        wf_dict["enabled"] = bool(payload.enabled)
        res = await asyncio.to_thread(
            get_workflow_service().import_workflows_batch,
            [wf_dict],
            conflict_mode="rename",
        )
        if not res.get("created_ids"):
            detail = "; ".join(res.get("errors") or []) or "导入分享口令失败"
            raise ValueError(detail)
        created = get_workflow_service().get_workflow(res["created_ids"][0])
        await _sync_all_runtime()
        return created
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/batch-action")
async def batch_workflow_action(
    payload: WorkflowBatchActionRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        res = await asyncio.to_thread(
            get_workflow_service().batch_action, payload.workflow_ids, payload.action
        )
        if res["action"] in ("enable", "disable", "delete") and res["affected"] > 0:
            await _sync_all_runtime()
        return res
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/migrate-legacy", status_code=status.HTTP_201_CREATED)
async def migrate_legacy_task(
    payload: MigrateLegacyTaskRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.sign_tasks import get_sign_task_service

    legacy = await asyncio.to_thread(
        get_sign_task_service().get_task,
        payload.task_name,
        account_name=payload.account_name,
        aggregate=not bool(payload.account_name),
    )
    if not legacy:
        raise HTTPException(status_code=404, detail="未找到对应的旧版任务")
    try:
        wf = await asyncio.to_thread(get_workflow_service().migrate_legacy_sign_task, legacy)
        await _sync_all_runtime()
        return wf
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workflow(
    payload: WorkflowCreate,
    current_user=Depends(get_current_user),
):
    try:
        wf = await asyncio.to_thread(
            get_workflow_service().create_workflow,
            name=payload.name,
            description=payload.description,
            category=payload.category,
            tags=payload.tags,
            account_names=payload.account_names,
            account_interval=payload.account_interval,
            shuffle_accounts=payload.shuffle_accounts,
            max_accounts_per_run=payload.max_accounts_per_run,
            referral_mode=payload.referral_mode,
            referral_var=payload.referral_var,
            auto_reschedule_cooldown=payload.auto_reschedule_cooldown,
            snipe_enabled=payload.snipe_enabled,
            snipe_time=payload.snipe_time,
            target_bot=payload.target_bot,
            target_bots=payload.target_bots,
            target_interval=payload.target_interval,
            continue_on_target_error=payload.continue_on_target_error,
            auto_start_target=payload.auto_start_target,
            steps=payload.steps,
            edges=payload.edges,
            trigger_mode=payload.trigger_mode,
            schedule_time=payload.schedule_time,
            daily_times=payload.daily_times,
            range_start=payload.range_start,
            range_end=payload.range_end,
            interval_minutes=payload.interval_minutes,
            quiet_hours=payload.quiet_hours,
            schedule_days=payload.schedule_days,
            retry_failed_after_minutes=payload.retry_failed_after_minutes,
            max_consecutive_failures=payload.max_consecutive_failures,
            webhook_enabled=payload.webhook_enabled,
            monitor_config=payload.monitor_config,
            enabled=payload.enabled,
            pinned=payload.pinned,
        )
        await _sync_all_runtime()
        return wf
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.get("/{workflow_id}")
def get_workflow(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    try:
        wf = get_workflow_service().get_workflow(workflow_id)
        if not wf:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return wf
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{workflow_id}")
async def update_workflow(
    workflow_id: str,
    payload: WorkflowUpdate,
    current_user=Depends(get_current_user),
):
    try:
        updated = await asyncio.to_thread(
            get_workflow_service().update_workflow,
            workflow_id,
            name=payload.name,
            description=payload.description,
            category=payload.category,
            tags=payload.tags,
            account_names=payload.account_names,
            account_interval=payload.account_interval,
            shuffle_accounts=payload.shuffle_accounts,
            max_accounts_per_run=payload.max_accounts_per_run,
            referral_mode=payload.referral_mode,
            referral_var=payload.referral_var,
            auto_reschedule_cooldown=payload.auto_reschedule_cooldown,
            snipe_enabled=payload.snipe_enabled,
            snipe_time=payload.snipe_time,
            target_bot=payload.target_bot,
            target_bots=payload.target_bots,
            target_interval=payload.target_interval,
            continue_on_target_error=payload.continue_on_target_error,
            auto_start_target=payload.auto_start_target,
            steps=payload.steps,
            edges=payload.edges,
            trigger_mode=payload.trigger_mode,
            schedule_time=payload.schedule_time,
            daily_times=payload.daily_times,
            range_start=payload.range_start,
            range_end=payload.range_end,
            interval_minutes=payload.interval_minutes,
            quiet_hours=payload.quiet_hours,
            schedule_days=payload.schedule_days,
            retry_failed_after_minutes=payload.retry_failed_after_minutes,
            max_consecutive_failures=payload.max_consecutive_failures,
            webhook_enabled=payload.webhook_enabled,
            monitor_config=payload.monitor_config,
            enabled=payload.enabled,
            pinned=payload.pinned,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="工作流不存在")
        provided_fields = set(payload.model_dump(exclude_none=True).keys())
        if provided_fields != {"pinned"}:
            await _sync_all_runtime()
        return updated
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.post("/{workflow_id}/nl-edit")
async def nl_edit_workflow(
    workflow_id: str,
    payload: NLEditWorkflowRequest,
    current_user=Depends(get_current_user),
    http_request: Request = None,  # type: ignore[assignment]
):
    del current_user
    _hit_workflow_rate_limit(
        http_request,
        "workflow.nl_edit",
        "AI 编排修改过于频繁，请稍后再试",
        max_attempts=20,
    )
    try:
        res = await get_workflow_service().edit_workflow_from_prompt(
            workflow_id,
            payload.prompt,
            apply=payload.apply,
        )
        if not res:
            raise HTTPException(status_code=404, detail="工作流不存在")
        if payload.apply:
            await _sync_all_runtime()
        return res
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{workflow_id}/diagnose")
async def diagnose_workflow(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        report = await asyncio.to_thread(get_workflow_service().diagnose_workflow_failures, workflow_id)
        if not report:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return report
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/auto-fix")
async def auto_fix_workflow(
    workflow_id: str,
    payload: AutoFixWorkflowRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        res = await asyncio.to_thread(
            get_workflow_service().apply_workflow_auto_fix, workflow_id, payload.patch_id
        )
        if not res:
            raise HTTPException(status_code=404, detail="工作流不存在")
        await _sync_all_runtime()
        return res
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{workflow_id}/export")
def export_single_workflow(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        data = get_workflow_service().export_single_workflow(workflow_id)
        if not data:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return data
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{workflow_id}/recipe")
def export_workflow_recipe(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.workflow_modules.recipes import encode_workflow_recipe

    try:
        wf = get_workflow_service().get_workflow(workflow_id)
        if not wf:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return encode_workflow_recipe(wf)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ApplyHealRequest(BaseModel):
    steps: List[Dict[str, Any]] = Field(..., min_length=1)


@router.get("/{workflow_id}/versions")
def list_workflow_versions_route(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    svc = get_workflow_service()
    if svc.get_workflow(workflow_id) is None:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return {"items": svc.list_workflow_versions(workflow_id)}


@router.post("/{workflow_id}/versions/{version_id}/rollback")
async def rollback_workflow_version_route(
    workflow_id: str,
    version_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        wf = get_workflow_service().rollback_workflow_version(workflow_id, version_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if wf is None:
        raise HTTPException(status_code=404, detail="工作流或历史版本不存在")
    await _sync_all_runtime()
    return wf


@router.get("/{workflow_id}/heal-snapshot")
def get_workflow_heal_snapshot(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    wf = get_workflow_service().get_workflow(workflow_id)
    if not wf:
        raise HTTPException(status_code=404, detail="工作流不存在")
    return {
        "workflow_id": workflow_id,
        "consecutive_failures": int(wf.get("consecutive_failures") or 0),
        "snapshot": wf.get("last_failure_snapshot"),
    }


@router.post("/{workflow_id}/heal/propose")
async def propose_workflow_heal(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.workflow_modules.self_heal import generate_heal_proposal

    try:
        return await generate_heal_proposal(get_workflow_service(), workflow_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{workflow_id}/heal/apply")
async def apply_workflow_heal(
    workflow_id: str,
    payload: ApplyHealRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.workflow_modules.self_heal import apply_heal_proposal

    try:
        updated = await asyncio.to_thread(
            apply_heal_proposal, get_workflow_service(), workflow_id, payload.steps
        )
        await _sync_all_runtime()
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{workflow_id}")
async def delete_workflow(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    try:
        deleted = await asyncio.to_thread(get_workflow_service().delete_workflow, workflow_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="工作流不存在")
        await _sync_all_runtime()
        return {"ok": True}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_workflow(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    try:
        cloned = await asyncio.to_thread(get_workflow_service().duplicate_workflow, workflow_id)
        if not cloned:
            raise HTTPException(status_code=404, detail="工作流不存在")
        await _sync_all_runtime()
        return cloned
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/test-monitor")
def test_monitor_rule(
    workflow_id: str,
    payload: MonitorTestRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        wf = get_workflow_service().get_workflow(workflow_id)
        if not wf:
            raise HTTPException(status_code=404, detail="工作流不存在")
        matched = match_monitor_message(
            wf.get("monitor_config") or {},
            payload.sample_text,
            is_self=payload.is_self,
            is_bot=payload.is_bot,
        )
        return {
            "matched": matched is not None,
            "match_info": matched,
        }
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/validate")
async def validate_workflow_health(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        res = await asyncio.to_thread(get_workflow_service().validate_workflow_health, workflow_id)
        if not res:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return res
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/dry-run")
async def dry_run_workflow(
    workflow_id: str,
    payload: Optional[DryRunWorkflowRequest] = Body(default=None),
    current_user=Depends(get_current_user),
):
    del current_user
    req = payload or DryRunWorkflowRequest()
    try:
        res = await asyncio.to_thread(
            get_workflow_service().simulate_workflow_dry_run,
            workflow_id,
            sample_reply=req.sample_reply,
            account_name=req.account_name,
            sample_is_self=req.sample_is_self,
            sample_is_bot=req.sample_is_bot,
        )
        if not res:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return res
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/webhook/rotate")
def rotate_workflow_webhook_secret(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        updated = get_workflow_service().rotate_webhook_secret(workflow_id)
        if not updated:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return updated
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/webhook/{workflow_id}/{webhook_secret}")
async def trigger_workflow_by_webhook(
    workflow_id: str,
    webhook_secret: str,
    request: Request,
):
    """Signed inbound webhook trigger (rate-limited & authenticated before reading body)."""
    import json

    # Fast header guard before reading stream
    raw_len = request.headers.get("content-length", "").strip()
    if raw_len.isdigit() and int(raw_len) > 65536:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Webhook 请求体超过 64KB 上限",
        )

    limiter = get_rate_limiter()
    fail_key = compose_rate_limit_key(request, workflow_id)
    limiter.check_blocked(
        scope="workflow.webhook.auth_fail",
        key=fail_key,
        detail="Webhook 鉴权失败次数过多，请稍后重试",
    )

    svc = get_workflow_service()
    try:
        wf = svc.verify_webhook_secret(workflow_id, webhook_secret)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not wf:
        limiter.hit(
            scope="workflow.webhook.auth_fail",
            key=fail_key,
            max_attempts=10,
            window_seconds=300,
            block_seconds=900,
            detail="Webhook 鉴权失败次数过多，请稍后重试",
        )
        raise HTTPException(status_code=403, detail="Webhook 密钥无效或未开启")

    limiter.reset("workflow.webhook.auth_fail", fail_key)
    limiter.hit(
        scope="workflow.webhook.trigger",
        key=str(wf.get("id") or workflow_id),
        max_attempts=30,
        window_seconds=60,
        block_seconds=60,
        detail="Webhook 触发过于频繁，请 1 分钟后再试",
    )

    if not wf.get("enabled", True):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="工作流已暂停或处于熔断状态，请先启用后再触发",
        )

    # Read and validate body strictly after authentication succeeds
    raw_body = await request.body()
    if len(raw_body) > 65536:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Webhook 请求体超过 64KB 上限",
        )

    payload: Optional[Dict[str, Any]] = None
    if raw_body and raw_body.strip():
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                payload = parsed
        except (UnicodeDecodeError, json.JSONDecodeError):
            # Allow plain-text / non-JSON webhook pings without failing 422
            payload = {"raw": raw_body.decode("utf-8", errors="replace")[:2000]}

    extra_vars: Dict[str, str] = {}
    if isinstance(payload, dict):
        serialized = json.dumps(payload, ensure_ascii=False)
        extra_vars["webhook_payload"] = serialized[:2000]
        for k, v in list(payload.items())[:25]:
            key = str(k or "").strip()
            if key and len(key) <= 32:
                extra_vars[f"webhook.{key}"] = str(v if v is not None else "")[:500]
    try:
        status_obj = await svc.start_workflow_run(
            workflow_id,
            extra_vars=extra_vars,
        )
        return {"ok": True, "workflow_id": workflow_id, "run": status_obj}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/run/retry-failed")
async def retry_failed_workflow_accounts(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        return await get_workflow_service().retry_failed_accounts(workflow_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{workflow_id}/run/start")
async def start_workflow_run(
    workflow_id: str,
    payload: Optional[WorkflowRunRequest] = Body(default=None),
    current_user=Depends(get_current_user),
):
    try:
        account_names = payload.account_names if payload else None
        return await get_workflow_service().start_workflow_run(
            workflow_id,
            account_names=account_names,
        )
    except ValueError as exc:
        detail = str(exc)
        code = 404 if "不存在" in detail else 400
        raise HTTPException(status_code=code, detail=detail) from exc


@router.post("/{workflow_id}/run/stop")
async def stop_workflow_run(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    try:
        return await get_workflow_service().stop_workflow_run(workflow_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{workflow_id}/run/status")
async def get_workflow_run_status(
    workflow_id: str,
    current_user=Depends(get_current_user),
):
    try:
        return get_workflow_service().get_run_status(workflow_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{workflow_id}/history")
def get_workflow_history(
    workflow_id: str,
    limit: int = Query(20, ge=1, le=100),
    current_user=Depends(get_current_user),
):
    try:
        wf = get_workflow_service().get_workflow(workflow_id)
        if not wf:
            raise HTTPException(status_code=404, detail="工作流不存在")
        return get_workflow_service().get_history(workflow_id, limit=limit)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.websocket("/ws/{workflow_id}")
async def workflow_logs_ws(
    websocket: WebSocket,
    workflow_id: str,
    ticket: Optional[str] = Query(default=None),
):
    from backend.core.database import get_session_local

    if len(_ACTIVE_WS_CONNECTIONS) >= _MAX_WORKFLOW_WS_CONNECTIONS:
        await websocket.close(code=1013, reason="Too many active log streams")
        return

    with get_session_local()() as db:
        user = await authenticate_websocket(websocket, db, ticket=ticket)
    if not user:
        return
    try:
        from backend.utils.names import validate_storage_name

        workflow_id = validate_storage_name(workflow_id, field_name="workflow_id")
    except ValueError:
        await websocket.close(code=1008, reason="Invalid workflow_id")
        return
    ws_id = id(websocket)
    _ACTIVE_WS_CONNECTIONS.add(ws_id)
    wf_svc = get_workflow_service()
    update_event = wf_svc.subscribe_run_updates(workflow_id)
    last_log_idx = 0
    last_snapshot_sig = None
    seen_activity = False
    connected_at = asyncio.get_running_loop().time()

    try:
        while True:
            run_status = wf_svc.get_run_status(workflow_id)
            logs = run_status.get("logs") or []
            state = run_status.get("state", "idle")
            queue_position = int(run_status.get("queue_position") or 0) if state == "queued" else 0
            is_running = state in ("running", "queued")
            if is_running or bool(logs):
                seen_activity = True

            snapshot_sig = (
                state,
                queue_position,
                run_status.get("success"),
                run_status.get("success_count"),
                run_status.get("failed_count"),
                run_status.get("current_step_id"),
                run_status.get("failed_step_id"),
                tuple(run_status.get("completed_step_ids") or []),
                tuple(
                    (r.get("account_name"), r.get("status"), r.get("steps_completed"), r.get("error"))
                    for r in run_status.get("account_results", [])
                ),
            )

            if len(logs) > last_log_idx or snapshot_sig != last_snapshot_sig:
                new_logs = logs[last_log_idx:]
                await websocket.send_json(
                    {
                        "type": "update",
                        "logs": new_logs,
                        "state": state,
                        "queue_position": queue_position,
                        "is_running": is_running,
                        "success": run_status.get("success"),
                        "total_accounts": run_status.get("total_accounts", 0),
                        "success_count": run_status.get("success_count", 0),
                        "failed_count": run_status.get("failed_count", 0),
                        "duration_ms": run_status.get("duration_ms"),
                        "current_step_id": run_status.get("current_step_id"),
                        "failed_step_id": run_status.get("failed_step_id"),
                        "completed_step_ids": list(run_status.get("completed_step_ids") or []),
                        "account_results": run_status.get("account_results", []),
                    }
                )
                last_log_idx = len(logs)
                last_snapshot_sig = snapshot_sig

            if (
                not is_running
                and last_log_idx >= len(logs)
                and (seen_activity or asyncio.get_running_loop().time() - connected_at >= 15)
            ):
                await websocket.send_json(
                    {
                        "type": "done",
                        "state": state,
                        "is_running": False,
                        "success": run_status.get("success"),
                        "duration_ms": run_status.get("duration_ms"),
                        "failed_step_id": run_status.get("failed_step_id"),
                        "completed_step_ids": list(run_status.get("completed_step_ids") or []),
                    }
                )
                break

            update_event.clear()
            try:
                await asyncio.wait_for(update_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        wf_svc.unsubscribe_run_updates(workflow_id, update_event)
        _ACTIVE_WS_CONNECTIONS.discard(ws_id)
        try:
            await websocket.close()
        except Exception:
            pass
