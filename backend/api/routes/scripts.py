"""Admin-only API routes for local script management, encrypted env vars, and execution."""

from __future__ import annotations

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from backend.core.auth import get_current_user
from backend.core.logging_utils import redact_sensitive_text
from backend.models.user import User
from backend.services.scripts import (
    batch_import_script_envs,
    delete_script_env,
    delete_script_file,
    get_script_run,
    get_scripts_config,
    list_script_envs,
    list_script_files,
    parse_extra_env_text,
    read_script_file,
    run_script_subprocess,
    save_script_file,
    save_scripts_config,
    start_script_run,
    stop_script_run,
    upsert_script_env,
)

router = APIRouter()


class ScriptsConfigUpdateRequest(BaseModel):
    scripts_dir: str = Field("", max_length=500)


class SaveScriptFileRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=300)
    content: str = Field("", max_length=512 * 1024)


class RunScriptRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=300)
    timeout_seconds: float = Field(180.0, ge=5.0, le=1800.0)
    extra_env_text: str = Field("", max_length=16384)


class CreateWorkflowFromScriptRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=300)
    name: Optional[str] = Field(None, max_length=120)
    trigger_mode: str = Field("range")
    schedule_time: str = Field("08:30")
    range_start: str = Field("08:00")
    range_end: str = Field("09:30")
    timeout_seconds: float = Field(180.0, ge=5.0, le=1800.0)
    extra_env_text: str = Field("", max_length=16384)
    enabled: bool = True


class BatchCreateWorkflowsFromScriptsRequest(BaseModel):
    paths: List[str] = Field(..., min_length=1, max_length=200)
    trigger_mode: str = Field("range")
    start_time: str = Field("08:00")
    window_minutes: int = Field(60, ge=10, le=360)
    stagger_minutes: int = Field(5, ge=0, le=60)
    timeout_seconds: float = Field(180.0, ge=5.0, le=1800.0)
    enabled: bool = True


class UpsertScriptEnvRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    value: Optional[str] = Field(None, max_length=65536)
    remark: str = Field("", max_length=200)
    enabled: bool = True


class BatchImportScriptEnvRequest(BaseModel):
    raw_text: str = Field(..., min_length=1, max_length=131072)
    overwrite: bool = True


@router.get("/config")
def api_get_scripts_config(current_user: User = Depends(get_current_user)):
    del current_user
    cfg = get_scripts_config()
    files = list_script_files(include_non_runnable=False)
    envs = list_script_envs(reveal=False)
    return {
        **cfg,
        "script_count": len(files),
        "env_count": len(envs),
    }


@router.put("/config")
def api_update_scripts_config(
    payload: ScriptsConfigUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        cfg = save_scripts_config(scripts_dir=payload.scripts_dir)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    files = list_script_files(include_non_runnable=False)
    envs = list_script_envs(reveal=False)
    return {
        **cfg,
        "script_count": len(files),
        "env_count": len(envs),
    }


@router.get("/files")
def api_list_script_files(
    include_non_runnable: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
):
    del current_user
    cfg = get_scripts_config()
    items = list_script_files(include_non_runnable=include_non_runnable)
    return {
        "scripts_dir": cfg["scripts_dir"],
        "exists": cfg["exists"],
        "items": items,
        "total": len(items),
    }


@router.get("/file")
def api_read_script_file(
    path: str = Query(..., min_length=1, max_length=300),
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        return read_script_file(path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.put("/file")
def api_save_script_file(
    payload: SaveScriptFileRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        return save_script_file(payload.path, payload.content)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/file")
def api_delete_script_file(
    path: str = Query(..., min_length=1, max_length=300),
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        delete_script_file(path)
        return {"ok": True, "path": path}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/upload")
async def api_upload_script_file(
    file: UploadFile = File(...),
    folder: str = Form(""),
    relative_path: str = Form(""),
    current_user: User = Depends(get_current_user),
):
    """Upload a script file into the managed scripts store (preserving optional relative subfolder)."""
    del current_user
    clean_rel = relative_path.strip().replace("\\", "/").lstrip("/")
    if clean_rel:
        rel_path = clean_rel
    else:
        fname = (file.filename or "").replace("\\", "/").split("/")[-1].strip()
        if not fname:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件名不能为空")
        clean_folder = folder.strip().replace("\\", "/").strip("/")
        rel_path = f"{clean_folder}/{fname}" if clean_folder else fname
    raw = await file.read(512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="脚本文件超过 512KB 上限")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持 UTF-8 文本脚本文件") from exc
    try:
        return save_script_file(rel_path, text)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/run")
async def api_run_script_once(
    payload: RunScriptRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        extra_env = parse_extra_env_text(payload.extra_env_text)
        res = await run_script_subprocess(
            payload.path,
            timeout_seconds=payload.timeout_seconds,
            extra_env=extra_env,
        )
        return res
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc


@router.post("/run/start")
def api_start_script_run(
    payload: RunScriptRequest,
    current_user: User = Depends(get_current_user),
):
    """Start an async background script test run (prevents reverse-proxy 504 timeouts)."""
    del current_user
    try:
        extra_env = parse_extra_env_text(payload.extra_env_text)
        return start_script_run(
            payload.path,
            timeout_seconds=payload.timeout_seconds,
            extra_env=extra_env,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc


@router.get("/run/{run_id}")
def api_get_script_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    res = get_script_run(run_id)
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行记录不存在或已过期")
    return res


@router.post("/run/{run_id}/stop")
async def api_stop_script_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    res = await stop_script_run(run_id)
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行记录不存在或已过期")
    return res


@router.post("/batch-create-workflows", status_code=status.HTTP_201_CREATED)
async def api_batch_create_workflows_from_scripts(
    payload: BatchCreateWorkflowsFromScriptsRequest,
    current_user: User = Depends(get_current_user),
):
    """Batch-wrap multiple scripts into staggered scheduled workflows, skipping already-bound scripts."""
    del current_user
    from backend.api.routes.workflows import _sync_all_runtime
    from backend.services.scripts import get_scripts_root, resolve_script_path
    from backend.services.workflows import get_workflow_service

    wf_svc = get_workflow_service()
    existing_paths: set[str] = set()
    for wf in wf_svc.list_workflows():
        for st in wf.get("steps") or []:
            if st.get("type") == "run_script":
                sp = str(st.get("script_path") or "").strip().replace("\\", "/")
                if sp:
                    existing_paths.add(sp)

    # Parse base start HH:MM
    try:
        hh_s, mm_s = str(payload.start_time or "08:00").strip().split(":", 1)
        base_min = max(0, min(23, int(hh_s))) * 60 + max(0, min(59, int(mm_s)))
    except Exception:
        base_min = 8 * 60

    def _fmt_hhmm(total_min: int) -> str:
        m = total_min % (24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}"

    created_items: list[dict] = []
    skipped: list[str] = []
    errors: list[str] = []
    root = get_scripts_root()

    slot = 0
    for raw_p in payload.paths:
        try:
            target = resolve_script_path(raw_p, must_exist=True)
            norm_p = target.relative_to(root).as_posix()
        except Exception as exc:
            errors.append(f"{raw_p}: {exc}")
            continue
        if norm_p in existing_paths:
            skipped.append(norm_p)
            continue

        start_m = base_min + slot * payload.stagger_minutes
        end_m = start_m + payload.window_minutes
        try:
            wf = await asyncio.to_thread(
                wf_svc.create_workflow,
                name=target.stem,
                description=f"本地脚本任务: {norm_p}",
                category="scheduled" if payload.trigger_mode != "manual" else "workflow",
                account_names=["local"],
                target_bot="",
                target_bots=[],
                trigger_mode=payload.trigger_mode,
                schedule_time=_fmt_hhmm(start_m),
                range_start=_fmt_hhmm(start_m),
                range_end=_fmt_hhmm(end_m),
                enabled=payload.enabled,
                steps=[
                    {
                        "type": "run_script",
                        "enabled": True,
                        "script_path": norm_p,
                        "timeout_seconds": payload.timeout_seconds,
                        "extra_env": "",
                        "optional": False,
                    }
                ],
            )
            existing_paths.add(norm_p)
            created_items.append({"id": wf["id"], "name": wf["name"], "path": norm_p})
            slot += 1
        except Exception as exc:
            errors.append(f"{norm_p}: {exc}")

    if created_items:
        await _sync_all_runtime()
    return {
        "created": len(created_items),
        "skipped": len(skipped),
        "items": created_items,
        "errors": errors[:20],
    }


@router.post("/create-workflow", status_code=status.HTTP_201_CREATED)
async def api_create_workflow_from_script(
    payload: CreateWorkflowFromScriptRequest,
    current_user: User = Depends(get_current_user),
):
    """One-click wrap a script inside scripts_dir as a scheduled local workflow."""
    del current_user
    from backend.api.routes.workflows import _sync_all_runtime
    from backend.services.scripts import resolve_script_path
    from backend.services.workflows import get_workflow_service

    try:
        target = resolve_script_path(payload.path, must_exist=True)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    wf_name = (payload.name or "").strip() or target.stem
    try:
        created = await asyncio.to_thread(
            get_workflow_service().create_workflow,
            name=wf_name,
            description=f"本地脚本任务: {payload.path}",
            category="scheduled" if payload.trigger_mode != "manual" else "workflow",
            account_names=["local"],
            target_bot="",
            target_bots=[],
            trigger_mode=payload.trigger_mode,
            schedule_time=payload.schedule_time,
            range_start=payload.range_start,
            range_end=payload.range_end,
            enabled=payload.enabled,
            steps=[
                {
                    "type": "run_script",
                    "enabled": True,
                    "script_path": payload.path,
                    "timeout_seconds": payload.timeout_seconds,
                    "extra_env": payload.extra_env_text,
                    "optional": False,
                }
            ],
        )
        await _sync_all_runtime()
        return created
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/envs")
def api_list_script_envs(current_user: User = Depends(get_current_user)):
    del current_user
    items = list_script_envs(reveal=False)
    return {"items": items, "total": len(items)}


@router.post("/envs", status_code=status.HTTP_201_CREATED)
def api_create_script_env(
    payload: UpsertScriptEnvRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        return upsert_script_env(
            name=payload.name,
            value=payload.value,
            remark=payload.remark,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/envs/batch-import")
def api_batch_import_script_envs(
    payload: BatchImportScriptEnvRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    return batch_import_script_envs(payload.raw_text, overwrite=payload.overwrite)


@router.put("/envs/{env_id}")
def api_update_script_env(
    env_id: str,
    payload: UpsertScriptEnvRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    try:
        return upsert_script_env(
            name=payload.name,
            value=payload.value,
            remark=payload.remark,
            enabled=payload.enabled,
            env_id=env_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/envs/{env_id}")
def api_delete_script_env(
    env_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    ok = delete_script_env(env_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="环境变量不存在")
    return {"ok": True, "id": env_id}
