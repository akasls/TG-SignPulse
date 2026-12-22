from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncGenerator, Dict, Optional, Set
from weakref import WeakKeyDictionary

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from backend.core.auth import get_current_user
from backend.core.database import get_session_local
from backend.models.task_log import TaskLog

logger = logging.getLogger("backend.events")

router = APIRouter()
workflow_router = APIRouter()

_LOG_SUBSCRIBERS: Set[asyncio.Event] = set()
_SUBSCRIBER_LOOPS: "WeakKeyDictionary[asyncio.Event, asyncio.AbstractEventLoop]" = WeakKeyDictionary()
_MAX_LOG_SUBSCRIBERS = 64

_WORKFLOW_SUBSCRIBERS: Set[asyncio.Queue[Dict[str, Any]]] = set()
_WORKFLOW_SUBSCRIBER_LOOPS: "WeakKeyDictionary[asyncio.Queue[Dict[str, Any]], asyncio.AbstractEventLoop]" = (
    WeakKeyDictionary()
)
_MAX_WORKFLOW_SUBSCRIBERS = 64
_WORKFLOW_QUEUE_MAXSIZE = 64

_HEARTBEAT_INTERVAL_SECONDS = 15.0


def _enqueue_workflow_event(queue: asyncio.Queue[Dict[str, Any]], payload: Dict[str, Any]) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(payload)
    except asyncio.QueueFull:
        logger.debug("Dropped workflow SSE event because subscriber queue remained full")


def notify_workflow_event(payload: Dict[str, Any]) -> None:
    """Broadcast a workflow status snapshot to all active SSE subscribers (thread-safe, bounded)."""
    if not _WORKFLOW_SUBSCRIBERS:
        return
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    snapshot = dict(payload)
    for queue in list(_WORKFLOW_SUBSCRIBERS):
        target_loop = _WORKFLOW_SUBSCRIBER_LOOPS.get(queue)
        if target_loop is not None and not target_loop.is_closed() and target_loop is not running_loop:
            try:
                target_loop.call_soon_threadsafe(_enqueue_workflow_event, queue, snapshot)
                continue
            except RuntimeError as exc:
                logger.debug("Workflow SSE loop notification skipped: %s", exc)
        _enqueue_workflow_event(queue, snapshot)


def notify_task_log_event() -> None:
    """Wake all active SSE log stream subscribers immediately (thread-safe)."""
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    for event in list(_LOG_SUBSCRIBERS):
        target_loop = _SUBSCRIBER_LOOPS.get(event)
        if target_loop is not None and not target_loop.is_closed() and target_loop is not running_loop:
            try:
                target_loop.call_soon_threadsafe(event.set)
                continue
            except RuntimeError as exc:
                logger.debug("Task log SSE loop wake skipped: %s", exc)
        event.set()


def _fetch_logs_since(last_id: int) -> list[dict]:
    session_local = get_session_local()
    db = session_local()
    try:
        # Select only the projected columns needed by SSE (skipping potentially large TaskLog.output)
        rows = (
            db.query(
                TaskLog.id,
                TaskLog.task_id,
                TaskLog.status,
                TaskLog.started_at,
                TaskLog.finished_at,
            )
            .filter(TaskLog.id > last_id)
            .order_by(TaskLog.id.asc())
            .limit(100)
            .all()
        )
        return [
            {
                "id": row[0],
                "task_id": row[1],
                "status": row[2],
                "started_at": row[3].isoformat(),
                "finished_at": row[4].isoformat() if row[4] else None,
            }
            for row in rows
        ]
    finally:
        db.close()


def _fetch_latest_log_id() -> int:
    session_local = get_session_local()
    db = session_local()
    try:
        latest = db.query(TaskLog.id).order_by(TaskLog.id.desc()).first()
        return int(latest[0]) if latest else 0
    finally:
        db.close()


async def _logs_event_stream(
    request: Request,
    current_user,
    since_id: Optional[int] = None,
) -> AsyncGenerator[bytes, None]:
    del current_user
    if since_id is not None:
        last_id = since_id
    else:
        last_id = await asyncio.to_thread(_fetch_latest_log_id)

    wake_event = asyncio.Event()
    _SUBSCRIBER_LOOPS[wake_event] = asyncio.get_running_loop()
    _LOG_SUBSCRIBERS.add(wake_event)
    last_heartbeat = time.monotonic()
    # Check once immediately when caller explicitly passes since_id
    if since_id is not None:
        wake_event.set()

    try:
        while True:
            if await request.is_disconnected():
                break

            woken = False
            try:
                await asyncio.wait_for(
                    wake_event.wait(), timeout=_HEARTBEAT_INTERVAL_SECONDS
                )
                wake_event.clear()
                woken = True
            except asyncio.TimeoutError:
                woken = False

            if await request.is_disconnected():
                break

            if woken:
                records = await asyncio.to_thread(_fetch_logs_since, last_id)
                if records:
                    for payload in records:
                        last_id = payload["id"]
                        data = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                        yield data.encode("utf-8")
                    last_heartbeat = time.monotonic()
                    continue

            if time.monotonic() - last_heartbeat >= _HEARTBEAT_INTERVAL_SECONDS:
                yield b": keep-alive\n\n"
                last_heartbeat = time.monotonic()
    except asyncio.CancelledError:
        return
    finally:
        _LOG_SUBSCRIBERS.discard(wake_event)
        _SUBSCRIBER_LOOPS.pop(wake_event, None)


@router.get("/logs")
async def logs_events(
    request: Request,
    since_id: Optional[int] = Query(None, ge=0),
    current_user=Depends(get_current_user),
):
    if len(_LOG_SUBSCRIBERS) >= _MAX_LOG_SUBSCRIBERS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="实时日志订阅连接数已达上限，请稍后重试",
        )

    return StreamingResponse(
        _logs_event_stream(request, current_user, since_id=since_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _workflow_event_stream(
    request: Request,
    current_user,
) -> AsyncGenerator[bytes, None]:
    del current_user
    queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=_WORKFLOW_QUEUE_MAXSIZE)
    _WORKFLOW_SUBSCRIBER_LOOPS[queue] = asyncio.get_running_loop()
    _WORKFLOW_SUBSCRIBERS.add(queue)
    try:
        yield b": connected\n\n"
        while True:
            if await request.is_disconnected():
                break
            try:
                payload = await asyncio.wait_for(
                    queue.get(), timeout=_HEARTBEAT_INTERVAL_SECONDS
                )
            except asyncio.TimeoutError:
                if await request.is_disconnected():
                    break
                yield b": keep-alive\n\n"
                continue
            if await request.is_disconnected():
                break
            data = f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            yield data.encode("utf-8")
    except asyncio.CancelledError:
        return
    finally:
        _WORKFLOW_SUBSCRIBERS.discard(queue)
        _WORKFLOW_SUBSCRIBER_LOOPS.pop(queue, None)


@workflow_router.get("/workflows")
async def workflow_events(
    request: Request,
    current_user=Depends(get_current_user),
):
    if len(_WORKFLOW_SUBSCRIBERS) >= _MAX_WORKFLOW_SUBSCRIBERS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="实时工作流订阅连接数已达上限，请稍后重试",
        )

    return StreamingResponse(
        _workflow_event_stream(request, current_user),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
