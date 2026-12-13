from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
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


class ForwardMessageRequest(BaseModel):
    account_name: str
    from_chat_id: int
    message_id: int
    to_chat_id: int


class PinDialogRequest(BaseModel):
    account_name: str
    chat_id: int
    pinned: bool = True


class MuteDialogRequest(BaseModel):
    account_name: str
    chat_id: int
    muted: bool = True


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


_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_SAFE_INLINE_MIMES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/gif",
        "image/webp",
        "video/mp4",
        "video/webm",
        "audio/mpeg",
        "audio/ogg",
        "audio/mp4",
        "audio/wav",
    }
)
_ACTIVE_DANGEROUS_MIMES = frozenset(
    {
        "image/svg+xml",
        "text/html",
        "application/xhtml+xml",
        "application/javascript",
        "text/javascript",
        "text/xml",
        "application/xml",
    }
)


@router.get("/media")
async def download_web_chat_media(
    account_name: str = Query(..., min_length=1),
    chat_id: int = Query(...),
    message_id: int = Query(...),
    download: bool = Query(False),
    _current_user: User = Depends(get_current_user),
) -> Response:
    try:
        data, mime_type, file_name = await get_web_chat_service().download_media(
            account_name, chat_id, message_id
        )
        norm_mime = str(mime_type or "application/octet-stream").split(";", 1)[0].strip().lower()
        safe_inline = (not download) and (norm_mime in _SAFE_INLINE_MIMES)
        disposition = "inline" if safe_inline else "attachment"
        out_mime = "application/octet-stream" if norm_mime in _ACTIVE_DANGEROUS_MIMES else norm_mime
        encoded_name = quote(file_name)
        return Response(
            content=data,
            media_type=out_mime,
            headers={
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{encoded_name}",
                "Cache-Control": "private, max-age=1800",
            },
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/send-media")
async def send_web_chat_media(
    account_name: str = Form(...),
    chat_id: int = Form(...),
    caption: str = Form(""),
    reply_to_message_id: Optional[int] = Form(None),
    topic_id: Optional[int] = Form(None),
    file: UploadFile = File(...),
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = await file.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="上传文件不能超过 10MB（低占用模式限制）",
                )
            chunks.append(chunk)
        content = b"".join(chunks)
        return await get_web_chat_service().send_media(
            account_name,
            chat_id,
            filename=file.filename or "file.bin",
            content=content,
            content_type=file.content_type,
            caption=caption,
            reply_to_message_id=reply_to_message_id,
            topic_id=topic_id,
        )
    except HTTPException:
        raise
    except Exception as exc:
        _raise_http(exc)


@router.post("/forward")
async def forward_web_chat_message(
    payload: ForwardMessageRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().forward_message(
            payload.account_name,
            payload.from_chat_id,
            payload.message_id,
            payload.to_chat_id,
        )
    except Exception as exc:
        _raise_http(exc)


@router.get("/search")
async def search_web_chat_messages(
    account_name: str = Query(..., min_length=1),
    query: str = Query(..., min_length=1, max_length=200),
    chat_id: Optional[int] = Query(None),
    limit: int = Query(20, ge=1, le=50),
    _current_user: User = Depends(get_current_user),
) -> List[Dict[str, Any]]:
    try:
        return await get_web_chat_service().search_messages(
            account_name,
            query,
            chat_id=chat_id,
            limit=limit,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/pin")
async def pin_web_chat_dialog(
    payload: PinDialogRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().set_pin_dialog(
            payload.account_name,
            payload.chat_id,
            pinned=payload.pinned,
        )
    except Exception as exc:
        _raise_http(exc)


@router.post("/mute")
async def mute_web_chat_dialog(
    payload: MuteDialogRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await get_web_chat_service().set_mute_dialog(
            payload.account_name,
            payload.chat_id,
            muted=payload.muted,
        )
    except Exception as exc:
        _raise_http(exc)


# ============ 快捷指令短语 (Quick Phrase Snippets) ============

_DEFAULT_SNIPPETS: List[Dict[str, str]] = [
    {"id": "def_start", "label": "/start", "text": "/start"},
    {"id": "def_checkin", "label": "/checkin", "text": "/checkin"},
    {"id": "def_sign", "label": "签到", "text": "签到"},
    {"id": "def_balance", "label": "/balance", "text": "/balance"},
    {"id": "def_info", "label": "/info", "text": "/info"},
]


class CreateSnippetRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=32)
    text: str = Field(..., min_length=1, max_length=1000)


def _snippets_path():
    from backend.core.config import get_settings

    return get_settings().resolve_workdir() / "web_chat_snippets.json"


def _load_snippets() -> List[Dict[str, str]]:
    import json

    path = _snippets_path()
    if not path.exists():
        return [dict(item) for item in _DEFAULT_SNIPPETS]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            out = []
            for item in raw:
                if isinstance(item, dict) and item.get("id") and item.get("text"):
                    out.append(
                        {
                            "id": str(item["id"])[:40],
                            "label": str(item.get("label") or item["text"])[:32],
                            "text": str(item["text"])[:1000],
                        }
                    )
            return out
    except Exception:
        pass
    return [dict(item) for item in _DEFAULT_SNIPPETS]


def _save_snippets(items: List[Dict[str, str]]) -> None:
    from tg_signer.utils import atomic_write_json

    path = _snippets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, items[:30], indent=2)


@router.get("/snippets")
def list_web_chat_snippets(
    _current_user: User = Depends(get_current_user),
) -> List[Dict[str, str]]:
    return _load_snippets()


@router.post("/snippets", status_code=201)
def create_web_chat_snippet(
    payload: CreateSnippetRequest,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, str]:
    import uuid

    clean_label = payload.label.strip()[:32]
    clean_text = payload.text.strip()[:1000]
    if not clean_label or not clean_text:
        raise HTTPException(status_code=422, detail="快捷指令名称和内容不能为空")
    items = _load_snippets()
    if len(items) >= 30:
        raise HTTPException(status_code=400, detail="最多保存 30 条快捷指令")
    new_item = {
        "id": f"snp_{uuid.uuid4().hex[:8]}",
        "label": clean_label,
        "text": clean_text,
    }
    items.append(new_item)
    _save_snippets(items)
    return new_item


@router.delete("/snippets/{snippet_id}")
def delete_web_chat_snippet(
    snippet_id: str,
    _current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    items = _load_snippets()
    kept = [s for s in items if s.get("id") != snippet_id]
    if len(kept) == len(items):
        raise HTTPException(status_code=404, detail="快捷指令不存在")
    _save_snippets(kept)
    return {"ok": True}
