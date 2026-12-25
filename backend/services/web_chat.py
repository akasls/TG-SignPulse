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
import logging
import math
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.config import get_settings
from backend.core.logging_utils import redact_sensitive_text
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


@dataclass
class _ActiveChatSession:
    account_name: str
    client: Any
    started: bool = False
    me_id: Optional[int] = None
    last_used_at: float = 0.0
    in_use: int = 0
    evicted: bool = False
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
            return bool(folder.get("contacts"))
        return bool(folder.get("non_contacts"))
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
            raw_ttl = float(idle_ttl_seconds)
            self._idle_ttl = max(raw_ttl, 1.0) if math.isfinite(raw_ttl) else IDLE_DISCONNECT_SECONDS
        else:
            self._idle_ttl = self._load_configured_idle_ttl()
        self._reaper_interval = max(float(reaper_interval_seconds), 0.1)
        self._active: Optional[_ActiveChatSession] = None
        self._pool_lock = asyncio.Lock()
        self._reaper_task: Optional[asyncio.Task] = None
        # Tiny bounded in-memory thumbnail cache (max 80 thumbs / 2 MB total, zero disk I/O)
        self._avatar_cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._avatar_cache_max = 80
        self._avatar_cache_max_bytes = 2 * 1024 * 1024
        self._avatar_cache_bytes = 0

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
        val = float(seconds)
        if not math.isfinite(val):
            return
        self._idle_ttl = max(15.0, min(val, 1800.0))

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

        # Key VPS optimization: no_updates=True prevents background update queue/threads.
        # IMPORTANT: For file-based .session mode, pass the real account_name so Pyrogram
        # opens `{account_name}.session` instead of creating an unauthorized `webchat_*.session`.
        return get_client(
            name=f"webchat_{account_name}" if use_in_memory else account_name,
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
                        self._reaper_task = None
                        return
                    if self._active.in_use > 0:
                        self._active.last_used_at = time.monotonic()
                        continue
                    idle_for = time.monotonic() - self._active.last_used_at
                    if idle_for >= self._idle_ttl:
                        acc = self._active.account_name
                        await self._close_active_unlocked()
                        self._reaper_task = None
                        logger.info("WebChat idle timeout (%.0fs), disconnected %s and freed memory", idle_for, acc)
                        return
        except asyncio.CancelledError:
            pass
        finally:
            if self._reaper_task is asyncio.current_task():
                self._reaper_task = None

    @staticmethod
    async def _disconnect_client_safely(client: Any) -> None:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5.0):
                if callable(getattr(client, "connect", None)):
                    if getattr(client, "is_initialized", False) and callable(getattr(client, "terminate", None)):
                        with contextlib.suppress(Exception):
                            await client.terminate()
                    if getattr(client, "is_connected", False) and callable(getattr(client, "disconnect", None)):
                        await client.disconnect()
                    return
                stop_fn = getattr(client, "stop", None)
                if callable(stop_fn):
                    await stop_fn()
                elif hasattr(client, "__aexit__"):
                    await client.__aexit__(None, None, None)

    async def _close_active_unlocked(self) -> None:
        session = self._active
        self._active = None
        self._avatar_cache.clear()
        self._avatar_cache_bytes = 0
        if session is None:
            return
        if session.in_use > 0:
            # Defer disconnect until active RPC exits _use_session to prevent mid-call crashes
            session.evicted = True
            return
        client = session.client
        try:
            if session.started or getattr(client, "is_connected", False):
                await self._disconnect_client_safely(client)
        except Exception as exc:
            logger.debug(
                "Ignoring error while closing webchat client %s: %s",
                session.account_name,
                redact_sensitive_text(str(exc)),
            )
        finally:
            trim_memory()

    async def _acquire_session(
        self, account_name: str, *, mark_in_use: bool = False
    ) -> _ActiveChatSession:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        async with self._pool_lock:
            if self._active is not None and self._active.account_name == safe_account and self._active.started:
                self._active.last_used_at = time.monotonic()
                if mark_in_use:
                    self._active.in_use += 1
                self._ensure_reaper()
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
                connect_fn = getattr(client, "connect", None)
                if callable(connect_fn):
                    # Non-interactive Pyrogram connection: NEVER call client.start() which
                    # invokes interactive stdin authorize() and freezes the event loop on expired sessions.
                    try:
                        async with asyncio.timeout(20.0):
                            is_authorized = await connect_fn()
                            if not is_authorized:
                                raise ValueError(
                                    f"账号 {safe_account} 登录已失效或未授权，请重新登录"
                                )
                            if not getattr(client, "is_initialized", False) and callable(
                                getattr(client, "initialize", None)
                            ):
                                try:
                                    await client.initialize()
                                except ConnectionError as exc:
                                    if "already initialized" not in str(exc).lower():
                                        raise
                            session.started = True
                            if hasattr(client, "get_me"):
                                try:
                                    me = await client.get_me()
                                    session.me_id = getattr(me, "id", None)
                                except Exception as exc:
                                    err_upper = str(exc).upper()
                                    if any(
                                        k in err_upper
                                        for k in (
                                            "AUTH_KEY_UNREGISTERED",
                                            "AUTH_KEY_DUPLICATED",
                                            "AUTH_KEY_INVALID",
                                            "AUTH_KEY_PERM_EMPTY",
                                            "SESSION_REVOKED",
                                            "USER_DEACTIVATED",
                                            "UNAUTHORIZED",
                                        )
                                    ):
                                        raise ValueError(
                                            f"账号 {safe_account} 登录已失效，请重新登录"
                                        ) from exc
                                    session.me_id = None
                    except TimeoutError as exc:
                        raise ValueError(
                            f"连接账号 {safe_account} 超时，请检查网络或代理设置"
                        ) from exc
                else:
                    try:
                        async with asyncio.timeout(20.0):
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
                    except TimeoutError as exc:
                        raise ValueError(
                            f"连接账号 {safe_account} 超时，请检查网络或代理设置"
                        ) from exc
            except Exception:
                await self._disconnect_client_safely(client)
                raise

            if mark_in_use:
                session.in_use = 1
            self._active = session
            self._ensure_reaper()
            return session

    @contextlib.asynccontextmanager
    async def _use_session(self, safe_account: str):
        session = await self._acquire_session(safe_account, mark_in_use=True)
        try:
            yield session
        finally:
            should_disconnect = False
            async with self._pool_lock:
                session.in_use = max(0, session.in_use - 1)
                session.last_used_at = time.monotonic()
                if session.evicted and session.in_use == 0:
                    should_disconnect = True
            if should_disconnect:
                try:
                    if session.started or getattr(session.client, "is_connected", False):
                        await self._disconnect_client_safely(session.client)
                except Exception as exc:
                    logger.debug(
                        "Ignoring error while closing deferred webchat client %s: %s",
                        session.account_name,
                        redact_sensitive_text(str(exc)),
                    )
                finally:
                    trim_memory()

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
            async with self._use_session(safe_account) as session:
                try:
                    async with asyncio.timeout(20.0):
                        return await self._fetch_folders_unlocked(session)
                except TimeoutError:
                    return []

    async def get_avatar_bytes(self, account_name: str, file_id: str) -> Optional[bytes]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_file_id = str(file_id or "").strip()
        if not clean_file_id or len(clean_file_id) > 256:
            return None
        cache_key = f"{safe_account}:{clean_file_id}"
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

            async with self._use_session(safe_account) as session:
                download_fn = getattr(session.client, "download_media", None)
                if not callable(download_fn):
                    return None
                try:
                    async with asyncio.timeout(20.0):
                        buf = await download_fn(clean_file_id, in_memory=True)
                except Exception as exc:
                    logger.debug(
                        "Avatar download skipped for %s: %s",
                        safe_account,
                        redact_sensitive_text(str(exc)),
                    )
                    return None

                if buf is None:
                    return None
                if hasattr(buf, "getvalue"):
                    raw_bytes = bytes(buf.getvalue())
                elif isinstance(buf, (bytes, bytearray)):
                    raw_bytes = bytes(buf)
                else:
                    return None
                if not raw_bytes or len(raw_bytes) > 512 * 1024:
                    return None

                old_bytes = self._avatar_cache.pop(cache_key, None)
                if old_bytes is not None:
                    self._avatar_cache_bytes = max(0, self._avatar_cache_bytes - len(old_bytes))
                self._avatar_cache[cache_key] = raw_bytes
                self._avatar_cache_bytes += len(raw_bytes)
                self._avatar_cache.move_to_end(cache_key)
                while (
                    len(self._avatar_cache) > self._avatar_cache_max
                    or self._avatar_cache_bytes > self._avatar_cache_max_bytes
                ) and self._avatar_cache:
                    _ev_key, evicted_val = self._avatar_cache.popitem(last=False)
                    self._avatar_cache_bytes = max(0, self._avatar_cache_bytes - len(evicted_val))
                return raw_bytes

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
            async with self._use_session(safe_account) as session:
                try:
                    async with asyncio.timeout(25.0):
                        if archived:
                            # Only fetch archived dialog headers on explicit user click; never read histories
                            return await self._iter_dialogs_compat(session.client, limit=safe_limit, archived=True)

                        if folder_id is not None:
                            if folder_id not in session.folder_meta:
                                await self._fetch_folders_unlocked(session)
                            folder = session.folder_meta.get(folder_id)
                            if folder is None:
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

                            # 2. Match recent non-archived main dialogs (bounded scan, max 100) against folder rules
                            scan_limit = min(max(safe_limit * 2, 60), 100)
                            recent_main = await self._iter_dialogs_compat(session.client, limit=scan_limit, archived=False)
                            for item in recent_main:
                                if _dialog_matches_folder(item, folder) and item["chat_id"] not in seen:
                                    seen[item["chat_id"]] = item

                            return list(seen.values())[:safe_limit]

                        return await self._iter_dialogs_compat(session.client, limit=safe_limit, archived=False)
                except TimeoutError as exc:
                    raise ValueError(f"拉取账号 {safe_account} 会话列表超时，请检查代理或稍后重试") from exc

    async def resolve_chat(self, account_name: str, target: str) -> Dict[str, Any]:
        safe_account = validate_storage_name(account_name, field_name="account_name")
        parsed = parse_bot_url(target)
        lock = get_account_lock(safe_account)
        async with lock:
            async with self._use_session(safe_account) as session:
                try:
                    async with asyncio.timeout(20.0):
                        chat = await session.client.get_chat(parsed.peer)
                except TimeoutError as exc:
                    raise ValueError(f"解析目标会话超时，请检查代理或稍后重试") from exc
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
            async with self._use_session(safe_account) as session:
                if not hasattr(session.client, "get_forum_topics"):
                    return []
                topics: List[Dict[str, Any]] = []
                try:
                    async with asyncio.timeout(20.0):
                        async for topic in session.client.get_forum_topics(chat_id, limit=safe_limit):
                            if getattr(topic, "is_deleted", False):
                                continue
                            topics.append(_serialize_topic(topic))
                except TimeoutError as exc:
                    raise ValueError(f"拉取话题列表超时，请检查代理或稍后重试") from exc
                return topics


_web_chat_service: Optional[WebChatService] = None
_web_chat_service_lock = threading.Lock()


def get_web_chat_service() -> WebChatService:
    global _web_chat_service
    if _web_chat_service is None:
        with _web_chat_service_lock:
            if _web_chat_service is None:
                _web_chat_service = WebChatService()
    return _web_chat_service
