from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.core.auth import get_current_user
from backend.models.user import User
from backend.services.web_chat import get_web_chat_service

router = APIRouter()


class ResolveChatRequest(BaseModel):
    account_name: str
    target: str = Field(..., min_length=1, max_length=256)


class DisconnectRequest(BaseModel):
    account_name: Optional[str] = None


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc))
    raise HTTPException(status_code=500, detail=str(exc) or type(exc).__name__)


def _webchat_disabled() -> None:
    raise HTTPException(
        status_code=410,
        detail="WebChat messaging endpoints have been disabled for security.",
    )


# ============ Active Read-Only Chat Picker & Cleanup Endpoints ============


@router.get("/status")
async def get_web_chat_status(
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return get_web_chat_service().get_status()


@router.get("/folders")
async def list_web_chat_folders(
    account_name: str = Query(..., min_length=1),
    _current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    try:
        return await get_web_chat_service().list_folders(account_name)
    except Exception as exc:
        _raise_http(exc)


@router.get("/dialogs")
async def list_web_chat_dialogs(
    account_name: str = Query(..., min_length=1),
    limit: int = Query(25, ge=1, le=80),
    archived: bool = Query(False),
    folder_id: Optional[int] = Query(None),
    _current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    try:
        return await get_web_chat_service().list_dialogs(
            account_name,
            limit=limit,
            archived=archived,
            folder_id=folder_id,
        )
    except Exception as exc:
        _raise_http(exc)


@router.get("/topics")
async def list_web_chat_topics(
    account_name: str = Query(..., min_length=1),
    chat_id: int = Query(...),
    limit: int = Query(25, ge=1, le=50),
    _current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    try:
        return await get_web_chat_service().list_topics(
            account_name, chat_id, limit=limit
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/resolve")
async def resolve_web_chat_target(
    payload: ResolveChatRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().resolve_chat(
            payload.account_name, payload.target
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/disconnect")
async def disconnect_web_chat(
    payload: Optional[DisconnectRequest] = None,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().disconnect(
            payload.account_name if payload else None
        )
    except Exception as exc:
        _raise_http(exc)


# ============ Retired WebChat Messaging & Media Endpoints (410 Gone) ============


@router.get("/avatar")
@router.get("/messages")
@router.get("/media")
@router.get("/search")
@router.get("/snippets")
async def web_chat_retired_get(_current_user: User = Depends(get_current_user)):
    _webchat_disabled()


@router.post("/send")
@router.post("/click-button")
@router.post("/edit")
@router.post("/mark-read")
@router.post("/archive")
@router.post("/delete")
@router.post("/send-media")
@router.post("/forward")
@router.post("/pin")
@router.post("/mute")
@router.post("/snippets")
async def web_chat_retired_post(_current_user: User = Depends(get_current_user)):
    _webchat_disabled()


@router.delete("/snippets/{snippet_id}")
async def web_chat_retired_delete(
    snippet_id: str,
    _current_user: User = Depends(get_current_user),
):
    del snippet_id
    _webchat_disabled()
