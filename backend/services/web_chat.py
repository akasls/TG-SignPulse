"""
超轻量级 Telegram 网页聊天服务（按需连接、零后台常驻）
专为低配 VPS 设计：
- 严控最多仅保持 1 个活跃会话连接（切换账号立即断开上一个并回收内存）
- 启用 no_updates=True，不拉取全账号所有群组/频道的后台推送流，避免 CPU/内存暴涨
- 90 秒无操作自动断开连接并调用 trim_memory()，闲时内存与 CPU 占用归零
- 不在服务器磁盘缓存图片/视频/历史消息数据库，仅传输精简文本与按钮元数据
- 与签到任务/工作流共享账号锁，不冲突、不抢占
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import io
import logging
import mimetypes
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.config import get_settings
from backend.utils.account_locks import get_account_lock
from backend.utils.memory import trim_memory
from backend.utils.names import validate_storage_name
from backend.utils.proxy import build_proxy_dict
from backend.utils.telegram_links import parse_bot_url
from backend.utils.tg_session import (
    get_account_proxy,
    get_account_session_string,
    get_session_mode,
    load_session_string_file,
)
from tg_signer.core import get_client

logger = logging.getLogger("backend.web_chat")

IDLE_DISCONNECT_SECONDS = 90.0
REAPER_INTERVAL_SECONDS = 15.0
MAX_WEB_CHAT_MEDIA_BYTES = 10 * 1024 * 1024  # 10 MB safety cap for low-RAM VPS
MAX_CACHED_MEDIA_BYTES = 1024 * 1024  # Cache only <= 1 MB previews in tiny LRU


def _extract_media_info(msg: Any) -> Optional[Dict[str, Any]]:
    photo = getattr(msg, "photo", None)
    if photo is not None:
        return {
            "file_name": f"photo_{getattr(msg, 'id', 0)}.jpg",
            "mime_type": "image/jpeg",
            "file_size": int(getattr(photo, "file_size", 0) or 0),
            "is_image": True,
            "can_download": True,
        }
    for attr, default_mime, default_ext, is_img in (
        ("document", "application/octet-stream", "bin", False),
        ("sticker", "image/webp", "webp", True),
        ("animation", "video/mp4", "mp4", False),
        ("video", "video/mp4", "mp4", False),
        ("audio", "audio/mpeg", "mp3", False),
        ("voice", "audio/ogg", "ogg", False),
    ):
        obj = getattr(msg, attr, None)
        if obj is not None:
            mime = str(getattr(obj, "mime_type", None) or default_mime)
            fname = str(getattr(obj, "file_name", None) or f"{attr}_{getattr(msg, 'id', 0)}.{default_ext}")
            fsize = int(getattr(obj, "file_size", 0) or 0)
            img_flag = is_img or mime.startswith("image/")
            return {
                "file_name": fname,
                "mime_type": mime,
                "file_size": fsize,
                "is_image": img_flag,
                "can_download": fsize == 0 or fsize <= MAX_WEB_CHAT_MEDIA_BYTES,
            }
    return None


@dataclass
class _ActiveChatSession:
    account_name: str
    client: Any
    started: bool = False
    me_id: Optional[int] = None
    last_used_at: float = 0.0
    folder_meta: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    folder_raw_peers: Dict[int, List[Any]] = field(default_factory=dict)


def _extract_peer_id(peer: Any) -> Optional[int]:
    if peer is None:
        return None
    if isinstance(peer, int):
        return peer
    try:
        from pyrogram import utils as pyro_utils

        return int(pyro_utils.get_peer_id(peer))
    except Exception:
        pass
    uid = getattr(peer, "user_id", None)
    if uid is not None:
        return int(uid)
    cid = getattr(peer, "chat_id", None)
    if cid is not None:
        return -int(cid)
    chid = getattr(peer, "channel_id", None)
    if chid is not None:
        return -1000000000000 - int(chid)
    return None


def _dialog_matches_folder(dialog: Dict[str, Any], folder: Dict[str, Any]) -> bool:
    chat_id = int(dialog.get("chat_id", 0) or 0)
    if chat_id in folder.get("exclude_chat_ids", []):
        return False
    if chat_id in folder.get("pinned_chat_ids", []) or chat_id in folder.get("include_chat_ids", []):
        return True
    if folder.get("exclude_archived") and dialog.get("is_archived"):
        return False
    if folder.get("exclude_read") and int(dialog.get("unread_count", 0) or 0) <= 0:
        return False
    dtype = str(dialog.get("type") or "").lower()
    if dtype == "bot":
        return bool(folder.get("bots"))
    if dtype == "channel":
        return bool(folder.get("broadcasts"))
    if dtype in ("group", "supergroup"):
        return bool(folder.get("groups"))
    if dtype == "private":
        if dialog.get("is_contact"):
            return bool(folder.get("contacts") or folder.get("non_contacts"))
        return bool(folder.get("non_contacts") or folder.get("contacts"))
    return False


def _detect_media_label(msg: Any) -> Optional[str]:
    if getattr(msg, "photo", None):
        return "photo"
    if getattr(msg, "video", None) or getattr(msg, "video_note", None):
        return "video"
    if getattr(msg, "voice", None):
        return "voice"
    if getattr(msg, "audio", None):
        return "audio"
    if getattr(msg, "sticker", None):
        emoji = getattr(getattr(msg, "sticker", None), "emoji", "") or ""
        return f"sticker:{emoji}" if emoji else "sticker"
    if getattr(msg, "animation", None):
        return "gif"
    if getattr(msg, "document", None):
        fname = getattr(getattr(msg, "document", None), "file_name", "") or ""
        return f"file:{fname[:40]}" if fname else "file"
    if getattr(msg, "poll", None):
        return "poll"
    if getattr(msg, "location", None):
        return "location"
    if getattr(msg, "contact", None):
        return "contact"
    return None


def _chat_type_str(chat: Any) -> str:
    raw_type = getattr(chat, "type", None)
    if raw_type is None:
        return "private"
    val = getattr(raw_type, "value", None) or str(raw_type)
    val = str(val).lower().split(".")[-1]
    return val or "private"


def _chat_display_title(chat: Any) -> str:
    title = getattr(chat, "title", None)
    if title:
        return str(title)
    first = str(getattr(chat, "first_name", None) or "").strip()
    last = str(getattr(chat, "last_name", None) or "").strip()
    full = f"{first} {last}".strip()
    if full:
        return full
    username = getattr(chat, "username", None)
    if username:
        return f"@{username}"
    return str(getattr(chat, "id", "Unknown"))


def _format_iso_date(dt: Any) -> Optional[str]:
    if dt is None:
        return None
    if hasattr(dt, "isoformat"):
        return dt.isoformat()
    return str(dt)


def _is_safe_href(url: str) -> bool:
    low = (url or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://") or low.startswith("tg://")


def _entity_type_name(ent: Any) -> str:
    raw_t = getattr(ent, "type", None)
    if raw_t is None:
        return ""
    val = getattr(raw_t, "name", None) or getattr(raw_t, "value", None) or str(raw_t)
    return str(val).split(".")[-1].upper()


def _render_safe_message_html(text: str, entities: Optional[List[Any]]) -> str:
    """
    Safely render Telegram MessageEntity formatting into XSS-safe HTML.
    Uses Telegram's UTF-16 code-unit offsets and escapes all raw text.
    """
    if not text:
        return ""
    ent_list = list(entities or [])
    if not ent_list:
        # Linkify plain URLs safely even when entities are absent
        escaped = html.escape(text)
        return re.sub(
            r"(https?://[^\s<>&\"']+)",
            lambda m: (
                f'<a href="{m.group(1)}" target="_blank" rel="noopener noreferrer" '
                f'class="tg-link">{m.group(1)}</a>'
            ),
            escaped,
        )

    u16 = text.encode("utf-16-le")
    total_units = len(u16) // 2

    # Build boundary events (supports nested entities cleanly)
    opens: Dict[int, List[tuple[int, str]]] = {}
    closes: Dict[int, List[tuple[int, str]]] = {}

    for idx, ent in enumerate(ent_list):
        etype = _entity_type_name(ent)
        offset = int(getattr(ent, "offset", 0) or 0)
        length = int(getattr(ent, "length", 0) or 0)
        if length <= 0 or offset < 0 or offset >= total_units:
            continue
        end = min(total_units, offset + length)
        if end <= offset:
            continue

        segment_raw = u16[offset * 2 : end * 2].decode("utf-16-le", errors="ignore")
        open_tag = ""
        close_tag = ""

        if etype == "BOLD":
            open_tag, close_tag = "<strong>", "</strong>"
        elif etype == "ITALIC":
            open_tag, close_tag = "<em>", "</em>"
        elif etype == "UNDERLINE":
            open_tag, close_tag = "<u>", "</u>"
        elif etype == "STRIKETHROUGH":
            open_tag, close_tag = "<s>", "</s>"
        elif etype == "CODE":
            open_tag, close_tag = '<code class="tg-code">', "</code>"
        elif etype == "PRE":
            open_tag, close_tag = '<pre class="tg-pre"><code>', "</code></pre>"
        elif etype == "BLOCKQUOTE":
            open_tag, close_tag = '<blockquote class="tg-quote">', "</blockquote>"
        elif etype == "SPOILER":
            open_tag, close_tag = '<span class="tg-spoiler" data-spoiler="1">', "</span>"
        elif etype == "TEXT_LINK":
            href = str(getattr(ent, "url", "") or "").strip()
            if _is_safe_href(href):
                safe_href = html.escape(href, quote=True)
                open_tag = f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" class="tg-link">'
                close_tag = "</a>"
        elif etype == "URL":
            href = segment_raw.strip()
            if href and not href.lower().startswith(("http://", "https://", "tg://")):
                href = f"https://{href}"
            if _is_safe_href(href):
                safe_href = html.escape(href, quote=True)
                open_tag = f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" class="tg-link">'
                close_tag = "</a>"
        elif etype == "BOT_COMMAND":
            cmd_attr = html.escape(segment_raw.strip(), quote=True)
            open_tag = f'<button type="button" class="tg-cmd" data-cmd="{cmd_attr}">'
            close_tag = "</button>"
        elif etype in ("MENTION", "HASHTAG", "CASHTAG", "TEXT_MENTION"):
            open_tag, close_tag = '<span class="tg-mention">', "</span>"

        if open_tag and close_tag:
            # Longer spans open first and close last
            opens.setdefault(offset, []).append((-length * 1000 + idx, open_tag))
            closes.setdefault(end, []).append((length * 1000 - idx, close_tag))

    points = sorted(set([0, total_units] + list(opens.keys()) + list(closes.keys())))
    out: List[str] = []
    for i, pos in enumerate(points):
        if pos in closes:
            for _, tag in sorted(closes[pos]):
                out.append(tag)
        if pos in opens:
            for _, tag in sorted(opens[pos]):
                out.append(tag)
        if i + 1 < len(points):
            nxt = points[i + 1]
            if nxt > pos:
                chunk = u16[pos * 2 : nxt * 2].decode("utf-16-le", errors="ignore")
                out.append(html.escape(chunk))

    return "".join(out)


def _serialize_message(msg: Any, me_id: Optional[int] = None) -> Dict[str, Any]:
    from_user = getattr(msg, "from_user", None)
    sender_chat = getattr(msg, "sender_chat", None)
    sender_id = getattr(from_user, "id", None) if from_user is not None else getattr(sender_chat, "id", None)
    is_out = bool(getattr(msg, "outgoing", False))
    if not is_out and from_user is not None:
        is_out = bool(getattr(from_user, "is_self", False))
    if not is_out and me_id is not None and sender_id is not None:
        is_out = int(sender_id) == int(me_id)

    sender_name = ""
    if from_user is not None:
        first = str(getattr(from_user, "first_name", None) or "").strip()
        last = str(getattr(from_user, "last_name", None) or "").strip()
        sender_name = f"{first} {last}".strip() or (
            f"@{getattr(from_user, 'username', '')}" if getattr(from_user, "username", None) else ""
        )
    elif sender_chat is not None:
        sender_name = str(getattr(sender_chat, "title", None) or "")

    raw_text = getattr(msg, "text", None)
    raw_caption = getattr(msg, "caption", None)
    if raw_text is not None:
        text = str(raw_text)
        entities = getattr(msg, "entities", None) or []
    elif raw_caption is not None:
        text = str(raw_caption)
        entities = getattr(msg, "caption_entities", None) or []
    else:
        text = ""
        entities = []
    formatted_html = _render_safe_message_html(text, entities)
    media_type = _detect_media_label(msg)
    media_info = _extract_media_info(msg)

    reply_to = getattr(msg, "reply_to_message", None)
    reply_preview = None
    if reply_to is not None:
        rt_text = str(getattr(reply_to, "text", None) or getattr(reply_to, "caption", None) or "").strip()
        if not rt_text:
            rt_media = _detect_media_label(reply_to)
            rt_text = f"[{rt_media}]" if rt_media else ""
        reply_preview = {
            "id": getattr(reply_to, "id", None),
            "text": rt_text[:80],
        }

    inline_buttons: List[List[Dict[str, Any]]] = []
    reply_keyboard: List[List[str]] = []
    reply_markup = getattr(msg, "reply_markup", None)
    if reply_markup is not None:
        inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
        for row in inline_kb:
            out_row: List[Dict[str, Any]] = []
            for btn in row or []:
                label = str(getattr(btn, "text", "") or "").strip()
                if not label:
                    continue
                cb = getattr(btn, "callback_data", None)
                if isinstance(cb, bytes):
                    cb = cb.decode("utf-8", errors="ignore")
                url = getattr(btn, "url", None)
                web_app = getattr(btn, "web_app", None)
                web_url = getattr(web_app, "url", None) if web_app is not None else None
                out_row.append(
                    {
                        "text": label,
                        "callback_data": str(cb) if cb is not None else None,
                        "url": str(url) if url else (str(web_url) if web_url else None),
                        "is_webapp": bool(web_url),
                    }
                )
            if out_row:
                inline_buttons.append(out_row)

        reply_kb = getattr(reply_markup, "keyboard", None) or []
        for row in reply_kb:
            out_r: List[str] = []
            for btn in row or []:
                label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                if label:
                    out_r.append(label)
            if out_r:
                reply_keyboard.append(out_r)

    return {
        "id": int(getattr(msg, "id", 0) or 0),
        "text": text,
        "formatted_html": formatted_html,
        "media_type": media_type,
        "media_info": media_info,
        "date": _format_iso_date(getattr(msg, "date", None)),
        "is_outgoing": is_out,
        "is_edited": bool(getattr(msg, "edit_date", None)),
        "message_thread_id": getattr(msg, "message_thread_id", None),
        "sender_name": sender_name,
        "reply_to": reply_preview,
        "inline_buttons": inline_buttons,
        "reply_keyboard": reply_keyboard,
    }


def _serialize_topic(topic: Any) -> Dict[str, Any]:
    top_msg = getattr(topic, "top_message", None)
    last_text = ""
    last_date = _format_iso_date(getattr(topic, "date", None))
    if top_msg is not None:
        last_text = str(getattr(top_msg, "text", None) or getattr(top_msg, "caption", None) or "").strip()
        if not last_text:
            media = _detect_media_label(top_msg)
            if media:
                last_text = f"[{media}]"
        last_date = _format_iso_date(getattr(top_msg, "date", None)) or last_date
    if len(last_text) > 80:
        last_text = last_text[:77] + "..."
    return {
        "id": int(getattr(topic, "id", 0) or 0),
        "title": str(getattr(topic, "title", None) or f"话题 #{getattr(topic, 'id', 0)}"),
        "icon_color": str(getattr(topic, "icon_color", None) or ""),
        "unread_count": int(getattr(topic, "unread_count", 0) or 0),
        "is_pinned": bool(getattr(topic, "is_pinned", False)),
        "is_closed": bool(getattr(topic, "is_closed", False)),
        "last_message": last_text,
        "last_message_date": last_date,
    }


def _serialize_dialog(dialog: Any) -> Dict[str, Any]:
    chat = getattr(dialog, "chat", dialog)
    top_msg = getattr(dialog, "top_message", None)
    last_text = ""
    last_date = None
    if top_msg is not None:
        last_text = str(getattr(top_msg, "text", None) or getattr(top_msg, "caption", None) or "").strip()
        if not last_text:
            media = _detect_media_label(top_msg)
            if media:
                last_text = f"[{media}]"
        last_date = _format_iso_date(getattr(top_msg, "date", None))

    if len(last_text) > 90:
        last_text = last_text[:87] + "..."

    folder_id = getattr(dialog, "folder_id", None)
    is_archived = bool(folder_id == 1)
    photo = getattr(chat, "photo", None)
    photo_file_id = str(getattr(photo, "small_file_id", None) or "")

    return {
        "chat_id": int(getattr(chat, "id", 0) or 0),
        "title": _chat_display_title(chat),
        "username": getattr(chat, "username", None) or "",
        "type": _chat_type_str(chat),
        "unread_count": int(getattr(dialog, "unread_messages_count", 0) or 0),
        "is_pinned": bool(getattr(dialog, "is_pinned", False)),
        "is_archived": is_archived,
        "is_contact": bool(getattr(chat, "is_contact", False)),
        "is_forum": bool(getattr(chat, "is_forum", False)),
        "photo_file_id": photo_file_id,
        "last_message": last_text,
        "last_message_date": last_date,
    }


class WebChatService:
    """
    On-demand single-slot Telegram Web Chat manager.
    Guarantees at most 1 live MTProto connection at a time and auto-disconnects
    after IDLE_DISCONNECT_SECONDS of inactivity so VPS idle memory stays ~0 MB.
    """

    def __init__(
        self,
        *,
        client_factory: Optional[Callable[[str], Any]] = None,
        idle_ttl_seconds: Optional[float] = None,
        reaper_interval_seconds: float = REAPER_INTERVAL_SECONDS,
    ):
        self._client_factory = client_factory
        if idle_ttl_seconds is not None:
            self._idle_ttl = max(float(idle_ttl_seconds), 1.0)
        else:
            self._idle_ttl = self._load_configured_idle_ttl()
        self._reaper_interval = max(float(reaper_interval_seconds), 0.1)
        self._active: Optional[_ActiveChatSession] = None
        self._pool_lock = asyncio.Lock()
        self._reaper_task: Optional[asyncio.Task] = None
        # Tiny bounded in-memory thumbnail cache (max 80 small ~5KB thumbs, zero disk I/O)
        self._avatar_cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._avatar_cache_max = 80
        # Tiny bounded in-memory preview cache for <=1MB media (max 20 entries, zero disk I/O)
        self._media_cache: "OrderedDict[str, Tuple[bytes, str, str]]" = OrderedDict()
        self._media_cache_max = 20

    @staticmethod
    def _load_configured_idle_ttl() -> float:
        try:
            from backend.services.config import get_config_service

            val = get_config_service().get_global_settings().get("web_chat_idle_ttl_seconds")
            if val is not None:
                return max(15.0, min(float(val), 1800.0))
        except Exception:
            pass
        return IDLE_DISCONNECT_SECONDS

    def set_idle_ttl(self, seconds: float) -> None:
        self._idle_ttl = max(15.0, min(float(seconds), 1800.0))

    def _get_effective_proxy(self, account_name: str) -> Optional[str]:
        proxy = get_account_proxy(account_name)
        if proxy:
            return proxy
        try:
            from backend.services.config import get_config_service

            global_proxy = get_config_service().get_global_settings().get("global_proxy")
            if isinstance(global_proxy, str) and global_proxy.strip():
                return global_proxy.strip()
        except Exception:
            pass
        return None

    def _build_client(self, account_name: str) -> Any:
        if self._client_factory is not None:
            return self._client_factory(account_name)

        from backend.services.config import get_config_service

        settings = get_settings()
        session_dir = settings.resolve_session_dir().resolve()
        session_dir.mkdir(parents=True, exist_ok=True)
        session_mode = get_session_mode()
        session_string = None
        use_in_memory = False

        if session_mode == "string":
            session_string = get_account_session_string(account_name) or load_session_string_file(
                session_dir, account_name
            )
            if not session_string:
                raise ValueError(f"账号 {account_name} 登录已失效或缺少 session_string，请重新登录")
            use_in_memory = True
        else:
            session_string = load_session_string_file(session_dir, account_name)
            if session_string and os.getenv("SIGN_TASK_FORCE_IN_MEMORY") != "0":
                use_in_memory = True
            else:
                session_file = session_dir / f"{account_name}.session"
                if not session_file.exists():
                    raise ValueError(f"账号 {account_name} Session 文件不存在，请重新登录")
                session_string = None
                use_in_memory = False

        tg_config = get_config_service().get_telegram_config()
        api_id_raw = os.getenv("TG_API_ID") or tg_config.get("api_id")
        api_hash = (os.getenv("TG_API_HASH") or tg_config.get("api_hash") or "").strip()
        try:
            api_id = int(api_id_raw) if api_id_raw is not None else None
        except (TypeError, ValueError):
            api_id = None
        if not api_id or not api_hash:
            raise ValueError("未配置 Telegram API ID 或 API Hash")

        proxy_value = self._get_effective_proxy(account_name)
        proxy_dict = build_proxy_dict(proxy_value) if proxy_value else None

        # Key VPS optimization: no_updates=True prevents background update queue/threads
        return get_client(
            name=f"webchat_{account_name}",
            workdir=session_dir,
            api_id=api_id,
            api_hash=api_hash,
            session_string=session_string,
            in_memory=use_in_memory,
            proxy=proxy_dict,
            no_updates=True,
        )

    def _ensure_reaper(self) -> None:
        if self._reaper_task is not None and not self._reaper_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._reaper_task = loop.create_task(self._reaper_loop())
        except RuntimeError:
            pass

    async def _reaper_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._reaper_interval)
                async with self._pool_lock:
                    if self._active is None:
                        return
                    idle_for = time.monotonic() - self._active.last_used_at
                    if idle_for >= self._idle_ttl:
                        acc = self._active.account_name
                        await self._close_active_unlocked()
                        logger.info("WebChat idle timeout (%.0fs), disconnected %s and freed memory", idle_for, acc)
                        return
        except asyncio.CancelledError:
            pass

    async def _close_active_unlocked(self) -> None:
        session = self._active
        self._active = None
        if session is None:
            return
        client = session.client
        try:
            if session.started:
                stop_fn = getattr(client, "stop", None)
                if callable(stop_fn):
                    await stop_fn()
                elif hasattr(client, "__aexit__"):
                    await client.__aexit__(None, None, None)
        except Exception as exc:
            logger.debug("Ignoring error while closing webchat client %s: %s", session.account_name, exc)
        finally:
            self._avatar_cache.clear()
            trim_memory()

    async def _acquire_session(self, account_name: str) -> _ActiveChatSession:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        async with self._pool_lock:
            if self._active is not None and self._active.account_name == safe_account and self._active.started:
                self._active.last_used_at = time.monotonic()
                return self._active

            # Strict single-slot pool: close any previously active account before opening a new one
            if self._active is not None:
                await self._close_active_unlocked()

            client = self._build_client(safe_account)
            session = _ActiveChatSession(
                account_name=safe_account,
                client=client,
                started=False,
                last_used_at=time.monotonic(),
            )
            try:
                start_fn = getattr(client, "start", None)
                if callable(start_fn):
                    await start_fn()
                elif hasattr(client, "__aenter__"):
                    await client.__aenter__()
                session.started = True
                if hasattr(client, "get_me"):
                    try:
                        me = await client.get_me()
                        session.me_id = getattr(me, "id", None)
                    except Exception:
                        session.me_id = None
            except Exception:
                with contextlib.suppress(Exception):
                    if session.started:
                        stop_fn = getattr(client, "stop", None)
                        if callable(stop_fn):
                            await stop_fn()
                raise

            self._active = session
            self._ensure_reaper()
            return session

    def get_status(self) -> Dict[str, Any]:
        session = self._active
        if session is None or not session.started:
            return {
                "connected": False,
                "active_account": None,
                "idle_seconds": 0,
                "idle_ttl_seconds": int(self._idle_ttl),
            }
        idle = max(0, int(time.monotonic() - session.last_used_at))
        return {
            "connected": True,
            "active_account": session.account_name,
            "idle_seconds": idle,
            "idle_ttl_seconds": int(self._idle_ttl),
        }

    async def disconnect(self, account_name: Optional[str] = None) -> Dict[str, Any]:
        async with self._pool_lock:
            if account_name:
                safe_account = validate_storage_name(account_name, field_name="account_name")
                if self._active is not None and self._active.account_name == safe_account:
                    await self._close_active_unlocked()
            else:
                await self._close_active_unlocked()
        return {"ok": True, **self.get_status()}

    async def shutdown(self) -> None:
        if self._reaper_task is not None and not self._reaper_task.done():
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
        self._reaper_task = None
        async with self._pool_lock:
            await self._close_active_unlocked()

    async def _fetch_folders_unlocked(self, session: _ActiveChatSession) -> List[Dict[str, Any]]:
        """Fetch Telegram native chat folders in 1 lightweight RPC call (no per-peer fetches)."""
        raw_filters: List[Any] = []
        if hasattr(session.client, "get_dialog_filters"):
            raw_filters = list(await session.client.get_dialog_filters() or [])
        elif hasattr(session.client, "invoke"):
            try:
                from pyrogram import raw

                res = await session.client.invoke(raw.functions.messages.GetDialogFilters())
                raw_filters = list(getattr(res, "filters", res) or [])
            except Exception as exc:
                logger.debug("GetDialogFilters skipped: %s", exc)
                return []

        folders: List[Dict[str, Any]] = []
        session.folder_meta.clear()
        session.folder_raw_peers.clear()

        for f in raw_filters:
            cls_name = type(f).__name__
            if cls_name == "DialogFilterDefault":
                continue
            fid = getattr(f, "id", None)
            if fid is None:
                continue
            fid_int = int(fid)
            raw_title = getattr(f, "title", None)
            title = str(getattr(raw_title, "text", None) or raw_title or f"分组 {fid_int}").strip()
            emoticon = str(getattr(f, "emoticon", None) or "").strip()

            pinned_peers = list(getattr(f, "pinned_peers", None) or [])
            include_peers = list(getattr(f, "include_peers", None) or [])
            exclude_peers = list(getattr(f, "exclude_peers", None) or [])

            pinned_ids = [pid for pid in (_extract_peer_id(p) for p in pinned_peers) if pid is not None]
            include_ids = [pid for pid in (_extract_peer_id(p) for p in include_peers) if pid is not None]
            exclude_ids = [pid for pid in (_extract_peer_id(p) for p in exclude_peers) if pid is not None]

            meta = {
                "id": fid_int,
                "title": title,
                "emoticon": emoticon,
                "pinned_chat_ids": pinned_ids,
                "include_chat_ids": include_ids,
                "exclude_chat_ids": exclude_ids,
                "contacts": bool(getattr(f, "contacts", False)),
                "non_contacts": bool(getattr(f, "non_contacts", False)),
                "groups": bool(getattr(f, "groups", False)),
                "broadcasts": bool(getattr(f, "broadcasts", False)),
                "bots": bool(getattr(f, "bots", False)),
                "exclude_muted": bool(getattr(f, "exclude_muted", False)),
                "exclude_read": bool(getattr(f, "exclude_read", False)),
                "exclude_archived": bool(getattr(f, "exclude_archived", False)),
            }
            folders.append(meta)
            session.folder_meta[fid_int] = meta
            session.folder_raw_peers[fid_int] = pinned_peers + include_peers

        return folders

    async def list_folders(self, account_name: str) -> List[Dict[str, Any]]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            folders = await self._fetch_folders_unlocked(session)
            session.last_used_at = time.monotonic()
            return folders

    async def _iter_dialogs_compat(
        self,
        client: Any,
        *,
        limit: int,
        archived: bool,
    ) -> List[Dict[str, Any]]:
        dialogs: List[Dict[str, Any]] = []
        try:
            gen = client.get_dialogs(limit=limit, from_archive=archived)
        except TypeError:
            gen = client.get_dialogs(limit=limit)
        async for dialog in gen:
            item = _serialize_dialog(dialog)
            if archived:
                item["is_archived"] = True
            elif item["is_archived"]:
                continue
            dialogs.append(item)
        return dialogs

    async def list_dialogs(
        self,
        account_name: str,
        limit: int = 25,
        *,
        archived: bool = False,
        folder_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        safe_limit = max(1, min(int(limit or 25), 80))
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)

            if archived:
                # Only fetch archived dialog headers on explicit user click; never read histories
                dialogs = await self._iter_dialogs_compat(session.client, limit=safe_limit, archived=True)
                session.last_used_at = time.monotonic()
                return dialogs

            if folder_id is not None:
                if folder_id not in session.folder_meta:
                    await self._fetch_folders_unlocked(session)
                folder = session.folder_meta.get(folder_id)
                if folder is None:
                    session.last_used_at = time.monotonic()
                    return []

                seen: Dict[int, Dict[str, Any]] = {}
                # 1. Batch-fetch up to safe_limit explicitly pinned/included peers in this folder
                raw_peers = session.folder_raw_peers.get(folder_id, [])[:safe_limit]
                if raw_peers and hasattr(session.client, "invoke"):
                    try:
                        from pyrogram import raw, types, utils as pyro_utils

                        res = await session.client.invoke(
                            raw.functions.messages.GetPeerDialogs(
                                peers=[raw.types.InputDialogPeer(peer=p) for p in raw_peers]
                            )
                        )
                        users = {u.id: u for u in res.users}
                        chats = {c.id: c for c in res.chats}
                        msgs = {}
                        for m in res.messages:
                            if isinstance(m, raw.types.MessageEmpty):
                                continue
                            cid = pyro_utils.get_peer_id(m.peer_id)
                            msgs[cid] = await types.Message._parse(session.client, m, users, chats)
                        for d in res.dialogs:
                            if isinstance(d, raw.types.Dialog):
                                parsed_d = types.Dialog._parse(session.client, d, msgs, users, chats)
                                serialized = _serialize_dialog(parsed_d)
                                seen[serialized["chat_id"]] = serialized
                    except Exception as exc:
                        logger.debug("GetPeerDialogs for folder %s fallback: %s", folder_id, exc)

                # 2. Match recent non-archived main dialogs (bounded scan, max 50) against folder rules
                scan_limit = min(max(safe_limit * 2, 35), 50)
                recent_main = await self._iter_dialogs_compat(session.client, limit=scan_limit, archived=False)
                for item in recent_main:
                    if _dialog_matches_folder(item, folder) and item["chat_id"] not in seen:
                        seen[item["chat_id"]] = item

                result = list(seen.values())[:safe_limit]
                session.last_used_at = time.monotonic()
                return result

            dialogs = await self._iter_dialogs_compat(session.client, limit=safe_limit, archived=False)
            session.last_used_at = time.monotonic()
            return dialogs

    async def resolve_chat(self, account_name: str, target: str) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        parsed = parse_bot_url(target)
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            chat = await session.client.get_chat(parsed.peer)
            session.last_used_at = time.monotonic()
            photo = getattr(chat, "photo", None)
            photo_file_id = str(getattr(photo, "small_file_id", None) or "")
            return {
                "chat_id": int(getattr(chat, "id", 0) or 0),
                "title": _chat_display_title(chat),
                "username": getattr(chat, "username", None) or (parsed.username or ""),
                "type": _chat_type_str(chat),
                "unread_count": 0,
                "is_pinned": False,
                "is_archived": False,
                "is_forum": bool(getattr(chat, "is_forum", False)),
                "photo_file_id": photo_file_id,
                "last_message": "",
                "last_message_date": None,
            }

    async def get_avatar(self, account_name: str, file_id: str) -> Optional[bytes]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_fid = (file_id or "").strip()
        if not clean_fid:
            return None
        cache_key = f"{safe_account}:{clean_fid}"
        cached = self._avatar_cache.get(cache_key)
        if cached is not None:
            self._avatar_cache.move_to_end(cache_key)
            return cached

        lock = get_account_lock(safe_account)
        async with lock:
            cached = self._avatar_cache.get(cache_key)
            if cached is not None:
                self._avatar_cache.move_to_end(cache_key)
                return cached
            session = await self._acquire_session(safe_account)
            if not hasattr(session.client, "download_media"):
                return None
            buf = await session.client.download_media(clean_fid, in_memory=True)
            session.last_used_at = time.monotonic()
            if buf is None:
                return None
            if hasattr(buf, "getvalue"):
                data = buf.getvalue()
            elif hasattr(buf, "read"):
                with contextlib.suppress(Exception):
                    buf.seek(0)
                data = buf.read()
            elif isinstance(buf, (bytes, bytearray)):
                data = bytes(buf)
            else:
                return None
            if data:
                self._avatar_cache[cache_key] = data
                self._avatar_cache.move_to_end(cache_key)
                while len(self._avatar_cache) > self._avatar_cache_max:
                    self._avatar_cache.popitem(last=False)
            return data or None

    async def list_topics(
        self,
        account_name: str,
        chat_id: int,
        *,
        limit: int = 25,
    ) -> List[Dict[str, Any]]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        safe_limit = max(1, min(int(limit or 25), 50))
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if not hasattr(session.client, "get_forum_topics"):
                return []
            topics: List[Dict[str, Any]] = []
            async for topic in session.client.get_forum_topics(chat_id, limit=safe_limit):
                if getattr(topic, "is_deleted", False):
                    continue
                topics.append(_serialize_topic(topic))
            session.last_used_at = time.monotonic()
            return topics

    async def get_messages(
        self,
        account_name: str,
        chat_id: int,
        *,
        limit: int = 20,
        before_id: Optional[int] = None,
        after_id: Optional[int] = None,
        topic_id: Optional[int] = None,
        mark_read: bool = False,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        safe_limit = max(1, min(int(limit or 20), 60))
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            raw_msgs: List[Any] = []

            if topic_id and int(topic_id) > 0:
                tid = int(topic_id)
                if hasattr(session.client, "invoke") and hasattr(session.client, "resolve_peer"):
                    from pyrogram import raw, types

                    r = await session.client.invoke(
                        raw.functions.messages.GetReplies(
                            peer=await session.client.resolve_peer(chat_id),
                            msg_id=tid,
                            offset_id=int(before_id) if before_id and before_id > 0 else 0,
                            offset_date=0,
                            add_offset=0,
                            limit=safe_limit,
                            max_id=0,
                            min_id=int(after_id) if after_id and after_id > 0 else 0,
                            hash=0,
                        )
                    )
                    users = {i.id: i for i in r.users}
                    chats = {i.id: i for i in r.chats}
                    for raw_m in r.messages:
                        msg = await types.Message._parse(session.client, raw_m, users, chats, replies=0)
                        mid = int(getattr(msg, "id", 0) or 0)
                        if after_id and after_id > 0 and mid <= after_id:
                            continue
                        if before_id and before_id > 0 and mid >= before_id:
                            continue
                        raw_msgs.append(msg)
                elif hasattr(session.client, "get_discussion_replies"):
                    async for msg in session.client.get_discussion_replies(chat_id, tid, limit=safe_limit):
                        mid = int(getattr(msg, "id", 0) or 0)
                        if after_id and after_id > 0 and mid <= after_id:
                            break
                        if before_id and before_id > 0 and mid >= before_id:
                            continue
                        raw_msgs.append(msg)
            else:
                kwargs: Dict[str, Any] = {"limit": safe_limit}
                if before_id and before_id > 0:
                    kwargs["offset_id"] = int(before_id)
                async for msg in session.client.get_chat_history(chat_id, **kwargs):
                    mid = int(getattr(msg, "id", 0) or 0)
                    if after_id and after_id > 0 and mid <= after_id:
                        break
                    if before_id and before_id > 0 and mid >= before_id:
                        continue
                    raw_msgs.append(msg)

            if mark_read and raw_msgs and hasattr(session.client, "read_chat_history"):
                with contextlib.suppress(Exception):
                    await session.client.read_chat_history(chat_id)

            # Chronological order (oldest -> newest)
            serialized = [_serialize_message(m, me_id=session.me_id) for m in reversed(raw_msgs)]
            session.last_used_at = time.monotonic()
            return {
                "chat_id": chat_id,
                "topic_id": int(topic_id) if topic_id else None,
                "messages": serialized,
                "has_more": len(raw_msgs) >= safe_limit,
            }

    async def send_message(
        self,
        account_name: str,
        chat_id: int,
        text: str,
        *,
        reply_to_message_id: Optional[int] = None,
        topic_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("消息内容不能为空")
        if len(clean_text) > 4096:
            raise ValueError("消息长度不能超过 4096 个字符")

        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            send_kwargs: Dict[str, Any] = {}
            if reply_to_message_id:
                send_kwargs["reply_to_message_id"] = int(reply_to_message_id)
            if topic_id and int(topic_id) > 0:
                send_kwargs["message_thread_id"] = int(topic_id)
            if send_kwargs:
                try:
                    sent = await session.client.send_message(chat_id, clean_text, **send_kwargs)
                except TypeError:
                    sent = await session.client.send_message(chat_id, clean_text)
            else:
                sent = await session.client.send_message(chat_id, clean_text)
            session.last_used_at = time.monotonic()
            data = _serialize_message(sent, me_id=session.me_id)
            data["is_outgoing"] = True
            return data

    async def click_button(
        self,
        account_name: str,
        chat_id: int,
        message_id: int,
        callback_data: str,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            res = await session.client.request_callback_answer(
                chat_id=chat_id,
                message_id=int(message_id),
                callback_data=callback_data,
            )
            session.last_used_at = time.monotonic()
            return {
                "ok": True,
                "message": str(getattr(res, "message", "") or ""),
                "url": str(getattr(res, "url", "") or ""),
            }

    async def edit_message(
        self,
        account_name: str,
        chat_id: int,
        message_id: int,
        text: str,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("消息内容不能为空")
        if len(clean_text) > 4096:
            raise ValueError("消息长度不能超过 4096 个字符")

        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            edited = await session.client.edit_message_text(chat_id, int(message_id), clean_text)
            session.last_used_at = time.monotonic()
            data = _serialize_message(edited, me_id=session.me_id)
            data["is_outgoing"] = True
            data["is_edited"] = True
            return data

    async def mark_read(
        self,
        account_name: str,
        chat_id: int,
        *,
        read: bool = True,
        max_id: int = 0,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if read:
                try:
                    await session.client.read_chat_history(chat_id, max_id=int(max_id or 0))
                except TypeError:
                    await session.client.read_chat_history(chat_id)
                # Also clear manual unread mark if set
                if hasattr(session.client, "invoke") and hasattr(session.client, "resolve_peer"):
                    with contextlib.suppress(Exception):
                        from pyrogram import raw

                        peer = await session.client.resolve_peer(chat_id)
                        await session.client.invoke(
                            raw.functions.messages.MarkDialogUnread(
                                peer=raw.types.InputDialogPeer(peer=peer),
                                unread=False,
                            )
                        )
            else:
                if hasattr(session.client, "mark_chat_unread"):
                    await session.client.mark_chat_unread(chat_id)
                elif hasattr(session.client, "invoke") and hasattr(session.client, "resolve_peer"):
                    from pyrogram import raw

                    peer = await session.client.resolve_peer(chat_id)
                    await session.client.invoke(
                        raw.functions.messages.MarkDialogUnread(
                            peer=raw.types.InputDialogPeer(peer=peer),
                            unread=True,
                        )
                    )
            session.last_used_at = time.monotonic()
            return {"ok": True, "chat_id": chat_id, "read": read}

    async def set_archive(
        self,
        account_name: str,
        chat_id: int,
        *,
        archived: bool = True,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if archived:
                await session.client.archive_chats([chat_id])
            else:
                await session.client.unarchive_chats([chat_id])
            session.last_used_at = time.monotonic()
            return {"ok": True, "chat_id": chat_id, "archived": archived}

    async def delete_message(
        self,
        account_name: str,
        chat_id: int,
        message_id: int,
        *,
        revoke: bool = True,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            try:
                await session.client.delete_messages(chat_id, int(message_id), revoke=bool(revoke))
            except TypeError:
                await session.client.delete_messages(chat_id, int(message_id))
            session.last_used_at = time.monotonic()
            return {"ok": True}

    async def download_media(
        self,
        account_name: str,
        chat_id: int,
        message_id: int,
    ) -> Tuple[bytes, str, str]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        cache_key = f"{safe_account}:{chat_id}:{int(message_id)}"
        cached = self._media_cache.get(cache_key)
        if cached is not None:
            self._media_cache.move_to_end(cache_key)
            return cached

        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            msg = await session.client.get_messages(chat_id, int(message_id))
            if isinstance(msg, list):
                msg = msg[0] if msg else None
            if msg is None:
                raise ValueError("消息不存在或已被删除")
            info = _extract_media_info(msg)
            if not info:
                raise ValueError("该消息不包含可下载的媒体文件")
            if info["file_size"] and info["file_size"] > MAX_WEB_CHAT_MEDIA_BYTES:
                raise ValueError("文件超过 10MB 低占用限制，请在 Telegram 客户端中查看")

            raw_result = await session.client.download_media(msg, in_memory=True)
            session.last_used_at = time.monotonic()
            if raw_result is None:
                raise ValueError("媒体下载失败")
            if isinstance(raw_result, (bytes, bytearray)):
                data = bytes(raw_result)
            elif hasattr(raw_result, "getvalue"):
                data = raw_result.getvalue()
            else:
                raise ValueError("媒体下载格式不受支持")

            if len(data) > MAX_WEB_CHAT_MEDIA_BYTES:
                raise ValueError("文件超过 10MB 低占用限制")

            mime_type = str(info.get("mime_type") or "application/octet-stream")
            file_name = str(info.get("file_name") or f"media_{int(message_id)}")
            if len(data) <= MAX_CACHED_MEDIA_BYTES:
                self._media_cache[cache_key] = (data, mime_type, file_name)
                while len(self._media_cache) > self._media_cache_max:
                    self._media_cache.popitem(last=False)
            return data, mime_type, file_name

    async def send_media(
        self,
        account_name: str,
        chat_id: int,
        *,
        filename: str,
        content: bytes,
        content_type: Optional[str] = None,
        caption: str = "",
        reply_to_message_id: Optional[int] = None,
        topic_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        if not content:
            raise ValueError("上传文件内容为空")
        if len(content) > MAX_WEB_CHAT_MEDIA_BYTES:
            raise ValueError("文件大小超过 10MB 限制")
        clean_name = os.path.basename(str(filename or "upload.bin")).strip() or "upload.bin"
        clean_caption = (caption or "").strip()[:1024]
        mime = (content_type or mimetypes.guess_type(clean_name)[0] or "application/octet-stream").lower()
        is_photo = mime in ("image/jpeg", "image/jpg", "image/png", "image/webp")

        buf = io.BytesIO(content)
        buf.name = clean_name

        send_kwargs: Dict[str, Any] = {}
        if clean_caption:
            send_kwargs["caption"] = clean_caption
        if reply_to_message_id:
            send_kwargs["reply_to_message_id"] = int(reply_to_message_id)
        if topic_id and int(topic_id) > 0:
            send_kwargs["message_thread_id"] = int(topic_id)

        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if is_photo and hasattr(session.client, "send_photo"):
                try:
                    sent = await session.client.send_photo(chat_id, buf, **send_kwargs)
                except TypeError:
                    sent = await session.client.send_photo(chat_id, buf)
            else:
                try:
                    sent = await session.client.send_document(chat_id, buf, **send_kwargs)
                except TypeError:
                    sent = await session.client.send_document(chat_id, buf)
            session.last_used_at = time.monotonic()
            data = _serialize_message(sent, me_id=session.me_id)
            data["is_outgoing"] = True
            return data

    async def forward_message(
        self,
        account_name: str,
        from_chat_id: int,
        message_id: int,
        to_chat_id: int,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            forwarded = await session.client.forward_messages(
                chat_id=to_chat_id,
                from_chat_id=from_chat_id,
                message_ids=int(message_id),
            )
            session.last_used_at = time.monotonic()
            if isinstance(forwarded, list):
                forwarded = forwarded[0] if forwarded else None
            return {
                "ok": True,
                "message": _serialize_message(forwarded, me_id=session.me_id) if forwarded is not None else None,
            }

    async def search_messages(
        self,
        account_name: str,
        query: str,
        *,
        chat_id: Optional[int] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_q = str(query or "").strip()
        if not clean_q:
            return []
        safe_limit = max(1, min(int(limit), 50))
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            results: List[Dict[str, Any]] = []
            if chat_id is not None and hasattr(session.client, "search_messages"):
                iterator = session.client.search_messages(chat_id, query=clean_q, limit=safe_limit)
            elif hasattr(session.client, "search_global"):
                iterator = session.client.search_global(query=clean_q, limit=safe_limit)
            else:
                return []
            async for msg in iterator:
                item = _serialize_message(msg, me_id=session.me_id)
                chat = getattr(msg, "chat", None)
                item["chat_id"] = int(getattr(chat, "id", chat_id or 0) or 0)
                item["chat_title"] = _chat_display_title(chat) if chat is not None else ""
                results.append(item)
                if len(results) >= safe_limit:
                    break
            session.last_used_at = time.monotonic()
            return results

    async def set_pin_dialog(
        self,
        account_name: str,
        chat_id: int,
        *,
        pinned: bool = True,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if hasattr(session.client, "invoke") and hasattr(session.client, "resolve_peer"):
                from pyrogram import raw

                peer = await session.client.resolve_peer(chat_id)
                await session.client.invoke(
                    raw.functions.messages.ToggleDialogPin(
                        peer=raw.types.InputDialogPeer(peer=peer),
                        pinned=bool(pinned),
                    )
                )
            elif hasattr(session.client, "toggle_dialog_pin"):
                await session.client.toggle_dialog_pin(chat_id, pinned=bool(pinned))
            session.last_used_at = time.monotonic()
            return {"ok": True, "chat_id": chat_id, "pinned": bool(pinned)}

    async def set_mute_dialog(
        self,
        account_name: str,
        chat_id: int,
        *,
        muted: bool = True,
    ) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        lock = get_account_lock(safe_account)
        async with lock:
            session = await self._acquire_session(safe_account)
            if hasattr(session.client, "invoke") and hasattr(session.client, "resolve_peer"):
                from pyrogram import raw

                peer = await session.client.resolve_peer(chat_id)
                mute_until = 2147483647 if muted else 0
                await session.client.invoke(
                    raw.functions.account.UpdateNotifySettings(
                        peer=raw.types.InputNotifyPeer(peer=peer),
                        settings=raw.types.InputPeerNotifySettings(mute_until=mute_until),
                    )
                )
            elif hasattr(session.client, "mute_chat"):
                await session.client.mute_chat(chat_id, muted=bool(muted))
            session.last_used_at = time.monotonic()
            return {"ok": True, "chat_id": chat_id, "muted": bool(muted)}


_web_chat_service: Optional[WebChatService] = None


def get_web_chat_service() -> WebChatService:
    global _web_chat_service
    if _web_chat_service is None:
        _web_chat_service = WebChatService()
    return _web_chat_service
