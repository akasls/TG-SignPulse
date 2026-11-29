from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from backend.core.auth import get_current_user
from backend.models.user import User
from backend.services.web_chat import get_web_chat_service

router = APIRouter()


class ResolveChatRequest(BaseModel):
    account_name: str
    target: str = Field(..., min_length=1, max_length=256)


class SendMessageRequest(BaseModel):
    account_name: str
    chat_id: int
    text: str = Field(..., min_length=1, max_length=4096)
    reply_to_message_id: Optional[int] = None
    topic_id: Optional[int] = None


class ClickButtonRequest(BaseModel):
    account_name: str
    chat_id: int
    message_id: int
    callback_data: str


class EditMessageRequest(BaseModel):
    account_name: str
    chat_id: int
    message_id: int
    text: str = Field(..., min_length=1, max_length=4096)


class MarkReadRequest(BaseModel):
    account_name: str
    chat_id: int
    read: bool = True
    max_id: int = 0


class ArchiveChatRequest(BaseModel):
    account_name: str
    chat_id: int
    archived: bool = True


class DeleteMessageRequest(BaseModel):
    account_name: str
    chat_id: int
    message_id: int
    revoke: bool = True


class DisconnectRequest(BaseModel):
    account_name: Optional[str] = None


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc))
    raise HTTPException(status_code=500, detail=str(exc) or type(exc).__name__)


@router.get("/status")
async def get_web_chat_status(_current_user: User = Depends(get_current_user)) -> Dict[str, Any]:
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


@router.get("/avatar")
async def get_web_chat_avatar(
    account_name: str = Query(..., min_length=1),
    file_id: str = Query(..., min_length=1, max_length=256),
    _current_user: User = Depends(get_current_user),
) -> Response:
    try:
        data = await get_web_chat_service().get_avatar(account_name, file_id)
        if not data:
            raise HTTPException(status_code=404, detail="Avatar not found")
        return Response(
            content=data,
            media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=3600"},
        )
    except HTTPException:
        raise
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
        return await get_web_chat_service().list_topics(account_name, chat_id, limit=limit)
    except Exception as exc:
        _raise_http(exc)


@router.post("/resolve")
async def resolve_web_chat_target(
    payload: ResolveChatRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().resolve_chat(payload.account_name, payload.target)
    except Exception as exc:
        _raise_http(exc)


@router.get("/messages")
async def get_web_chat_messages(
    account_name: str = Query(..., min_length=1),
    chat_id: int = Query(...),
    limit: int = Query(20, ge=1, le=60),
    before_id: Optional[int] = Query(None),
    after_id: Optional[int] = Query(None),
    topic_id: Optional[int] = Query(None),
    mark_read: bool = Query(False),
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().get_messages(
            account_name,
            chat_id,
            limit=limit,
            before_id=before_id,
            after_id=after_id,
            topic_id=topic_id,
            mark_read=mark_read,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/send")
async def send_web_chat_message(
    payload: SendMessageRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().send_message(
            payload.account_name,
            payload.chat_id,
            payload.text,
            reply_to_message_id=payload.reply_to_message_id,
            topic_id=payload.topic_id,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/click-button")
async def click_web_chat_button(
    payload: ClickButtonRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().click_button(
            payload.account_name,
            payload.chat_id,
            payload.message_id,
            payload.callback_data,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/edit")
async def edit_web_chat_message(
    payload: EditMessageRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().edit_message(
            payload.account_name,
            payload.chat_id,
            payload.message_id,
            payload.text,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/mark-read")
async def mark_web_chat_read(
    payload: MarkReadRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().mark_read(
            payload.account_name,
            payload.chat_id,
            read=payload.read,
            max_id=payload.max_id,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/archive")
async def archive_web_chat(
    payload: ArchiveChatRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().set_archive(
            payload.account_name,
            payload.chat_id,
            archived=payload.archived,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/delete")
async def delete_web_chat_message(
    payload: DeleteMessageRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().delete_message(
            payload.account_name,
            payload.chat_id,
            payload.message_id,
            revoke=payload.revoke,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/disconnect")
async def disconnect_web_chat(
    payload: Optional[DisconnectRequest] = None,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().disconnect(payload.account_name if payload else None)
    except Exception as exc:
        _raise_http(exc)
