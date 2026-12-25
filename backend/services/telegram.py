"""
Telegram 服务层
提供 Telegram 账号管理和操作的核心功能
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional

from backend.core.config import get_settings
from backend.core.logging_utils import redact_sensitive_text
from backend.utils.account_locks import get_account_lock
from backend.utils.memory import trim_memory
from backend.utils.names import validate_storage_name
from backend.utils.proxy import build_proxy_dict
from backend.utils.tg_session import (
    delete_account_session_string,
    delete_session_string_file,
    get_account_profile,
    get_account_session_string,
    get_global_semaphore,
    get_session_mode,
    is_string_session_mode,
    list_account_names,
    load_session_string_file,
    rename_account_entry,
    save_session_string_file,
    set_account_profile,
    set_account_session_string,
    set_account_status,
)
from backend.utils.time import utc_from_timestamp_iso_z, utc_now_iso_z
from tg_signer.async_utils import create_logged_task

settings = get_settings()
logger = logging.getLogger("backend.qr_login")

# 全局存储临时的登录 session
_login_sessions = {}
_qr_login_sessions = {}
_LOGIN_SESSION_TTL_SECONDS = 300
_QR_LOGIN_HARD_TTL_SECONDS = 600
_MAX_PENDING_LOGIN_SESSIONS = 10


class TelegramService:
    """Telegram 服务类"""

    def __init__(self):
        self.session_dir = settings.resolve_session_dir().resolve()
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._accounts_cache: Optional[List[Dict[str, Any]]] = None

    @staticmethod
    def _normalize_account_name(account_name: str) -> str:
        return validate_storage_name(account_name, field_name="account_name")

    @staticmethod
    def _account_status_payload(account_name: str) -> Dict[str, Any]:
        from datetime import datetime, timezone
        from backend.utils.tg_session import get_account_profile

        profile = get_account_profile(account_name)
        raw_status = profile.get("status")
        status_val = raw_status if isinstance(raw_status, str) and raw_status else "connected"
        spambot_status = profile.get("spambot_status")
        q_flag = False
        q_reason = ""
        q_until: Optional[str] = None
        if str(spambot_status or "").lower() == "banned":
            q_flag = True
            q_reason = "SpamBot 标记为永久限制/封禁"
            q_until = profile.get("quarantined_until")
        else:
            raw_until = str(profile.get("quarantined_until") or "").strip()
            if raw_until:
                try:
                    until_dt = datetime.fromisoformat(raw_until.replace("Z", "+00:00"))
                    if until_dt.tzinfo is None:
                        until_dt = until_dt.replace(tzinfo=timezone.utc)
                    if until_dt > datetime.now(timezone.utc):
                        q_flag = True
                        q_reason = str(profile.get("quarantine_reason") or "连续失败触发自动隔离")
                        q_until = until_dt.isoformat()
                except ValueError:
                    pass
        return {
            "status": status_val,
            "status_message": profile.get("status_message") or "",
            "status_code": profile.get("status_code"),
            "status_checked_at": profile.get("status_checked_at"),
            "needs_relogin": bool(profile.get("needs_relogin", False)),
            "spambot_status": spambot_status,
            "spambot_message": profile.get("spambot_message") or "",
            "spambot_checked_at": profile.get("spambot_checked_at"),
            "consecutive_failures": int(profile.get("consecutive_failures") or 0),
            "is_quarantined": q_flag,
            "quarantined_until": q_until,
            "quarantine_reason": q_reason,
        }

    @staticmethod
    def _move_path(source, target) -> None:
        if not source.exists():
            return

        source_resolved = str(source.resolve()).lower()
        target_resolved = str(target.resolve()).lower()
        if source_resolved == target_resolved:
            if str(source) == str(target):
                return
            temp_target = source.with_name(
                f"{source.name}.__rename_tmp__{secrets.token_hex(6)}"
            )
            source.replace(temp_target)
            temp_target.replace(target)
            return

        if target.exists():
            raise ValueError(f"目标路径已存在: {target}")

        target.parent.mkdir(parents=True, exist_ok=True)
        source.replace(target)

    @staticmethod
    def _rename_pending_login_records(old_account_name: str, new_account_name: str) -> None:
        for store in (_login_sessions, _qr_login_sessions):
            replacements = []
            for key, value in list(store.items()):
                if not isinstance(value, dict):
                    continue
                if str(value.get("account_name") or "").strip() != old_account_name:
                    continue
                next_key = (
                    key.replace(f"{old_account_name}_", f"{new_account_name}_", 1)
                    if isinstance(key, str) and key.startswith(f"{old_account_name}_")
                    else key
                )
                replacements.append((key, next_key, {**value, "account_name": new_account_name}))

            for old_key, next_key, next_value in replacements:
                store.pop(old_key, None)
                store[next_key] = next_value

    @staticmethod
    async def _disconnect_with_timeout(client: Any, timeout: float = 5.0) -> None:
        if client is None:
            return
        try:
            await asyncio.wait_for(client.disconnect(), timeout=timeout)
        except Exception:
            pass

    @staticmethod
    async def _stop_or_disconnect_with_timeout(client: Any, timeout: float = 5.0) -> None:
        if client is None:
            return
        try:
            if getattr(client, "is_initialized", False):
                await asyncio.wait_for(client.stop(), timeout=timeout)
            elif getattr(client, "is_connected", False):
                await asyncio.wait_for(client.disconnect(), timeout=timeout)
        except Exception:
            try:
                if getattr(client, "is_connected", False):
                    await asyncio.wait_for(client.disconnect(), timeout=timeout)
            except Exception:
                pass

    @staticmethod
    def _safe_file_exists_and_size(path) -> tuple[bool, int]:
        try:
            st = path.stat()
            return True, int(st.st_size)
        except OSError:
            return False, 0

    @staticmethod
    def _release_session_lock(session_data: Dict[str, Any]) -> None:
        """Release a pending login session's account lock at most once."""
        if not isinstance(session_data, dict) or session_data.get("lock_released"):
            return
        session_data["lock_released"] = True
        lock = session_data.get("lock")
        if lock is not None and lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass

    @staticmethod
    def _extract_downloaded_bytes(buf: Any) -> Optional[bytes]:
        if buf is None:
            return None
        if isinstance(buf, (bytes, bytearray)):
            return bytes(buf)
        if hasattr(buf, "getvalue"):
            return bytes(buf.getvalue())
        if hasattr(buf, "seek") and hasattr(buf, "read"):
            buf.seek(0)
            return buf.read()
        return None

    def _resolve_session_mode_args(self, account_name: str) -> tuple[Optional[str], bool, bool]:
        """Return (session_string, in_memory, missing_required_string)."""
        session_mode = get_session_mode()
        if session_mode == "string":
            session_string = get_account_session_string(
                account_name
            ) or load_session_string_file(self.session_dir, account_name)
            if not session_string:
                return None, True, True
            return session_string, True, False

        # In file mode, support imported .session_string accounts when no .session file exists
        if not (self.session_dir / f"{account_name}.session").exists():
            session_string = get_account_session_string(
                account_name
            ) or load_session_string_file(self.session_dir, account_name)
            if session_string:
                return session_string, True, False
        return None, False, False

    async def reap_expired_login_sessions(
        self, *, ttl_seconds: float = _LOGIN_SESSION_TTL_SECONDS
    ) -> int:
        """Disconnect and clean up expired pending SMS / QR login sessions."""
        now = time.monotonic()
        reaped = 0

        for key, value in list(_login_sessions.items()):
            created_at = float(value.get("created_at") or 0.0)
            if created_at and (now - created_at) < ttl_seconds:
                continue
            popped = _login_sessions.pop(key, None)
            if popped is None:
                continue
            old_client = popped.get("client")
            if old_client is not None:
                await self._disconnect_with_timeout(old_client)
            self._release_session_lock(popped)
            reaped += 1

        for login_id, value in list(_qr_login_sessions.items()):
            created_ts = float(value.get("created_at") or 0.0)
            force_reap = ttl_seconds <= 0
            expired_by_age = created_ts > 0 and (time.time() - created_ts) >= min(
                _QR_LOGIN_HARD_TTL_SECONDS, max(60, int(ttl_seconds))
            )
            if force_reap or expired_by_age or created_ts == 0.0:
                try:
                    await self._cleanup_qr_login(login_id, preserve_session=False)
                except Exception:
                    popped = _qr_login_sessions.pop(login_id, None)
                    if popped:
                        self._release_session_lock(popped)
                reaped += 1

        if reaped:
            logger.info("Reaped %d expired pending Telegram login session(s)", reaped)
        return reaped

    def list_accounts(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        获取所有账号列表（基于 session 文件）

        Returns:
            账号列表，每个账号包含：
            - name: 账号名称
            - session_file: session 文件路径
            - exists: session 文件是否存在
            - size: 文件大小（字节）
        """
        if self._accounts_cache is not None and not force_refresh:
            return [
                {**acc, **self._account_status_payload(acc.get("name", ""))}
                for acc in self._accounts_cache
            ]

        accounts = []

        pending_accounts = set()
        for data in _login_sessions.values():
            name = data.get("account_name")
            if name:
                pending_accounts.add(name)
        for data in _qr_login_sessions.values():
            name = data.get("account_name")
            status = data.get("status")
            if name and status != "success":
                pending_accounts.add(name)

        # 扫描 session 目录
        try:
            if is_string_session_mode():
                seen = set()
                for session_file in self.session_dir.glob("*.session_string"):
                    account_name = session_file.stem
                    seen.add(account_name)
                    if account_name in pending_accounts:
                        continue
                    profile = get_account_profile(account_name)
                    exists, size = self._safe_file_exists_and_size(session_file)
                    accounts.append(
                        {
                            "name": account_name,
                            "session_file": str(session_file),
                            "exists": exists,
                            "size": size,
                            "remark": profile.get("remark"),
                            "proxy": profile.get("proxy"),
                            "tags": profile.get("tags", []),
                            "vars": profile.get("vars", {}),
                            **self._account_status_payload(account_name),
                        }
                    )

                for account_name in list_account_names():
                    if account_name in seen:
                        continue
                    if account_name in pending_accounts:
                        continue
                    session_file = self.session_dir / f"{account_name}.session_string"
                    profile = get_account_profile(account_name)
                    exists, size = self._safe_file_exists_and_size(session_file)
                    accounts.append(
                        {
                            "name": account_name,
                            "session_file": str(session_file),
                            "exists": exists,
                            "size": size,
                            "remark": profile.get("remark"),
                            "proxy": profile.get("proxy"),
                            "tags": profile.get("tags", []),
                            "vars": profile.get("vars", {}),
                            **self._account_status_payload(account_name),
                        }
                    )
            else:
                seen_file_accounts = set()
                for session_file in self.session_dir.glob("*.session"):
                    account_name = session_file.stem  # 文件名（不含扩展名）
                    profile = get_account_profile(account_name)

                    if account_name in pending_accounts:
                        continue
                    seen_file_accounts.add(account_name)
                    exists, size = self._safe_file_exists_and_size(session_file)

                    accounts.append(
                        {
                            "name": account_name,
                            "session_file": str(session_file),
                            "exists": exists,
                            "size": size,
                            "remark": profile.get("remark"),
                            "proxy": profile.get("proxy"),
                            "tags": profile.get("tags", []),
                            "vars": profile.get("vars", {}),
                            **self._account_status_payload(account_name),
                        }
                    )
                for session_str_file in self.session_dir.glob("*.session_string"):
                    account_name = session_str_file.stem
                    if account_name in seen_file_accounts or account_name in pending_accounts:
                        continue
                    profile = get_account_profile(account_name)
                    seen_file_accounts.add(account_name)
                    exists, size = self._safe_file_exists_and_size(session_str_file)
                    accounts.append(
                        {
                            "name": account_name,
                            "session_file": str(session_str_file),
                            "exists": exists,
                            "size": size,
                            "remark": profile.get("remark"),
                            "proxy": profile.get("proxy"),
                            "tags": profile.get("tags", []),
                            "vars": profile.get("vars", {}),
                            **self._account_status_payload(account_name),
                        }
                    )

            self._accounts_cache = sorted(accounts, key=lambda x: x["name"])
            return [dict(acc) for acc in self._accounts_cache]
        except Exception:
            return []

    @staticmethod
    def _normalize_login_token_expires(expires: Optional[int]) -> int:
        now = int(time.time())
        if not expires:
            return now + 300
        try:
            expires_int = int(expires)
        except (TypeError, ValueError):
            return now + 300
        # 兼容 expires 为相对秒数的情况
        if expires_int < 1_000_000_000:
            expires_ts = now + max(0, expires_int)
        else:
            expires_ts = expires_int
        if expires_ts <= now + 5:
            return now + 300
        return expires_ts

    def account_exists(self, account_name: str) -> bool:
        """检查账号是否存在"""
        # 优先查缓存
        account_name = self._normalize_account_name(account_name)
        if self._accounts_cache is not None:
            for acc in self._accounts_cache:
                if acc["name"] == account_name:
                    return True
            # 如果缓存里没有，可能是缓存过期，也可是真的没有
            # 保险起见，如果没有找到，还是查一下文件，或者信任缓存？
            # 考虑到 start_login 会更新缓存，应该可以信任。
            # 但为了稳妥，如果缓存没命中，再查文件
            pass

        if is_string_session_mode():
            if get_account_session_string(account_name):
                return True
            if load_session_string_file(self.session_dir, account_name):
                return True
            return False

        session_file = self.session_dir / f"{account_name}.session"
        if session_file.exists():
            return True
        return (self.session_dir / f"{account_name}.session_string").exists()

    def export_account_session_string(self, account_name: str) -> Optional[str]:
        """Export an account's Pyrogram session string (from store, file cache, or .session sqlite)."""
        account_name = self._normalize_account_name(account_name)
        if not self.account_exists(account_name):
            return None
        existing = get_account_session_string(account_name)
        if existing:
            return existing
        return load_session_string_file(self.session_dir, account_name)

    def import_account_session_string(
        self,
        *,
        account_name: str,
        session_string: str,
        remark: Optional[str] = None,
        proxy: Optional[str] = None,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Import a Telegram account directly using a Pyrogram session string."""
        account_name = self._normalize_account_name(account_name)
        cleaned_session = str(session_string or "").strip()
        if len(cleaned_session) < 32 or any(ch.isspace() for ch in cleaned_session):
            raise ValueError("Session String 格式无效")

        if self.account_exists(account_name) and not overwrite:
            raise ValueError(f"账号 {account_name} 已存在，请更换名称或勾选覆盖导入")

        self.session_dir.mkdir(parents=True, exist_ok=True)
        save_session_string_file(self.session_dir, account_name, cleaned_session)
        set_account_session_string(account_name, cleaned_session)
        if remark is not None or proxy is not None:
            set_account_profile(
                account_name,
                remark=remark if remark is not None else None,
                proxy=proxy if proxy is not None else None,
            )
        set_account_status(
            account_name,
            status="connected",
            message="已通过 Session String 导入",
            code="IMPORTED",
            needs_relogin=False,
        )
        self._accounts_cache = None
        accounts = self.list_accounts(force_refresh=True)
        for acc in accounts:
            if acc.get("name") == account_name:
                return acc
        return {
            "name": account_name,
            "session_file": str(self.session_dir / f"{account_name}.session_string"),
            "exists": True,
            "size": len(cleaned_session),
            "remark": remark,
            "proxy": proxy,
            **self._account_status_payload(account_name),
        }

    async def download_account_avatar(self, account_name: str) -> Optional[bytes]:
        """
        下载账号的 Telegram 头像。

        Returns:
            头像的 JPEG 字节数据，如果没有头像则返回 None
        """
        from tg_signer.core import get_client

        account_name = self._normalize_account_name(account_name)

        if not self.account_exists(account_name):
            return None

        proxy_dict = None
        try:
            profile = get_account_profile(account_name) or {}
            proxy_value = profile.get("proxy")
            if not proxy_value:
                from backend.services.config import get_config_service
                proxy_value = get_config_service().get_global_settings().get("global_proxy")
            if proxy_value:
                proxy_dict = build_proxy_dict(proxy_value)
        except Exception:
            proxy_dict = None

        session_string, in_memory, missing_str = self._resolve_session_mode_args(account_name)
        if missing_str:
            return None

        try:
            client = get_client(
                account_name,
                proxy=proxy_dict,
                workdir=self.session_dir,
                session_string=session_string,
                in_memory=in_memory,
                no_updates=True,
            )

            lock = get_account_lock(account_name)
            async with lock:
                async with client:
                    me = await asyncio.wait_for(client.get_me(), timeout=10)
                    if not me or not getattr(me, "photo", None):
                        return None

                    # Download the small profile photo
                    photo_bytes = await asyncio.wait_for(
                        client.download_media(me.photo.small_file_id, in_memory=True),
                        timeout=15,
                    )
                    return self._extract_downloaded_bytes(photo_bytes)
        except Exception as e:
            logger.debug("Failed to download avatar for %s: %s", account_name, e)
            return None
        finally:
            trim_memory()

    async def download_chat_avatar(
        self, account_name: str, chat_id: int
    ) -> Optional[bytes]:
        """
        下载 Chat 对象的头像。

        Returns:
            头像的 JPEG 字节数据，如果没有头像则返回 None
        """
        from tg_signer.core import get_client

        account_name = self._normalize_account_name(account_name)

        if not self.account_exists(account_name):
            return None

        proxy_dict = None
        try:
            profile = get_account_profile(account_name) or {}
            proxy_value = profile.get("proxy")
            if not proxy_value:
                from backend.services.config import get_config_service
                proxy_value = get_config_service().get_global_settings().get("global_proxy")
            if proxy_value:
                proxy_dict = build_proxy_dict(proxy_value)
        except Exception:
            proxy_dict = None

        session_string, in_memory, missing_str = self._resolve_session_mode_args(account_name)
        if missing_str:
            return None

        try:
            client = get_client(
                account_name,
                proxy=proxy_dict,
                workdir=self.session_dir,
                session_string=session_string,
                in_memory=in_memory,
                no_updates=True,
            )

            lock = get_account_lock(account_name)
            async with lock:
                async with client:
                    chat = await asyncio.wait_for(
                        client.get_chat(chat_id), timeout=10
                    )
                    if not chat or not getattr(chat, "photo", None):
                        return None

                    photo_bytes = await asyncio.wait_for(
                        client.download_media(
                            chat.photo.small_file_id, in_memory=True
                        ),
                        timeout=15,
                    )
                    return self._extract_downloaded_bytes(photo_bytes)
        except Exception as e:
            logger.debug(
                "Failed to download chat avatar for %s/%s: %s",
                account_name,
                chat_id,
                e,
            )
            return None
        finally:
            trim_memory()

    async def check_account_status(
        self,
        account_name: str,
        timeout_seconds: float = 8.0,
        no_updates: bool = True,
    ) -> Dict[str, Any]:
        """
        检测账号 session 是否可用。

        设计目标：
        1. 复用共享 Client，不主动关闭正在运行中的任务连接。
        2. 使用单次 get_me 探活，避免执行重操作。
        3. 将“会话失效”与“临时网络错误”分开，前端可据此决定是否引导重新登录。
        """
        from tg_signer.core import get_client

        account_name = self._normalize_account_name(account_name)
        checked_at = utc_now_iso_z()

        if not self.account_exists(account_name):
            return {
                "account_name": account_name,
                "ok": False,
                "status": "not_found",
                "message": "账号不存在",
                "code": "ACCOUNT_NOT_FOUND",
                "checked_at": checked_at,
                "needs_relogin": True,
            }

        proxy_dict = None
        try:
            profile = get_account_profile(account_name) or {}
            proxy_value = profile.get("proxy")
            if not proxy_value:
                from backend.services.config import get_config_service

                proxy_value = get_config_service().get_global_settings().get(
                    "global_proxy"
                )
            if proxy_value:
                proxy_dict = build_proxy_dict(proxy_value)
        except Exception:
            proxy_dict = None

        session_string, in_memory, missing_str = self._resolve_session_mode_args(account_name)
        if missing_str:
            set_account_status(
                account_name,
                status="invalid",
                message="session_string 不存在或已失效",
                code="ACCOUNT_SESSION_INVALID",
                needs_relogin=True,
            )
            return {
                "account_name": account_name,
                "ok": False,
                "status": "invalid",
                "message": "session_string 不存在或已失效",
                "code": "ACCOUNT_SESSION_INVALID",
                "checked_at": checked_at,
                "needs_relogin": True,
            }

        timeout_seconds = max(1.0, min(float(timeout_seconds or 8.0), 20.0))

        try:
            client = get_client(
                account_name,
                proxy=proxy_dict,
                workdir=self.session_dir,
                session_string=session_string,
                in_memory=in_memory,
                no_updates=no_updates,
            )
        except Exception as e:
            err_msg = redact_sensitive_text(str(e) or "client init failed")
            set_account_status(
                account_name,
                status="error",
                message=err_msg,
                code="CLIENT_INIT_FAILED",
                needs_relogin=False,
            )
            return {
                "account_name": account_name,
                "ok": False,
                "status": "error",
                "message": err_msg,
                "code": "CLIENT_INIT_FAILED",
                "checked_at": checked_at,
                "needs_relogin": False,
            }

        try:
            # Reuse shared clients with proper ref-counting context manager.
            lock = get_account_lock(account_name)
            async with lock:
                async with client:
                    me = await asyncio.wait_for(client.get_me(), timeout=timeout_seconds)
            set_account_status(
                account_name,
                status="connected",
                message="",
                code="OK",
                needs_relogin=False,
            )
            return {
                "account_name": account_name,
                "ok": True,
                "status": "connected",
                "message": "",
                "code": "OK",
                "checked_at": checked_at,
                "needs_relogin": False,
                "user_id": getattr(me, "id", None),
            }
        except asyncio.TimeoutError:
            err_msg = "连接超时，请检查网络或代理"
            set_account_status(
                account_name,
                status="error",
                message=err_msg,
                code="TIMEOUT",
                needs_relogin=False,
            )
            return {
                "account_name": account_name,
                "ok": False,
                "status": "error",
                "message": err_msg,
                "code": "TIMEOUT",
                "checked_at": checked_at,
                "needs_relogin": False,
            }
        except ConnectionError as e:
            err_msg = redact_sensitive_text(str(e) or "网络连接失败")
            set_account_status(
                account_name,
                status="error",
                message=err_msg,
                code="CONNECTION_ERROR",
                needs_relogin=False,
            )
            return {
                "account_name": account_name,
                "ok": False,
                "status": "error",
                "message": err_msg,
                "code": "CONNECTION_ERROR",
                "checked_at": checked_at,
                "needs_relogin": False,
            }
        except Exception as e:
            err_text = redact_sensitive_text(str(e) or type(e).__name__)
            err_upper = err_text.upper()
            err_lower = err_text.lower()
            if (
                "READONLY DATABASE" in err_upper
                or "PERMISSION DENIED" in err_upper
                or "ATTEMPT TO WRITE A READONLY DATABASE" in err_upper
            ):
                set_account_status(
                    account_name,
                    status="error",
                    message=err_text,
                    code="STORAGE_PERMISSION_DENIED",
                    needs_relogin=False,
                )
                return {
                    "account_name": account_name,
                    "ok": False,
                    "status": "error",
                    "message": err_text,
                    "code": "STORAGE_PERMISSION_DENIED",
                    "checked_at": checked_at,
                    "needs_relogin": False,
                }
            if (
                ("SESSION" in err_upper and any(k in err_upper for k in ("INVALID", "REVOKED", "EXPIRED")))
                or any(
                    k in err_upper
                    for k in (
                        "UNAUTHORIZED",
                        "AUTH_KEY_UNREGISTERED",
                        "AUTH_KEY_INVALID",
                        "AUTH_KEY_DUPLICATED",
                        "AUTH_KEY_PERM_EMPTY",
                        "USER_DEACTIVATED",
                    )
                )
            ):
                set_account_status(
                    account_name,
                    status="invalid",
                    message=err_text,
                    code="ACCOUNT_SESSION_INVALID",
                    needs_relogin=True,
                )
                return {
                    "account_name": account_name,
                    "ok": False,
                    "status": "invalid",
                    "message": err_text,
                    "code": "ACCOUNT_SESSION_INVALID",
                    "checked_at": checked_at,
                    "needs_relogin": True,
                }
            if "FLOOD_WAIT" in err_upper or "TRANSPORT FLOOD" in err_lower:
                set_account_status(
                    account_name,
                    status="error",
                    message=err_text,
                    code="FLOOD_WAIT",
                    needs_relogin=False,
                )
                return {
                    "account_name": account_name,
                    "ok": False,
                    "status": "error",
                    "message": err_text,
                    "code": "FLOOD_WAIT",
                    "checked_at": checked_at,
                    "needs_relogin": False,
                }
            if (
                "TIMEOUT" in err_upper
                or "TIMED OUT" in err_upper
                or "REQUEST TIMED OUT" in err_upper
                or "REQUEST TIME OUT" in err_upper
            ):
                set_account_status(
                    account_name,
                    status="error",
                    message=err_text,
                    code="TIMEOUT",
                    needs_relogin=False,
                )
                return {
                    "account_name": account_name,
                    "ok": False,
                    "status": "error",
                    "message": err_text,
                    "code": "TIMEOUT",
                    "checked_at": checked_at,
                    "needs_relogin": False,
                }
            if (
                "CONNECTION" in err_upper
                or "NETWORK" in err_upper
                or "CONNECTION RESET" in err_upper
                or "BROKEN PIPE" in err_upper
            ):
                set_account_status(
                    account_name,
                    status="error",
                    message=err_text,
                    code="CONNECTION_ERROR",
                    needs_relogin=False,
                )
                return {
                    "account_name": account_name,
                    "ok": False,
                    "status": "error",
                    "message": err_text,
                    "code": "CONNECTION_ERROR",
                    "checked_at": checked_at,
                    "needs_relogin": False,
                }
            set_account_status(
                account_name,
                status="error",
                message=err_text,
                code=type(e).__name__.upper(),
                needs_relogin=False,
            )
            return {
                "account_name": account_name,
                "ok": False,
                "status": "error",
                "message": err_text,
                "code": type(e).__name__.upper(),
                "checked_at": checked_at,
                "needs_relogin": False,
            }
        finally:
            trim_memory()

    async def delete_account(self, account_name: str) -> bool:
        """
        删除账号（删除 session 文件）

        Args:
            account_name: 账号名称

        Returns:
            是否成功删除
        """
        # 确保释放资源
        account_name = self._normalize_account_name(account_name)
        from tg_signer.core import close_client_by_name

        # 清理同账号可能残留的待验证登录/扫码会话
        for key, value in list(_login_sessions.items()):
            if isinstance(value, dict) and value.get("account_name") == account_name:
                popped = _login_sessions.pop(key, None)
                if popped:
                    old_client = popped.get("client")
                    if old_client is not None:
                        await self._disconnect_with_timeout(old_client)
                    self._release_session_lock(popped)
        for qr_id, qr_val in list(_qr_login_sessions.items()):
            if isinstance(qr_val, dict) and qr_val.get("account_name") == account_name:
                try:
                    await self._cleanup_qr_login(qr_id, preserve_session=False)
                except Exception:
                    pass

        # 尝试关闭 active client
        try:
            await close_client_by_name(account_name, workdir=self.session_dir)
        except Exception as e:
            logger.debug(f"关闭 Account Client 失败: {e}")

        session_file = self.session_dir / f"{account_name}.session"
        journal_file = self.session_dir / f"{account_name}.session-journal"
        shm_file = self.session_dir / f"{account_name}.session-shm"
        wal_file = self.session_dir / f"{account_name}.session-wal"
        session_string_file = self.session_dir / f"{account_name}.session_string"

        has_session_file = (
            session_file.exists()
            or journal_file.exists()
            or shm_file.exists()
            or wal_file.exists()
        )
        has_session_string = bool(
            get_account_session_string(account_name)
            or load_session_string_file(self.session_dir, account_name)
        )
        has_session_string_file = session_string_file.exists()
        account_in_store = account_name in list_account_names()

        if not (
            has_session_file
            or has_session_string
            or has_session_string_file
            or account_in_store
        ):
            return False

        try:
            if session_file.exists():
                session_file.unlink()

            # 同时删除可能存在的 .session-journal 文件
            if journal_file.exists():
                journal_file.unlink()

            # 删除 shm 和 wal 文件 (sqlite3)
            if shm_file.exists():
                shm_file.unlink()

            if wal_file.exists():
                wal_file.unlink()

            if session_string_file.exists():
                session_string_file.unlink()

            if has_session_string or account_in_store:
                delete_account_session_string(account_name)

            # 确保 .session_string 残留被清理
            delete_session_string_file(self.session_dir, account_name)

            # 更新缓存
            if self._accounts_cache is not None:
                self._accounts_cache = [
                    acc for acc in self._accounts_cache if acc["name"] != account_name
                ]

            return True
        except OSError:
            return False

    async def rename_account(
        self,
        account_name: str,
        new_account_name: str,
    ) -> str:
        account_name = self._normalize_account_name(account_name)
        new_account_name = self._normalize_account_name(new_account_name)
        if account_name == new_account_name:
            return account_name

        accounts = self.list_accounts(force_refresh=True)
        existing_by_lower = {
            str(item.get("name") or "").strip().lower(): str(item.get("name") or "").strip()
            for item in accounts
            if str(item.get("name") or "").strip()
        }

        actual_account_name = existing_by_lower.get(account_name.lower())
        if not actual_account_name:
            raise ValueError(f"账号 {account_name} 不存在")

        conflict_name = existing_by_lower.get(new_account_name.lower())
        if conflict_name and conflict_name.lower() != actual_account_name.lower():
            raise ValueError(f"账号 {new_account_name} 已存在")

        ordered_names = sorted(
            {actual_account_name, new_account_name},
            key=lambda value: value.lower(),
        )
        first_lock = get_account_lock(ordered_names[0])
        second_lock = get_account_lock(ordered_names[-1])

        from tg_signer.core import close_client_by_name

        async def _perform_rename() -> None:
            await close_client_by_name(
                actual_account_name,
                workdir=self.session_dir,
            )
            if new_account_name.lower() != actual_account_name.lower():
                await close_client_by_name(
                    new_account_name,
                    workdir=self.session_dir,
                )

            session_paths = [
                (
                    self.session_dir / f"{actual_account_name}.session",
                    self.session_dir / f"{new_account_name}.session",
                ),
                (
                    self.session_dir / f"{actual_account_name}.session-journal",
                    self.session_dir / f"{new_account_name}.session-journal",
                ),
                (
                    self.session_dir / f"{actual_account_name}.session-shm",
                    self.session_dir / f"{new_account_name}.session-shm",
                ),
                (
                    self.session_dir / f"{actual_account_name}.session-wal",
                    self.session_dir / f"{new_account_name}.session-wal",
                ),
                (
                    self.session_dir / f"{actual_account_name}.session_string",
                    self.session_dir / f"{new_account_name}.session_string",
                ),
            ]

            for source, target in session_paths:
                self._move_path(source, target)

            rename_account_entry(actual_account_name, new_account_name)
            self._rename_pending_login_records(actual_account_name, new_account_name)

            from backend.services.sign_tasks import get_sign_task_service

            get_sign_task_service().rename_account_references(
                actual_account_name,
                new_account_name,
            )

            self._accounts_cache = None

        async with first_lock:
            if second_lock is first_lock:
                await _perform_rename()
            else:
                async with second_lock:
                    await _perform_rename()

        return new_account_name

    async def start_login(
        self, account_name: str, phone_number: str, proxy: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        开始登录流程（发送验证码）

        这个方法会：
        1. 创建 Pyrogram 客户端
        2. 发送验证码到手机
        3. 返回 phone_code_hash 用于后续验证

        Args:
            account_name: 账号名称
            phone_number: 手机号（国际格式，如 +8613800138000）
            proxy: 代理地址（可选）

        Returns:
            包含 phone_code_hash 的字典
        """
        import gc

        account_name = self._normalize_account_name(account_name)
        phone_number = str(phone_number or "").strip()
        if not phone_number or len(phone_number) > 32:
            raise ValueError("手机号格式无效，请使用国际格式（如 +8613800138000）")

        from pyrogram import Client
        from pyrogram.errors import FloodWait, PhoneNumberInvalid

        from tg_signer.core import close_client_by_name

        account_lock = get_account_lock(account_name)
        session_mode = get_session_mode()
        global_semaphore = get_global_semaphore()

        # 0. 先回收已过期的待验证短信登录会话，防止废弃连接与账号锁常驻内存
        await self.reap_expired_login_sessions()

        # 1. 清理全局 _login_sessions 中同账号可能存在的残留连接（精确按 account_name 匹配，避免 acc 误杀 acc_2）
        for key, value in list(_login_sessions.items()):
            if isinstance(value, dict) and value.get("account_name") == account_name:
                popped = _login_sessions.pop(key, None)
                if popped is None:
                    continue
                old_client = popped.get("client")
                if old_client:
                    await self._disconnect_with_timeout(old_client)
                self._release_session_lock(popped)

        if len(_login_sessions) >= _MAX_PENDING_LOGIN_SESSIONS:
            raise ValueError("当前待验证登录会话过多，请稍后再试")

        # 获取账号锁，避免与任务并发写 session
        await account_lock.acquire()
        lock_state = {"lock": account_lock, "lock_released": False}

        def _release_account_lock() -> None:
            self._release_session_lock(lock_state)

        # 2. 确保没有后台任务占用
        try:
            await close_client_by_name(account_name, workdir=self.session_dir)
        except Exception as e:
            logger.debug(f"start_login 清理后台客户端失败: {e}")

        # 3. 强制垃圾回收，释放可能的未关闭文件句柄 (Windows 特性)
        gc.collect()

        # 获取 API credentials
        from backend.services.config import get_config_service

        config_service = get_config_service()
        tg_config = config_service.get_telegram_config()
        api_id = tg_config.get("api_id")
        api_hash = tg_config.get("api_hash")

        env_api_id = os.getenv("TG_API_ID") or None
        env_api_hash = os.getenv("TG_API_HASH") or None
        if env_api_id:
            api_id = env_api_id
        if env_api_hash:
            api_hash = env_api_hash

        try:
            api_id = int(api_id) if api_id is not None else None
        except (TypeError, ValueError):
            api_id = None

        if isinstance(api_hash, str):
            api_hash = api_hash.strip()

        if not api_id or not api_hash:
            _release_account_lock()
            raise ValueError("Telegram API ID / API Hash 未配置或无效")

        if not proxy:
            global_proxy = config_service.get_global_settings().get("global_proxy")
            if global_proxy:
                proxy = global_proxy

        proxy_dict = build_proxy_dict(proxy) if proxy else None
        # 4. 如果是重新登录，尝试先清理旧的 session 文件 (避免 SQLite 锁或损坏)
        # 注意: 如果 session 有效但用户只是想重登，删除也没问题，因为反正要重新验证
        if session_mode == "file":
            session_file = self.session_dir / f"{account_name}.session"
            if session_file.exists():
                try:
                    # 尝试删除主文件
                    session_file.unlink()
                    # 顺便删掉 journal/wal/shm
                    for ext in [".session-journal", ".session-wal", ".session-shm"]:
                        aux_file = self.session_dir / f"{account_name}{ext}"
                        if aux_file.exists():
                            aux_file.unlink()
                except OSError as e:
                    # 如果删除失败，说明真的被锁得很死，或者权限问题
                    logger.debug(f"删除旧 Session 文件失败: {e} - 可能文件仍被占用")
                    # 这里不抛出异常，尝试继续，也许 Pyrogram 能处理?
                    # 但通常 "unable to open database file" 就是因为这个。
                    pass

        resolved_session_dir = self.session_dir.resolve()
        resolved_session_dir.mkdir(parents=True, exist_ok=True)
        client_kwargs = {
            "name": account_name,
            "workdir": str(resolved_session_dir),
            "api_id": api_id,
            "api_hash": api_hash,
            "proxy": proxy_dict,
            "in_memory": session_mode == "string",
            # 手机号验证码登录不依赖 updates，关闭可减少 flood/timeout 噪音
            "no_updates": True,
        }
        client = Client(**client_kwargs)

        try:
            async with global_semaphore:
                await asyncio.wait_for(client.connect(), timeout=30.0)

                self._accounts_cache = None

                if hasattr(client, "storage") and getattr(client.storage, "conn", None):
                    try:
                        client.storage.conn.execute("PRAGMA journal_mode=WAL")
                        client.storage.conn.execute("PRAGMA busy_timeout=30000")
                    except Exception:
                        pass

                sent_code = await asyncio.wait_for(
                    client.send_code(phone_number), timeout=30.0
                )

            session_key = f"{account_name}_{phone_number}"
            lock_state["lock_released"] = True
            _login_sessions[session_key] = {
                "client": client,
                "phone_code_hash": sent_code.phone_code_hash,
                "phone_number": phone_number,
                "lock": account_lock,
                "lock_released": False,
                "account_name": account_name,
                "created_at": time.monotonic(),
            }

            return {
                "phone_code_hash": sent_code.phone_code_hash,
                "phone_number": phone_number,
                "account_name": account_name,
            }

        except PhoneNumberInvalid:
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise ValueError("手机号格式无效，请使用国际格式（如 +8613800138000）")
        except FloodWait as e:
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise ValueError(f"请求过于频繁，请等待 {e.value} 秒后重试")
        except asyncio.TimeoutError:
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise ValueError("连接 Telegram 或发送验证码超时，请检查网络或代理")
        except asyncio.CancelledError:
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise
        except Exception as e:
            safe_err = redact_sensitive_text(str(e))
            logger.warning(
                "start_login failed for %s: %s",
                account_name,
                safe_err,
            )
            await self._disconnect_with_timeout(client)
            _release_account_lock()

            if (
                "database is locked" in safe_err
                or "unable to open database file" in safe_err
            ):
                raise ValueError(
                    f"会话文件被占用，请稍后重试或重启程序。错误: {safe_err}"
                )

            raise ValueError(f"发送验证码失败: {safe_err}")

    async def verify_login(
        self,
        account_name: str,
        phone_number: str,
        phone_code: str,
        phone_code_hash: str,
        password: Optional[str] = None,
        proxy: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        验证登录（输入验证码和可选的2FA密码）

        Args:
            account_name: 账号名称
            phone_number: 手机号
            phone_code: 验证码
            phone_code_hash: 从 start_login 返回的 hash
            password: 2FA 密码（可选）
            proxy: 代理地址（可选）

        Returns:
            登录结果
        """
        account_name = self._normalize_account_name(account_name)

        from pyrogram.errors import (
            PasswordHashInvalid,
            PhoneCodeExpired,
            PhoneCodeInvalid,
            SessionPasswordNeeded,
        )

        # 尝试从全局字典获取之前的 client
        phone_number = str(phone_number or "").strip()
        session_key = f"{account_name}_{phone_number}"
        session_data = _login_sessions.get(session_key)

        if not session_data:
            raise ValueError("登录会话已过期，请重新发送验证码")

        created_at = float(session_data.get("created_at") or 0.0)
        if created_at and (time.monotonic() - created_at) >= _LOGIN_SESSION_TTL_SECONDS:
            popped = _login_sessions.pop(session_key, None)
            if popped is not None:
                await self._disconnect_with_timeout(popped.get("client"))
                self._release_session_lock(popped)
            raise ValueError("登录会话已过期，请重新发送验证码")

        client = session_data["client"]
        session_mode = get_session_mode()
        global_semaphore = get_global_semaphore()

        account_lock = session_data.get("lock")

        def _release_account_lock() -> None:
            self._release_session_lock(session_data)

        async def _persist_session_string() -> None:
            if session_mode != "string":
                return
            session_string = await client.export_session_string()
            if not session_string:
                raise ValueError("导出 session_string 失败")
            set_account_session_string(account_name, session_string)
            save_session_string_file(self.session_dir, account_name, session_string)
            set_account_status(
                account_name,
                status="connected",
                message="",
                code="OK",
                needs_relogin=False,
            )
            self._accounts_cache = None

        def _persist_proxy_setting() -> None:
            nonlocal proxy
            if not proxy:
                from backend.services.config import get_config_service
                global_proxy = get_config_service().get_global_settings().get("global_proxy")
                if global_proxy:
                    proxy = global_proxy
            if proxy:
                from backend.utils.tg_session import set_account_profile

                set_account_profile(account_name, proxy=proxy)

        if account_lock and not account_lock.locked():
            await account_lock.acquire()
            session_data["lock_released"] = False

        try:
            async with global_semaphore:
                # 重新连接 (因为 start_login 中断开了)
                if not client.is_connected:
                    await client.connect()

                # 移除验证码中的空格和横线
                phone_code = phone_code.strip().replace(" ", "").replace("-", "")

                # 尝试使用验证码登录
                try:
                    await client.sign_in(phone_number, phone_code_hash, phone_code)

                    # 登录成功，获取用户信息
                    me = await client.get_me()
                    await _persist_session_string()
                    _persist_proxy_setting()
                    set_account_status(
                        account_name,
                        status="connected",
                        message="",
                        code="OK",
                        needs_relogin=False,
                    )

                    # 断开连接并清理
                    await client.disconnect()
                    _login_sessions.pop(session_key, None)
                    self._accounts_cache = None
                    _release_account_lock()

                    return {
                        "success": True,
                        "user_id": me.id,
                        "first_name": me.first_name,
                        "username": me.username,
                    }

                except SessionPasswordNeeded:
                    # 需要 2FA 密码
                    if not password:
                        # 不断开连接，等待用户输入 2FA 密码
                        raise ValueError("此账号启用了两步验证，请输入 2FA 密码")

                    # 使用 2FA 密码登录
                    try:
                        await client.check_password(password)
                        me = await client.get_me()
                        await _persist_session_string()
                        _persist_proxy_setting()
                        set_account_status(
                            account_name,
                            status="connected",
                            message="",
                            code="OK",
                            needs_relogin=False,
                        )

                        # 断开连接并清理
                        await client.disconnect()
                        _login_sessions.pop(session_key, None)
                        self._accounts_cache = None
                        _release_account_lock()

                        return {
                            "success": True,
                            "user_id": me.id,
                            "first_name": me.first_name,
                            "username": me.username,
                        }
                    except PasswordHashInvalid:
                        raise ValueError("2FA 密码错误")

        except PhoneCodeInvalid:
            # 清理 session
            await self._disconnect_with_timeout(client)
            _login_sessions.pop(session_key, None)
            _release_account_lock()
            raise ValueError("验证码错误，请检查验证码是否正确")
        except PhoneCodeExpired:
            # 清理 session
            await self._disconnect_with_timeout(client)
            _login_sessions.pop(session_key, None)
            _release_account_lock()
            raise ValueError("验证码已过期，请重新获取")
        except asyncio.CancelledError:
            await self._disconnect_with_timeout(client)
            _login_sessions.pop(session_key, None)
            _release_account_lock()
            raise
        except ValueError as e:
            # 如果是 2FA 错误，不清理 session，允许用户重试输入两步验证密码
            err_msg = redact_sensitive_text(str(e))
            if "两步验证" not in err_msg and "2FA" not in err_msg:
                await self._disconnect_with_timeout(client)
                _login_sessions.pop(session_key, None)
                _release_account_lock()
            raise ValueError(err_msg) from e
        except Exception as e:
            # 清理 session
            await self._disconnect_with_timeout(client)
            _login_sessions.pop(session_key, None)
            _release_account_lock()

            # 更详细的错误信息
            error_msg = redact_sensitive_text(str(e))
            if "PHONE_CODE_INVALID" in error_msg:
                raise ValueError("验证码错误，请检查验证码是否正确")
            elif "PHONE_CODE_EXPIRED" in error_msg:
                raise ValueError("验证码已过期，请重新获取")
            elif "SESSION_PASSWORD_NEEDED" in error_msg:
                raise ValueError("此账号启用了两步验证，请输入 2FA 密码")
            else:
                raise ValueError(f"登录失败: {error_msg}")

    async def _persist_client_session(
        self, client, account_name: str, proxy: Optional[str] = None
    ) -> None:
        session_mode = get_session_mode()
        if session_mode == "string":
            session_string = await client.export_session_string()
            if not session_string:
                raise ValueError("导出 session_string 失败")
            set_account_session_string(account_name, session_string)
            save_session_string_file(self.session_dir, account_name, session_string)
            set_account_status(
                account_name,
                status="connected",
                message="",
                code="OK",
                needs_relogin=False,
            )
        else:
            # 即使在 file 模式，也尝试保存 session_string 作为降级方案
            try:
                session_string = await client.export_session_string()
            except Exception:
                session_string = None
            if session_string:
                try:
                    set_account_session_string(account_name, session_string)
                    save_session_string_file(self.session_dir, account_name, session_string)
                    set_account_status(
                        account_name,
                        status="connected",
                        message="",
                        code="OK",
                        needs_relogin=False,
                    )
                except Exception:
                    pass
        if not proxy:
            from backend.services.config import get_config_service
            global_proxy = get_config_service().get_global_settings().get("global_proxy")
            if global_proxy:
                proxy = global_proxy
        if proxy:
            from backend.utils.tg_session import set_account_profile

            set_account_profile(account_name, proxy=proxy)
        set_account_status(
            account_name,
            status="connected",
            message="",
            code="OK",
            needs_relogin=False,
        )
        self._accounts_cache = None

    def _log_qr_state(
        self, login_id: str, state: str, data: Optional[Dict[str, Any]] = None
    ) -> None:
        if not login_id:
            return
        if data is not None:
            last_state = data.get("last_state_logged")
            if last_state == state:
                return
            data["last_state_logged"] = state
        logger.info("qr_login state=%s login_id=%s", state, login_id)

    async def _apply_migrate_auth(self, client, data: Dict[str, Any]) -> None:
        migrate_dc_id = data.get("migrate_dc_id")
        migrate_auth_key = data.get("migrate_auth_key")
        if migrate_dc_id and migrate_auth_key:
            try:
                await client.storage.dc_id(migrate_dc_id)
                await client.storage.auth_key(migrate_auth_key)
            except Exception:
                pass

    @staticmethod
    def _capture_migrate_auth(data: Dict[str, Any], session: Any) -> None:
        if not session:
            return
        try:
            auth_key = getattr(session, "auth_key", None)
            dc_id = getattr(session, "dc_id", None)
            if auth_key:
                data["migrate_auth_key"] = auth_key
            if dc_id:
                data["migrate_dc_id"] = dc_id
        except Exception:
            pass

    async def _cleanup_qr_login(self, login_id: str, preserve_session: bool = False) -> None:
        data = _qr_login_sessions.pop(login_id, None)
        if not data:
            return
        expire_task = data.get("expire_task")
        current_task = asyncio.current_task()
        if (
            expire_task is not None
            and expire_task is not current_task
            and not expire_task.done()
        ):
            expire_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await expire_task
        client = data.get("client")
        handler = data.get("handler")
        if client and handler:
            try:
                client.remove_handler(*handler)
            except Exception:
                pass
        if client:
            await self._stop_or_disconnect_with_timeout(client)
        if not preserve_session:
            session_mode = get_session_mode()
            if session_mode == "file":
                account_name = data.get("account_name")
                if account_name:
                    session_file = self.session_dir / f"{account_name}.session"
                    if session_file.exists():
                        try:
                            session_file.unlink()
                            for ext in [".session-journal", ".session-wal", ".session-shm"]:
                                aux_file = self.session_dir / f"{account_name}{ext}"
                                if aux_file.exists():
                                    aux_file.unlink()
                        except Exception:
                            pass
        self._release_session_lock(data)
        trim_memory()

    def _extend_qr_expires(self, data: Dict[str, Any], min_seconds: int = 300) -> None:
        now = int(time.time())
        min_expires = now + min_seconds
        current = int(data.get("expires_ts") or 0)
        if current < min_expires:
            data["expires_ts"] = min_expires
            data["expires_at"] = utc_from_timestamp_iso_z(min_expires)

    async def _expire_qr_login(self, login_id: str, expires_ts: int) -> None:
        while True:
            wait_seconds = max(0, int(expires_ts - time.time()))
            if wait_seconds:
                await asyncio.sleep(wait_seconds)
            data = _qr_login_sessions.get(login_id)
            if not data:
                return
            current_expires = int(data.get("expires_ts") or 0)
            if current_expires > expires_ts:
                expires_ts = current_expires
                continue
            data["status"] = "expired"
            self._log_qr_state(login_id, "expired", data)
            await self._cleanup_qr_login(login_id)
            return

    async def start_qr_login(
        self, account_name: str, proxy: Optional[str] = None
    ) -> Dict[str, Any]:
        import gc

        account_name = self._normalize_account_name(account_name)
        phone_number = str(phone_number or "").strip()
        if not phone_number or len(phone_number) > 32:
            raise ValueError("手机号格式无效，请使用国际格式（如 +8613800138000）")

        from pyrogram import Client, handlers, raw
        from pyrogram.errors import FloodWait

        from tg_signer.core import close_client_by_name

        account_lock = get_account_lock(account_name)
        session_mode = get_session_mode()
        global_semaphore = get_global_semaphore()

        # 0. 先回收已过期的待验证登录会话，并在加锁/清理旧会话文件前检查上限
        await self.reap_expired_login_sessions()

        # 清理同账号残留的扫码会话
        for key, value in list(_qr_login_sessions.items()):
            if value.get("account_name") == account_name:
                await self._cleanup_qr_login(key)

        if len(_qr_login_sessions) >= _MAX_PENDING_LOGIN_SESSIONS:
            raise ValueError("当前待扫码登录会话过多，请稍后再试")

        await account_lock.acquire()
        qr_lock_state = {"lock": account_lock, "lock_released": False}

        def _release_account_lock() -> None:
            self._release_session_lock(qr_lock_state)

        # 清理后台客户端
        try:
            await close_client_by_name(account_name, workdir=self.session_dir)
        except Exception:
            pass

        gc.collect()

        # API credentials
        from backend.services.config import get_config_service

        config_service = get_config_service()
        tg_config = config_service.get_telegram_config()
        api_id = os.getenv("TG_API_ID") or tg_config.get("api_id")
        api_hash = os.getenv("TG_API_HASH") or tg_config.get("api_hash")

        try:
            api_id = int(api_id) if api_id is not None else None
        except (TypeError, ValueError):
            api_id = None

        if isinstance(api_hash, str):
            api_hash = api_hash.strip()

        if not api_id or not api_hash:
            _release_account_lock()
            raise ValueError("Telegram API ID / API Hash 未配置或无效")

        if not proxy:
            global_proxy = config_service.get_global_settings().get("global_proxy")
            if global_proxy:
                proxy = global_proxy

        proxy_dict = build_proxy_dict(proxy) if proxy else None

        # 清理旧 session 文件（与手机号登录保持一致）
        if session_mode == "file":
            session_file = self.session_dir / f"{account_name}.session"
            if session_file.exists():
                try:
                    session_file.unlink()
                    for ext in [".session-journal", ".session-wal", ".session-shm"]:
                        aux_file = self.session_dir / f"{account_name}{ext}"
                        if aux_file.exists():
                            aux_file.unlink()
                except OSError:
                    pass

        resolved_session_dir = self.session_dir.resolve()
        resolved_session_dir.mkdir(parents=True, exist_ok=True)
        client_kwargs = {
            "name": account_name,
            "workdir": str(resolved_session_dir),
            "api_id": api_id,
            "api_hash": api_hash,
            "proxy": proxy_dict,
            "in_memory": session_mode == "string",
        }
        # QR 登录依赖 UpdateLoginToken，必须启用 updates（无论 session 模式）
        client_kwargs["no_updates"] = False
        client = Client(**client_kwargs)

        try:
            async with global_semaphore:
                await client.connect()

                if hasattr(client, "storage") and getattr(client.storage, "conn", None):
                    try:
                        client.storage.conn.execute("PRAGMA journal_mode=WAL")
                        client.storage.conn.execute("PRAGMA busy_timeout=30000")
                    except Exception:
                        pass

                result = await client.invoke(
                    raw.functions.auth.ExportLoginToken(
                        api_id=api_id, api_hash=api_hash, except_ids=[]
                    )
                )

            token_bytes = getattr(result, "token", None)
            if not token_bytes:
                raise ValueError("获取二维码 token 失败")

            token_expires = getattr(result, "expires", None)
            expires_ts = self._normalize_login_token_expires(token_expires)
            expires_at = utc_from_timestamp_iso_z(expires_ts)
            qr_uri = "tg://login?token=" + base64.urlsafe_b64encode(
                token_bytes
            ).decode("utf-8")

            login_id = secrets.token_urlsafe(16)

            session_data = {
                "account_name": account_name,
                "proxy": proxy,
                "client": client,
                "token": token_bytes,
                "created_at": time.time(),
                "expires_ts": expires_ts,
                "expires_at": expires_at,
                "status": "waiting_scan",
                "scan_seen": False,
                "lock": account_lock,
                "lock_released": False,
                "migrate_dc_id": getattr(result, "dc_id", None),
                "api_id": api_id,
                "api_hash": api_hash,
                "handler": None,
            }
            qr_lock_state["lock_released"] = True
            _qr_login_sessions[login_id] = session_data
            self._log_qr_state(login_id, "waiting_scan", session_data)

            # 监听扫码更新
            try:
                # 初始化 updates/dispatcher，确保后续 stop 能完整关闭
                try:
                    if not getattr(client, "is_initialized", False):
                        await client.initialize()
                except Exception:
                    try:
                        await client.dispatcher.start()
                    except Exception:
                        pass

                async def _raw_handler(_, update, __, ___):
                    if not isinstance(update, raw.types.UpdateLoginToken):
                        return
                    data = _qr_login_sessions.get(login_id)
                    if data and data.get("status") in ("waiting_scan", "scanned_wait_confirm"):
                        new_token = getattr(update, "token", None)
                        if new_token:
                            data["token"] = new_token
                        token_expires = getattr(update, "expires", None)
                        if token_expires:
                            data["expires_ts"] = self._normalize_login_token_expires(
                                token_expires
                            )
                            data["expires_at"] = utc_from_timestamp_iso_z(
                                data["expires_ts"]
                            )
                        data["scan_seen"] = True
                        data["status"] = "scanned_wait_confirm"
                        self._log_qr_state(login_id, "scanned_wait_confirm", data)

                handler = client.add_handler(handlers.RawUpdateHandler(_raw_handler))
                session_data["handler"] = handler
            except Exception:
                pass

            session_data["expire_task"] = create_logged_task(
                self._expire_qr_login(login_id, expires_ts),
                logger=logger,
                description=f"QR login expiry watcher {login_id}",
            )

            return {
                "login_id": login_id,
                "qr_uri": qr_uri,
                "expires_at": expires_at,
            }

        except FloodWait as e:
            if "login_id" in locals():
                popped = _qr_login_sessions.pop(login_id, None)
                if popped:
                    self._release_session_lock(popped)
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise ValueError(f"请求过于频繁，请等待 {e.value} 秒后重试")
        except asyncio.CancelledError:
            if "login_id" in locals():
                popped = _qr_login_sessions.pop(login_id, None)
                if popped:
                    self._release_session_lock(popped)
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise
        except Exception as e:
            if "login_id" in locals():
                popped = _qr_login_sessions.pop(login_id, None)
                if popped:
                    self._release_session_lock(popped)
            await self._disconnect_with_timeout(client)
            _release_account_lock()
            raise ValueError(f"获取二维码失败: {redact_sensitive_text(str(e))}")

    async def get_qr_login_status(self, login_id: str) -> Dict[str, Any]:
        from pyrogram import raw, types
        from pyrogram.errors import FloodWait, SessionPasswordNeeded, Unauthorized
        from pyrogram.methods.messages.inline_session import get_session

        data = _qr_login_sessions.get(login_id)
        if not data:
            return {
                "status": "expired",
                "message": "二维码已过期或不存在",
            }

        if time.time() >= data.get("expires_ts", 0):
            self._log_qr_state(login_id, "expired", data)
            await self._cleanup_qr_login(login_id)
            return {
                "status": "expired",
                "message": "二维码已过期",
            }

        if data.get("status") == "password_required":
            self._log_qr_state(login_id, "password_required", data)
            return {
                "status": "password_required",
                "expires_at": data.get("expires_at"),
                "message": "需要 2FA 密码",
            }

        # 扫码后状态保持，避免回退到 waiting_scan
        if data.get("status") == "scanned_wait_confirm":
            data["scan_seen"] = True
            self._extend_qr_expires(data)

        # 未扫码时不要调用 ImportLoginToken，避免服务端轮转 token 导致二维码失效
        if not data.get("scan_seen") and data.get("status") == "waiting_scan":
            self._log_qr_state(login_id, "waiting_scan", data)
            return {
                "status": "waiting_scan",
                "expires_at": data.get("expires_at"),
            }

        client = data.get("client")
        token = data.get("token")
        migrate_dc_id = data.get("migrate_dc_id")

        async def _finalize_login(login_result: Any) -> Dict[str, Any]:
            # 标记授权用户
            user = types.User._parse(client, login_result.authorization.user)
            await client.storage.user_id(user.id)
            await client.storage.is_bot(False)
            data["authorized"] = True
            data["authorized_user"] = user

            # 获取用户信息并持久化会话
            try:
                try:
                    me = await client.get_me()
                except Exception:
                    me = user

                try:
                    password_state = await client.get_password()
                except Exception:
                    password_state = None

                if password_state and getattr(password_state, "has_password", False):
                    data["status"] = "password_required"
                    data["scan_seen"] = True
                    self._extend_qr_expires(data)
                    self._log_qr_state(login_id, "password_required", data)
                    return {
                        "status": "password_required",
                        "expires_at": data.get("expires_at"),
                        "message": "需要 2FA 密码",
                    }

                await self._apply_migrate_auth(client, data)
                await self._persist_client_session(
                    client, data.get("account_name"), data.get("proxy")
                )
            except SessionPasswordNeeded:
                data["status"] = "password_required"
                data["scan_seen"] = True
                self._extend_qr_expires(data)
                self._log_qr_state(login_id, "password_required", data)
                return {
                    "status": "password_required",
                    "expires_at": data.get("expires_at"),
                    "message": "需要 2FA 密码",
                }

            self._log_qr_state(login_id, "success", data)
            account_name = data.get("account_name")
            await self._cleanup_qr_login(login_id, preserve_session=True)

            account = None
            try:
                accounts = self.list_accounts(force_refresh=True)
                account = next(
                    (acc for acc in accounts if acc.get("name") == account_name),
                    None,
                )
            except Exception:
                account = None

            return {
                "status": "success",
                "message": "登录成功",
                "account": account,
                "user_id": me.id,
                "first_name": me.first_name,
                "username": me.username,
            }

        try:
            if not client.is_connected:
                await client.connect()

            result = None
            # 扫码确认后应再次调用 ExportLoginToken（官方流程）
            if data.get("status") == "scanned_wait_confirm":
                now = time.time()
                last_import_ts = data.get("last_import_ts", 0)
                if now - last_import_ts < 2:
                    status = (
                        "scanned_wait_confirm"
                        if data.get("scan_seen")
                        else data.get("status", "waiting_scan")
                    )
                    self._log_qr_state(login_id, status, data)
                    return {
                        "status": status,
                        "expires_at": data.get("expires_at"),
                    }
                data["last_import_ts"] = now

                token = data.get("token")
                migrate_dc_id = data.get("migrate_dc_id")
                result = None
                if token:
                    try:
                        for _ in range(2):
                            if migrate_dc_id:
                                session = await get_session(client, migrate_dc_id)
                                self._capture_migrate_auth(data, session)
                                result = await session.invoke(
                                    raw.functions.auth.ImportLoginToken(token=token)
                                )
                            else:
                                result = await client.invoke(
                                    raw.functions.auth.ImportLoginToken(token=token)
                                )

                            if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
                                migrate_dc_id = result.dc_id
                                token = result.token
                                data["migrate_dc_id"] = migrate_dc_id
                                data["token"] = token
                                continue
                            break
                    except SessionPasswordNeeded:
                        data["status"] = "password_required"
                        data["scan_seen"] = True
                        data["authorized"] = True
                        self._extend_qr_expires(data)
                        self._log_qr_state(login_id, "password_required", data)
                        return {
                            "status": "password_required",
                            "expires_at": data.get("expires_at"),
                            "message": "需要 2FA 密码",
                        }
                    except Exception:
                        pass

                if isinstance(result, raw.types.auth.LoginTokenSuccess):
                    return await _finalize_login(result)
                if isinstance(result, raw.types.auth.LoginToken):
                    token_expires = getattr(result, "expires", None)
                    if token_expires:
                        data["expires_ts"] = self._normalize_login_token_expires(
                            token_expires
                        )
                        data["expires_at"] = utc_from_timestamp_iso_z(
                            data["expires_ts"]
                        )
                    if result.token:
                        data["token"] = result.token
                    data["status"] = "scanned_wait_confirm"

                # fallback: 再次调用 ExportLoginToken 获取最终状态（符合官方流程）
                if result is None or isinstance(result, raw.types.auth.LoginToken):
                    last_export_ts = data.get("last_export_ts", 0)
                    if now - last_export_ts >= 3:
                        api_id = data.get("api_id")
                        api_hash = data.get("api_hash")
                        if not api_id or not api_hash:
                            try:
                                from backend.services.config import get_config_service

                                tg_config = get_config_service().get_telegram_config()
                                api_id = os.getenv("TG_API_ID") or tg_config.get("api_id")
                                api_hash = os.getenv("TG_API_HASH") or tg_config.get("api_hash")
                                try:
                                    api_id = int(api_id) if api_id is not None else None
                                except (TypeError, ValueError):
                                    api_id = None
                                if isinstance(api_hash, str):
                                    api_hash = api_hash.strip()
                                if api_id and api_hash:
                                    data["api_id"] = api_id
                                    data["api_hash"] = api_hash
                            except Exception:
                                api_id = None
                                api_hash = None

                        if api_id and api_hash:
                            data["last_export_ts"] = now
                            try:
                                export_result = await client.invoke(
                                    raw.functions.auth.ExportLoginToken(
                                        api_id=api_id, api_hash=api_hash, except_ids=[]
                                    )
                                )
                                if isinstance(export_result, raw.types.auth.LoginTokenSuccess):
                                    return await _finalize_login(export_result)
                                if isinstance(export_result, raw.types.auth.LoginTokenMigrateTo):
                                    data["migrate_dc_id"] = export_result.dc_id
                                    data["token"] = export_result.token
                                    try:
                                        session = await get_session(client, export_result.dc_id)
                                        self._capture_migrate_auth(data, session)
                                        migrate_result = await session.invoke(
                                            raw.functions.auth.ImportLoginToken(token=export_result.token)
                                        )
                                        if isinstance(migrate_result, raw.types.auth.LoginTokenSuccess):
                                            return await _finalize_login(migrate_result)
                                    except SessionPasswordNeeded:
                                        data["status"] = "password_required"
                                        data["scan_seen"] = True
                                        self._extend_qr_expires(data)
                                        self._log_qr_state(login_id, "password_required", data)
                                        return {
                                            "status": "password_required",
                                            "expires_at": data.get("expires_at"),
                                            "message": "需要 2FA 密码",
                                        }
                                    except Exception:
                                        pass
                                elif isinstance(export_result, raw.types.auth.LoginToken):
                                    token_expires = getattr(export_result, "expires", None)
                                    if token_expires:
                                        data["expires_ts"] = self._normalize_login_token_expires(
                                            token_expires
                                        )
                                        data["expires_at"] = utc_from_timestamp_iso_z(
                                            data["expires_ts"]
                                        )
                                    if export_result.token:
                                        data["token"] = export_result.token
                                    data["status"] = "scanned_wait_confirm"
                            except Exception:
                                pass

            status = (
                "scanned_wait_confirm"
                if data.get("scan_seen")
                else data.get("status", "waiting_scan")
            )
            self._log_qr_state(login_id, status, data)
            return {
                "status": status,
                "expires_at": data.get("expires_at"),
            }

        except FloodWait as e:
            self._log_qr_state(login_id, "failed", data)
            await self._cleanup_qr_login(login_id)
            return {
                "status": "failed",
                "message": f"请求过于频繁，请等待 {e.value} 秒后重试",
            }
        except SessionPasswordNeeded:
            data = _qr_login_sessions.get(login_id)
            if data:
                data["status"] = "password_required"
                data["scan_seen"] = True
                self._extend_qr_expires(data)
                data["authorized"] = True
                self._log_qr_state(login_id, "password_required", data)
            return {
                "status": "password_required",
                "expires_at": data.get("expires_at") if data else None,
                "message": "需要 2FA 密码",
            }
        except Unauthorized:
            self._log_qr_state(login_id, "failed", data)
            await self._cleanup_qr_login(login_id)
            return {
                "status": "failed",
                "message": "登录失败，请重试",
            }
        except Exception:
            self._log_qr_state(login_id, "failed", data)
            await self._cleanup_qr_login(login_id)
            return {
                "status": "failed",
                "message": "登录失败，请重试",
            }

    async def submit_qr_password(self, login_id: str, password: str) -> Dict[str, Any]:
        from pyrogram import raw, types
        from pyrogram.errors import (
            FloodWait,
            PasswordHashInvalid,
            SessionPasswordNeeded,
            Unauthorized,
        )
        from pyrogram.methods.messages.inline_session import get_session
        from pyrogram.utils import compute_password_check

        password = (password or "").strip()
        if not password:
            raise ValueError("2FA 密码不能为空")

        data = _qr_login_sessions.get(login_id)
        if not data:
            raise ValueError("二维码已过期或不存在")

        if time.time() >= data.get("expires_ts", 0):
            if data.get("status") in {"password_required", "authorized"}:
                self._extend_qr_expires(data)
            else:
                await self._cleanup_qr_login(login_id)
                raise ValueError("二维码已过期")

        client = data.get("client")
        if not client:
            await self._cleanup_qr_login(login_id)
            raise ValueError("登录会话已失效")

        account_lock = data.get("lock")
        if account_lock and not account_lock.locked():
            await account_lock.acquire()
            data["lock_released"] = False

        global_semaphore = get_global_semaphore()

        async def _finalize_password_login(user_fallback=None) -> Dict[str, Any]:
            user_from_password = None
            try:
                if data.get("migrate_dc_id"):
                    session = await get_session(client, data.get("migrate_dc_id"))
                    self._capture_migrate_auth(data, session)
                    auth = await session.invoke(
                        raw.functions.auth.CheckPassword(
                            password=compute_password_check(
                                await session.invoke(raw.functions.account.GetPassword()),
                                password,
                            )
                        )
                    )
                    user_from_password = types.User._parse(client, auth.user)
                    await client.storage.user_id(user_from_password.id)
                    await client.storage.is_bot(False)
                    data["authorized"] = True
                    data["authorized_user"] = user_from_password
                else:
                    user_from_password = await client.check_password(password)
                    data["authorized"] = True
                    data["authorized_user"] = user_from_password
            except PasswordHashInvalid:
                await self._cleanup_qr_login(login_id)
                raise ValueError("两步验证密码错误")

            try:
                if user_from_password is not None:
                    me = user_from_password
                else:
                    me = await client.get_me()
            except Exception:
                me = user_fallback

            await self._apply_migrate_auth(client, data)
            await self._persist_client_session(
                client, data.get("account_name"), data.get("proxy")
            )

            account_name = data.get("account_name")
            self._log_qr_state(login_id, "success", data)
            await self._cleanup_qr_login(login_id, preserve_session=True)

            account = None
            try:
                accounts = self.list_accounts(force_refresh=True)
                account = next(
                    (acc for acc in accounts if acc.get("name") == account_name),
                    None,
                )
            except Exception:
                account = None

            return {
                "status": "success",
                "message": "登录成功",
                "account": account,
                "user_id": getattr(me, "id", None),
                "first_name": getattr(me, "first_name", None),
                "username": getattr(me, "username", None),
            }

        try:
            async with global_semaphore:
                if not client.is_connected:
                    await client.connect()

                async def _ensure_authorized():
                    if data.get("authorized"):
                        return data.get("authorized_user")

                    token = data.get("token")
                    migrate_dc_id = data.get("migrate_dc_id")
                    result = None
                    if token:
                        try:
                            for _ in range(2):
                                if migrate_dc_id:
                                    session = await get_session(client, migrate_dc_id)
                                    self._capture_migrate_auth(data, session)
                                    result = await session.invoke(
                                        raw.functions.auth.ImportLoginToken(token=token)
                                    )
                                else:
                                    result = await client.invoke(
                                        raw.functions.auth.ImportLoginToken(token=token)
                                    )

                                if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
                                    migrate_dc_id = result.dc_id
                                    token = result.token
                                    data["migrate_dc_id"] = migrate_dc_id
                                    data["token"] = token
                                    continue
                                break
                        except SessionPasswordNeeded:
                            data["status"] = "password_required"
                            data["scan_seen"] = True
                            data["authorized"] = True
                            self._extend_qr_expires(data)
                            return data.get("authorized_user")
                        except Exception:
                            result = None

                    if isinstance(result, raw.types.auth.LoginTokenSuccess):
                        user = types.User._parse(client, result.authorization.user)
                        await client.storage.user_id(user.id)
                        await client.storage.is_bot(False)
                        data["authorized"] = True
                        data["authorized_user"] = user
                        return user
                    if isinstance(result, raw.types.auth.LoginToken):
                        token_expires = getattr(result, "expires", None)
                        if token_expires:
                            data["expires_ts"] = self._normalize_login_token_expires(
                                token_expires
                            )
                            data["expires_at"] = utc_from_timestamp_iso_z(
                                data["expires_ts"]
                            )
                        if result.token:
                            data["token"] = result.token

                    api_id = data.get("api_id")
                    api_hash = data.get("api_hash")
                    if not api_id or not api_hash:
                        try:
                            from backend.services.config import get_config_service

                            tg_config = get_config_service().get_telegram_config()
                            api_id = os.getenv("TG_API_ID") or tg_config.get("api_id")
                            api_hash = os.getenv("TG_API_HASH") or tg_config.get(
                                "api_hash"
                            )
                            try:
                                api_id = int(api_id) if api_id is not None else None
                            except (TypeError, ValueError):
                                api_id = None
                            if isinstance(api_hash, str):
                                api_hash = api_hash.strip()
                            if api_id and api_hash:
                                data["api_id"] = api_id
                                data["api_hash"] = api_hash
                        except Exception:
                            api_id = None
                            api_hash = None

                    if api_id and api_hash:
                        try:
                            export_result = await client.invoke(
                                raw.functions.auth.ExportLoginToken(
                                    api_id=api_id, api_hash=api_hash, except_ids=[]
                                )
                            )
                            if isinstance(
                                export_result, raw.types.auth.LoginTokenSuccess
                            ):
                                user = types.User._parse(
                                    client, export_result.authorization.user
                                )
                                await client.storage.user_id(user.id)
                                await client.storage.is_bot(False)
                                data["authorized"] = True
                                data["authorized_user"] = user
                                return user
                            if isinstance(
                                export_result, raw.types.auth.LoginTokenMigrateTo
                            ):
                                data["migrate_dc_id"] = export_result.dc_id
                                data["token"] = export_result.token
                                try:
                                    session = await get_session(
                                        client, export_result.dc_id
                                    )
                                    self._capture_migrate_auth(data, session)
                                    migrate_result = await session.invoke(
                                        raw.functions.auth.ImportLoginToken(
                                            token=export_result.token
                                        )
                                    )
                                    if isinstance(
                                        migrate_result,
                                        raw.types.auth.LoginTokenSuccess,
                                    ):
                                        user = types.User._parse(
                                            client, migrate_result.authorization.user
                                        )
                                        await client.storage.user_id(user.id)
                                        await client.storage.is_bot(False)
                                        data["authorized"] = True
                                        data["authorized_user"] = user
                                        return user
                                except SessionPasswordNeeded:
                                    data["status"] = "password_required"
                                    data["scan_seen"] = True
                                    data["authorized"] = True
                                    self._extend_qr_expires(data)
                                    return data.get("authorized_user")
                                except Exception:
                                    pass
                            elif isinstance(export_result, raw.types.auth.LoginToken):
                                token_expires = getattr(export_result, "expires", None)
                                if token_expires:
                                    data["expires_ts"] = (
                                        self._normalize_login_token_expires(token_expires)
                                    )
                                    data["expires_at"] = utc_from_timestamp_iso_z(
                                        data["expires_ts"]
                                    )
                                if export_result.token:
                                    data["token"] = export_result.token
                        except Exception:
                            pass

                    return data.get("authorized_user")

                if data.get("status") == "password_required" or data.get("authorized"):
                    try:
                        return await _finalize_password_login(
                            data.get("authorized_user")
                        )
                    except Unauthorized:
                        user = await _ensure_authorized()
                        if not data.get("authorized"):
                            self._extend_qr_expires(data)
                            raise ValueError("请先在手机端确认登录")
                        return await _finalize_password_login(user)

                token = data.get("token")
                migrate_dc_id = data.get("migrate_dc_id")
                result = None
                try:
                    for _ in range(2):
                        if migrate_dc_id:
                            session = await get_session(client, migrate_dc_id)
                            self._capture_migrate_auth(data, session)
                            result = await session.invoke(
                                raw.functions.auth.ImportLoginToken(token=token)
                            )
                        else:
                            result = await client.invoke(
                                raw.functions.auth.ImportLoginToken(token=token)
                            )

                        if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
                            migrate_dc_id = result.dc_id
                            token = result.token
                            data["migrate_dc_id"] = migrate_dc_id
                            data["token"] = token
                            continue
                        break
                except SessionPasswordNeeded:
                    data["status"] = "password_required"
                    data["scan_seen"] = True
                    data["authorized"] = True
                    self._extend_qr_expires(data)
                    return await _finalize_password_login()

                if isinstance(result, raw.types.auth.LoginToken):
                    token_expires = getattr(result, "expires", None)
                    if token_expires:
                        data["expires_ts"] = self._normalize_login_token_expires(
                            token_expires
                        )
                        data["expires_at"] = utc_from_timestamp_iso_z(
                            data["expires_ts"]
                        )
                    if data.get("token") != result.token:
                        data["token"] = result.token
                    raise ValueError("请先在手机端确认登录")

                if isinstance(result, raw.types.auth.LoginTokenSuccess):
                    user = types.User._parse(client, result.authorization.user)
                    await client.storage.user_id(user.id)
                    await client.storage.is_bot(False)
                    data["authorized"] = True
                    data["authorized_user"] = user

                    try:
                        try:
                            me = await client.get_me()
                        except Exception:
                            me = user

                        try:
                            password_state = await client.get_password()
                        except Exception:
                            password_state = None

                        if password_state and getattr(password_state, "has_password", False):
                            return await _finalize_password_login(user)

                        await self._apply_migrate_auth(client, data)
                        await self._persist_client_session(
                            client, data.get("account_name"), data.get("proxy")
                        )
                    except SessionPasswordNeeded:
                        data["status"] = "password_required"
                        data["scan_seen"] = True
                        return await _finalize_password_login(user)

                    try:
                        await client.disconnect()
                    except Exception:
                        pass

                    account_name = data.get("account_name")
                    await self._cleanup_qr_login(login_id, preserve_session=True)

                    account = None
                    try:
                        accounts = self.list_accounts(force_refresh=True)
                        account = next(
                            (acc for acc in accounts if acc.get("name") == account_name),
                            None,
                        )
                    except Exception:
                        account = None

                    return {
                        "status": "success",
                        "message": "登录成功",
                        "account": account,
                        "user_id": getattr(me, "id", None),
                        "first_name": getattr(me, "first_name", None),
                        "username": getattr(me, "username", None),
                    }

                raise ValueError("请先在手机端确认登录")

        except FloodWait as e:
            await self._cleanup_qr_login(login_id)
            raise ValueError(f"请求过于频繁，请等待 {e.value} 秒后重试")
        except Unauthorized:
            if data and data.get("status") in {"password_required", "scanned_wait_confirm"}:
                self._extend_qr_expires(data)
                raise ValueError("请先在手机端确认登录")
            await self._cleanup_qr_login(login_id)
            raise ValueError("登录失败，请重试")
        except ValueError:
            raise
        except Exception:
            if data and data.get("status") in {"password_required", "scanned_wait_confirm"}:
                self._extend_qr_expires(data)
                raise ValueError("登录失败，请重试")
            await self._cleanup_qr_login(login_id)
            raise ValueError("登录失败，请重试")

    async def cancel_qr_login(self, login_id: str) -> bool:
        data = _qr_login_sessions.get(login_id)
        if not data:
            return False
        self._log_qr_state(login_id, "cancelled", data)
        await self._cleanup_qr_login(login_id)
        return True

    def login_sync(
        self,
        account_name: str,
        phone_number: str,
        phone_code: Optional[str] = None,
        phone_code_hash: Optional[str] = None,
        password: Optional[str] = None,
        proxy: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        同步版本的登录方法（用于 FastAPI）

        如果只提供 phone_number，则发送验证码
        如果提供了 phone_code，则验证登录
        """

        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                if phone_code is None:
                    # 发送验证码
                    result = loop.run_until_complete(
                        self.start_login(account_name, phone_number, proxy)
                    )
                else:
                    # 验证登录
                    if not phone_code_hash:
                        raise ValueError("缺少 phone_code_hash")
                    result = loop.run_until_complete(
                        self.verify_login(
                            account_name,
                            phone_number,
                            phone_code,
                            phone_code_hash,
                            password,
                            proxy,
                        )
                    )
            finally:
                try:
                    loop.close()
                finally:
                    asyncio.set_event_loop(None)

            return result
        except Exception as e:
            # 重新抛出异常，保留原始错误信息
            raise e


# 创建全局实例
_telegram_service: Optional[TelegramService] = None
_telegram_service_lock = threading.Lock()


def get_telegram_service() -> TelegramService:
    global _telegram_service
    if _telegram_service is None:
        with _telegram_service_lock:
            if _telegram_service is None:
                _telegram_service = TelegramService()
    return _telegram_service
