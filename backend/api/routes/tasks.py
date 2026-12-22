from __future__ import annotations

import asyncio
import logging
from pathlib import Path

logger = logging.getLogger("backend.tasks")

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy.orm import Session

from backend.core.auth import authenticate_websocket, get_current_user
from backend.core.config import get_settings
from backend.core.database import get_db
from backend.models.account import Account
from backend.models.task_log import TaskLog
from backend.scheduler import sync_jobs
from backend.schemas.task import TaskCreate, TaskOut, TaskUpdate
from backend.schemas.task_log import TaskLogOut
from backend.services import tasks as task_service

router = APIRouter()


@router.get("", response_model=list[TaskOut])
def list_tasks(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return task_service.list_tasks(db)


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    account = db.query(Account).filter(Account.id == payload.account_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    task = task_service.create_task(
        db,
        name=payload.name,
        cron=payload.cron,
        enabled=payload.enabled,
        account_id=payload.account_id,
    )
    await sync_jobs()
    return task


@router.get("/{task_id}", response_model=TaskOut)
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.put("/{task_id}", response_model=TaskOut)
async def update_task(
    task_id: int,
    payload: TaskUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if payload.account_id is not None:
        account = db.query(Account).filter(Account.id == payload.account_id).first()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found")
    updated = task_service.update_task(
        db,
        task,
        name=payload.name,
        cron=payload.cron,
        enabled=payload.enabled,
        account_id=payload.account_id,
    )
    await sync_jobs()
    return updated


@router.delete("/{task_id}", status_code=status.HTTP_200_OK)
async def delete_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    task_service.delete_task(db, task)
    await sync_jobs()
    return {"ok": True}


@router.post("/{task_id}/run", response_model=TaskLogOut)
async def run_task(
    task_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    log = await task_service.run_task_once(db, task)
    return log


@router.get("/{task_id}/logs", response_model=list[TaskLogOut])
def list_logs(
    task_id: int,
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    task = task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    logs = task_service.list_task_logs(db, task_id, limit=limit)
    return logs


@router.websocket("/ws/{task_id}")
async def task_logs_ws(
    websocket: WebSocket,
    task_id: int,
    ticket: str | None = Query(None),
):
    """
    WebSocket 实时推送数据库任务日志（支持单次票据或首帧鉴权，避免 URL 泄露 JWT）
    """
    from backend.core.database import get_session_local

    with get_session_local()() as db:
        user = await authenticate_websocket(websocket, db, ticket=ticket)
    if not user:
        return

    last_idx = 0
    try:
        while True:
            # 获取当前所有日志
            active_logs = task_service.get_active_logs(task_id)

            # 如果有新内容，则推送
            if len(active_logs) > last_idx:
                new_logs = active_logs[last_idx:]
                await websocket.send_json(
                    {
                        "type": "logs",
                        "data": new_logs,
                        "is_running": task_service.is_task_running(task_id),
                    }
                )
                last_idx = len(active_logs)

            # 如果任务已结束且日志已推完
            if not task_service.is_task_running(task_id) and last_idx >= len(
                active_logs
            ):
                await websocket.send_json({"type": "done", "is_running": False})
                break

            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.warning("WS Error for Task %s: %s", task_id, e)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


@router.get("/logs/{log_id}/output")
def get_log_output(
    log_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """获取任务日志的完整输出文件内容"""
    log = db.query(TaskLog).filter(TaskLog.id == log_id).first()
    if not log:
        raise HTTPException(status_code=404, detail="Log not found")

    if not log.log_path:
        return {"output": log.output or "No detailed log file available."}

    settings = get_settings()
    logs_dir = settings.resolve_logs_dir().resolve()
    target_path = Path(log.log_path).resolve()

    try:
        target_path.relative_to(logs_dir)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access to log file outside logs directory is forbidden",
        )

    if not target_path.exists() or not target_path.is_file():
        return {"output": log.output or "No detailed log file available."}

    try:
        max_chars = 2 * 1024 * 1024  # Cap single log read at 2 MiB to protect memory
        with open(target_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(max_chars + 1)
        if len(content) > max_chars:
            content = content[:max_chars] + "\n... [truncated]"
        return {"output": content}
    except Exception as e:
        raise HTTPException(
            status_code=500, detail=f"Failed to read log file: {str(e)}"
        )
