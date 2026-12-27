"""Telegram number-matching approval login service (inspired by ZenLink)."""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from backend.core.logging_utils import redact_sensitive_text
from backend.models.user import User
from backend.services.push_notifications import (
    _BOT_TOKEN_RE,
    answer_telegram_callback_query,
    edit_telegram_bot_message_text,
    send_telegram_bot_message,
)
from backend.utils.url_safety import is_safe_proxy_host_async

logger = logging.getLogger("backend.tg_login")

TG_LOGIN_TTL_SECONDS = 120
DEFAULT_TEMP_SESSION_MINUTES = 120
MIN_TEMP_SESSION_MINUTES = 5
MAX_TEMP_SESSION_MINUTES = 10080

MAX_PENDING_REQUESTS = 500
MAX_IP_HISTORY_ENTRIES = 5000
MAX_USER_COOLDOWNS = 2000
USER_REJECT_COOLDOWN_SECONDS = 60
IP_RATE_LIMIT_MAX = 5
IP_RATE_LIMIT_WINDOW_SECONDS = 15 * 60

_CALLBACK_RE = re.compile(r"^tglogin:([0-9a-f]{32}):(\d{2}|deny)$", re.IGNORECASE)


@dataclass
class TgLoginRecord:
    request_id: str
    poll_secret: str
    user_id: Optional[int]  # None = anti-enumeration dummy ticket
    username: str
    correct_code: str
    options: List[str]
    temporary: bool
    status: str  # pending | approved | rejected | expired
    ip: str
    device_name: str
    user_agent: str
    created_at: float
    expires_at: float
    consumed: bool = False


def parse_device_name(user_agent: Optional[str]) -> str:
    ua = str(user_agent or "").strip()
    if not ua:
        return "未知设备"

    browser = "浏览器"
    if re.search(r"Edg/", ua, re.IGNORECASE):
        browser = "Edge"
    elif re.search(r"OPR/|Opera", ua, re.IGNORECASE):
        browser = "Opera"
    elif re.search(r"Firefox/", ua, re.IGNORECASE):
        browser = "Firefox"
    elif re.search(r"Chrome/", ua, re.IGNORECASE) and not re.search(r"Chromium", ua, re.IGNORECASE):
        browser = "Chrome"
    elif re.search(r"Safari/", ua, re.IGNORECASE) and not re.search(r"Chrome/", ua, re.IGNORECASE):
        browser = "Safari"
    elif re.search(r"curl/", ua, re.IGNORECASE):
        browser = "cURL"

    os_name = ""
    if re.search(r"iPhone", ua, re.IGNORECASE):
        os_name = "iPhone"
    elif re.search(r"iPad", ua, re.IGNORECASE):
        os_name = "iPad"
    elif re.search(r"Android", ua, re.IGNORECASE):
        os_name = "Android"
    elif re.search(r"Windows NT", ua, re.IGNORECASE):
        os_name = "Windows"
    elif re.search(r"Mac OS X|Macintosh", ua, re.IGNORECASE):
        os_name = "macOS"
    elif re.search(r"Linux", ua, re.IGNORECASE):
        os_name = "Linux"

    return f"{browser} · {os_name}" if os_name else browser


def clamp_temp_session_minutes(raw: Any) -> int:
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_TEMP_SESSION_MINUTES
    return max(MIN_TEMP_SESSION_MINUTES, min(MAX_TEMP_SESSION_MINUTES, val))


def _generate_number_matching_options() -> tuple[str, List[str]]:
    nums: List[str] = []
    seen = set()
    while len(nums) < 3:
        code = str(secrets.randbelow(90) + 10)
        if code not in seen:
            seen.add(code)
            nums.append(code)
    correct_code = nums[0]
    for i in range(len(nums) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        nums[i], nums[j] = nums[j], nums[i]
    return correct_code, nums


def _format_now_local() -> str:
    try:
        from zoneinfo import ZoneInfo
        from backend.core.config import get_settings

        return datetime.now(ZoneInfo(get_settings().timezone)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _as_int_or_none(value: Any) -> Optional[int]:
    try:
        if value is None or str(value).strip() == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


async def _resolve_safe_proxy_url(settings: Dict[str, Any]) -> Optional[str]:
    raw_proxy = str(settings.get("global_proxy") or "").strip()
    if not raw_proxy:
        return None
    try:
        parsed = urlparse(raw_proxy)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").strip()
        port = parsed.port or (1080 if scheme.startswith("socks") else 8080)
        if scheme in ("http", "https", "socks5", "socks5h", "socks4") and host:
            if await is_safe_proxy_host_async(host, int(port)):
                return raw_proxy.replace("socks5h://", "socks5://")
    except Exception:
        return None
    return None


class TelegramLoginService:
    """In-memory Telegram 2-digit number-matching approval login manager."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Dict[str, TgLoginRecord] = {}
        self._user_reject_cooldown: Dict[int, float] = {}
        self._ip_history: Dict[str, List[float]] = {}
        self._last_poll_mono: float = 0.0
        self._on_demand_offset: int = 0
        self._poll_lock: Optional[asyncio.Lock] = None
        self._poll_lock_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_poll_lock(self) -> asyncio.Lock:
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        if self._poll_lock is None or (cur_loop is not None and self._poll_lock_loop is not cur_loop):
            self._poll_lock = asyncio.Lock()
            self._poll_lock_loop = cur_loop
        return self._poll_lock

    def _load_settings(self, settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if settings is not None:
            return settings
        from backend.services.config import get_config_service

        return get_config_service().get_global_settings()

    def is_telegram_login_available(self, settings: Optional[Dict[str, Any]] = None) -> bool:
        cfg = self._load_settings(settings)
        enabled = bool(cfg.get("telegram_login_enabled", False))
        token = str(cfg.get("telegram_bot_token") or "").strip()
        chat_id = str(cfg.get("telegram_bot_chat_id") or "").strip()
        return enabled and bool(_BOT_TOKEN_RE.match(token)) and bool(chat_id)

    def _prune_unlocked(self, now: float) -> None:
        expired_ids = [rid for rid, rec in self._requests.items() if rec.expires_at + 30.0 < now]
        for rid in expired_ids:
            self._requests.pop(rid, None)
        expired_users = [uid for uid, until in self._user_reject_cooldown.items() if until <= now]
        for uid in expired_users:
            self._user_reject_cooldown.pop(uid, None)
        for ip, stamps in list(self._ip_history.items()):
            fresh = [ts for ts in stamps if now - ts < IP_RATE_LIMIT_WINDOW_SECONDS]
            if fresh:
                self._ip_history[ip] = fresh
            else:
                self._ip_history.pop(ip, None)

    def _check_and_record_ip_rate_unlocked(self, ip: str, now: float) -> tuple[bool, int]:
        if len(self._ip_history) >= MAX_IP_HISTORY_ENTRIES and ip not in self._ip_history:
            self._prune_unlocked(now)
            while len(self._ip_history) >= MAX_IP_HISTORY_ENTRIES:
                self._ip_history.pop(next(iter(self._ip_history)), None)
        fresh = [ts for ts in self._ip_history.get(ip, []) if now - ts < IP_RATE_LIMIT_WINDOW_SECONDS]
        if len(fresh) >= IP_RATE_LIMIT_MAX:
            oldest = fresh[0]
            wait_sec = max(1, int(IP_RATE_LIMIT_WINDOW_SECONDS - (now - oldest)))
            self._ip_history[ip] = fresh
            return False, wait_sec
        fresh.append(now)
        self._ip_history[ip] = fresh
        return True, 0

    def _record_user_reject_cooldown_unlocked(self, user_id: int, now: float) -> None:
        if user_id not in self._user_reject_cooldown and len(self._user_reject_cooldown) >= MAX_USER_COOLDOWNS:
            self._prune_unlocked(now)
            while len(self._user_reject_cooldown) >= MAX_USER_COOLDOWNS:
                self._user_reject_cooldown.pop(next(iter(self._user_reject_cooldown)), None)
        self._user_reject_cooldown[user_id] = now + USER_REJECT_COOLDOWN_SECONDS

    def _has_active_pending_unlocked(self, user_id: int, now: float) -> bool:
        return any(
            rec.user_id == user_id and rec.status == "pending" and rec.expires_at > now
            for rec in self._requests.values()
        )

    async def _send_approval_prompt(
        self,
        rec: TgLoginRecord,
        *,
        settings: Dict[str, Any],
        temp_minutes: int,
    ) -> None:
        bot_token = str(settings.get("telegram_bot_token") or "").strip()
        chat_id = str(settings.get("telegram_bot_chat_id") or "").strip()
        if not _BOT_TOKEN_RE.match(bot_token) or not chat_id:
            return
        thread_id = _as_int_or_none(settings.get("telegram_bot_message_thread_id"))
        session_label = (
            f"临时会话（{temp_minutes} 分钟后自动失效）" if rec.temporary else "标准会话"
        )
        text = "\n".join(
            [
                "🔐 TG-SignPulse 新设备登录审批",
                f"账号：{rec.username}",
                f"设备：{rec.device_name}",
                f"来源 IP：{rec.ip}",
                f"会话模式：{session_label}",
                f"请求时间：{_format_now_local()}",
                "",
                "请核对新设备屏幕显示的 2 位数字，点击对应按钮放行（120 秒内有效）：",
            ]
        )
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": code, "callback_data": f"tglogin:{rec.request_id}:{code}"}
                    for code in rec.options
                ],
                [
                    {"text": "❌ 拒绝本次登录", "callback_data": f"tglogin:{rec.request_id}:deny"}
                ],
            ]
        }
        try:
            await send_telegram_bot_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=text,
                message_thread_id=thread_id,
                reply_markup=reply_markup,
            )
            logger.info("Sent TG login approval prompt for user=%s ip=%s", rec.username, rec.ip)
        except Exception as exc:
            logger.warning("Failed to send TG login approval prompt: %s", redact_sensitive_text(str(exc)))

    async def create_request(
        self,
        db: Session,
        *,
        username: str,
        ip: str,
        user_agent: str,
        temporary: bool = True,
    ) -> Dict[str, Any]:
        now = time.time()
        clean_ip = (str(ip or "unknown").strip() or "unknown")[:64]
        clean_user = str(username or "").strip()[:100]
        device_name = parse_device_name(user_agent)

        settings = self._load_settings()
        temp_minutes = clamp_temp_session_minutes(settings.get("telegram_login_temp_minutes"))
        available = self.is_telegram_login_available(settings)

        with self._lock:
            allowed, wait_sec = self._check_and_record_ip_rate_unlocked(clean_ip, now)
            if not allowed:
                return {"rate_limited": True, "wait_seconds": wait_sec}

            self._prune_unlocked(now)
            while len(self._requests) >= MAX_PENDING_REQUESTS:
                self._requests.pop(next(iter(self._requests)), None)

            request_id = secrets.token_hex(16)
            poll_secret = secrets.token_hex(32)
            correct_code, options = _generate_number_matching_options()

            user = db.query(User).filter(User.username == clean_user).first() if clean_user else None
            can_send_real = (
                bool(user)
                and available
                and not self._has_active_pending_unlocked(int(user.id), now)
                and self._user_reject_cooldown.get(int(user.id), 0.0) <= now
            )

            rec = TgLoginRecord(
                request_id=request_id,
                poll_secret=poll_secret,
                user_id=int(user.id) if can_send_real and user is not None else None,
                username=user.username if can_send_real and user is not None else clean_user,
                correct_code=correct_code,
                options=options,
                temporary=bool(temporary),
                status="pending",
                ip=clean_ip,
                device_name=device_name,
                user_agent=str(user_agent or "")[:240],
                created_at=now,
                expires_at=now + TG_LOGIN_TTL_SECONDS,
            )
            self._requests[request_id] = rec

        if can_send_real:
            await self._send_approval_prompt(rec, settings=settings, temp_minutes=temp_minutes)

        return {
            "request_id": request_id,
            "poll_secret": poll_secret,
            "verify_code": correct_code,
            "expires_in": TG_LOGIN_TTL_SECONDS,
        }

    def handle_callback(self, callback_data: str) -> Dict[str, Any]:
        m = _CALLBACK_RE.match(str(callback_data or "").strip())
        if not m:
            return {
                "handled": False,
                "ok": False,
                "status": "invalid",
                "toast": "无效的登录审批指令",
                "verdict_line": "⚠️ 无效指令",
                "username": "",
                "ip": "",
            }

        request_id = m.group(1).lower()
        action = m.group(2).lower()
        now = time.time()

        with self._lock:
            rec = self._requests.get(request_id)
            if not rec or rec.user_id is None:
                return {
                    "handled": True,
                    "ok": False,
                    "status": "expired",
                    "toast": "该登录请求已过期或不存在",
                    "verdict_line": "⌛ 请求已失效",
                    "username": "",
                    "ip": "",
                }
            if rec.expires_at <= now:
                rec.status = "expired"
                return {
                    "handled": True,
                    "ok": False,
                    "status": "expired",
                    "toast": "该登录请求已超时失效",
                    "verdict_line": "⌛ 已超时失效",
                    "username": rec.username,
                    "ip": rec.ip,
                }
            if rec.status != "pending" or rec.consumed:
                return {
                    "handled": True,
                    "ok": False,
                    "status": rec.status,
                    "toast": "该登录请求已被处理",
                    "verdict_line": "ℹ️ 已处理",
                    "username": rec.username,
                    "ip": rec.ip,
                }

            if action == "deny":
                rec.status = "rejected"
                self._record_user_reject_cooldown_unlocked(rec.user_id, now)
                return {
                    "handled": True,
                    "ok": True,
                    "status": "rejected",
                    "toast": "已拒绝本次登录请求",
                    "verdict_line": "❌ 已拒绝本次登录",
                    "username": rec.username,
                    "ip": rec.ip,
                }

            if hmac.compare_digest(action, rec.correct_code):
                rec.status = "approved"
                return {
                    "handled": True,
                    "ok": True,
                    "status": "approved",
                    "toast": "✅ 验证通过，新设备正在登录",
                    "verdict_line": "✅ 已授权本次登录",
                    "username": rec.username,
                    "ip": rec.ip,
                }

            rec.status = "rejected"
            self._record_user_reject_cooldown_unlocked(rec.user_id, now)
            return {
                "handled": True,
                "ok": True,
                "status": "rejected",
                "toast": "❌ 数字不匹配，本次登录已作废",
                "verdict_line": "❌ 数字错误，已自动拦截",
                "username": rec.username,
                "ip": rec.ip,
            }

    def poll_request(self, request_id: str, poll_secret: str) -> Dict[str, Any]:
        rid = str(request_id or "").strip().lower()
        secret_str = str(poll_secret or "").strip()
        now = time.time()

        with self._lock:
            rec = self._requests.get(rid)
            if not rec or not secret_str or not hmac.compare_digest(rec.poll_secret, secret_str):
                return {"valid": False, "status": "expired", "remaining_seconds": 0}

            if rec.expires_at <= now:
                rec.status = "expired"
                self._requests.pop(rid, None)
                return {"valid": True, "status": "expired", "remaining_seconds": 0}

            if rec.status == "rejected":
                self._requests.pop(rid, None)
                return {
                    "valid": True,
                    "status": "rejected",
                    "remaining_seconds": 0,
                    "username": rec.username,
                    "ip": rec.ip,
                    "device_name": rec.device_name,
                }

            if rec.status == "approved" and not rec.consumed and rec.user_id is not None:
                rec.consumed = True
                self._requests.pop(rid, None)
                return {
                    "valid": True,
                    "status": "approved",
                    "remaining_seconds": 0,
                    "user_id": rec.user_id,
                    "username": rec.username,
                    "temporary": rec.temporary,
                    "ip": rec.ip,
                    "device_name": rec.device_name,
                    "is_real": True,
                }

            return {
                "valid": True,
                "status": "pending",
                "remaining_seconds": max(1, int((rec.expires_at - now) + 0.999)),
                "is_real": rec.user_id is not None,
            }

    def cancel_request(self, request_id: str, poll_secret: str) -> bool:
        rid = str(request_id or "").strip().lower()
        secret_str = str(poll_secret or "").strip()
        with self._lock:
            rec = self._requests.get(rid)
            if not rec or not secret_str or not hmac.compare_digest(rec.poll_secret, secret_str):
                return False
            self._requests.pop(rid, None)
            return True

    async def poll_callbacks_on_demand_if_needed(self, min_interval: float = 1.5) -> None:
        from backend.services.telegram_control_bot import get_control_bot_service

        if get_control_bot_service().is_running():
            return

        settings = self._load_settings()
        if not self.is_telegram_login_available(settings):
            return

        bot_token = str(settings.get("telegram_bot_token") or "").strip()
        allowed_chat_id = str(settings.get("telegram_bot_chat_id") or "").strip()

        async with self._get_poll_lock():
            if get_control_bot_service().is_running():
                return
            now_mono = time.monotonic()
            if now_mono - self._last_poll_mono < max(0.5, float(min_interval)):
                return
            self._last_poll_mono = now_mono

            proxy_url = await _resolve_safe_proxy_url(settings)
            client_kwargs: Dict[str, Any] = {
                "timeout": httpx.Timeout(8.0, connect=4.0),
                "follow_redirects": False,
            }
            if proxy_url:
                client_kwargs["proxy"] = proxy_url

            url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(
                        url,
                        params={
                            "offset": self._on_demand_offset,
                            "timeout": 0,
                            "allowed_updates": '["callback_query"]',
                        },
                    )
                    if resp.status_code != 200:
                        return
                    data = resp.json()
            except Exception as exc:
                logger.debug("On-demand TG login poll error: %s", redact_sensitive_text(str(exc)))
                return

            if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("result"), list):
                return

            for upd in data["result"]:
                if not isinstance(upd, dict):
                    continue
                try:
                    upd_id = int(upd.get("update_id") or 0)
                except (TypeError, ValueError):
                    continue
                if upd_id >= self._on_demand_offset:
                    self._on_demand_offset = upd_id + 1

                cbq = upd.get("callback_query")
                if not isinstance(cbq, dict):
                    continue
                cb_msg = cbq.get("message") or {}
                cb_chat = cb_msg.get("chat") or {}
                chat_id = str(cb_chat.get("id") or "").strip()
                if not chat_id or chat_id != allowed_chat_id:
                    continue
                cb_data = str(cbq.get("data") or "").strip()
                if not cb_data.startswith("tglogin:"):
                    continue

                res = self.handle_callback(cb_data)
                cbq_id = str(cbq.get("id") or "").strip()
                if cbq_id:
                    await answer_telegram_callback_query(
                        bot_token=bot_token,
                        callback_query_id=cbq_id,
                        text=res["toast"],
                    )
                msg_id = _as_int_or_none(cb_msg.get("message_id"))
                orig_text = str(cb_msg.get("text") or "").strip()
                if msg_id is not None and res.get("verdict_line"):
                    next_text = f"{orig_text}\n\n{res['verdict_line']}" if orig_text else res["verdict_line"]
                    await edit_telegram_bot_message_text(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        message_id=msg_id,
                        text=next_text,
                        reply_markup={"inline_keyboard": []},
                    )

    def reset_for_tests(self) -> None:
        with self._lock:
            self._requests.clear()
            self._user_reject_cooldown.clear()
            self._ip_history.clear()
            self._last_poll_mono = 0.0
            self._on_demand_offset = 0


_tg_login_service: Optional[TelegramLoginService] = None


def get_tg_login_service() -> TelegramLoginService:
    global _tg_login_service
    if _tg_login_service is None:
        _tg_login_service = TelegramLoginService()
    return _tg_login_service
