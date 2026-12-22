from __future__ import annotations

import asyncio
import json
import time
from typing import AsyncGenerator, Optional, Set
from weakref import WeakKeyDictionary

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from backend.core.auth import get_current_user
from backend.core.database import get_session_local
from backend.models.task_log import TaskLog

router = APIRouter()

_LOG_SUBSCRIBERS: Set[asyncio.Event] = set()
_SUBSCRIBER_LOOPS: "WeakKeyDictionary[asyncio.Event, asyncio.AbstractEventLoop]" = WeakKeyDictionary()
_MAX_LOG_SUBSCRIBERS = 64
_HEARTBEAT_INTERVAL_SECONDS = 15.0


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
            except RuntimeError:
                pass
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

    async def event_generator():
        async for chunk in _logs_event_stream(request, current_user, since_id=since_id):
            yield chunk

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
