from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

from backend.core.logging_utils import redact_sensitive_text
from backend.utils.url_safety import is_safe_outbound_url, is_safe_outbound_url_async

_QUIET_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)\s*-\s*([01]\d|2[0-3]):([0-5]\d)$")
_BOT_TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,128}$")


def _app_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        from backend.core.config import get_settings

        return datetime.now(ZoneInfo(get_settings().timezone))
    except Exception:
        return datetime.now()


def normalize_quiet_hours(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    m = _QUIET_HOURS_RE.match(text)
    if not m:
        raise ValueError("免打扰时段格式无效，应为 HH:MM-HH:MM（例如 23:00-07:00）")
    return f"{m.group(1)}:{m.group(2)}-{m.group(3)}:{m.group(4)}"


def is_within_quiet_hours(quiet_hours: Any, now_dt: Optional[datetime] = None) -> bool:
    """Return True if local time falls inside HH:MM-HH:MM (supports overnight wraparound)."""
    text = str(quiet_hours or "").strip()
    if not text:
        return False
    m = _QUIET_HOURS_RE.match(text)
    if not m:
        return False
    start_min = int(m.group(1)) * 60 + int(m.group(2))
    end_min = int(m.group(3)) * 60 + int(m.group(4))
    if start_min == end_min:
        return False
    now = now_dt or _app_now()
    cur_min = now.hour * 60 + now.minute
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min

logger = logging.getLogger("backend.push_notifications")

_http_client: Optional[httpx.AsyncClient] = None
_http_client_loop: Optional[asyncio.AbstractEventLoop] = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client, _http_client_loop
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    if _http_client_loop is not None and (
        _http_client_loop.is_closed()
        or (current_loop is not None and _http_client_loop is not current_loop)
    ):
        _http_client = None
        _http_client_loop = None
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=5.0),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            follow_redirects=False,
        )
        _http_client_loop = current_loop
    return _http_client


async def close_http_client() -> None:
    global _http_client, _http_client_loop
    client = _http_client
    _http_client = None
    _http_client_loop = None
    if client is not None and not client.is_closed:
        await client.aclose()


_PUSH_RESPONSE_MAX_BYTES = 65536
_PUSH_RETRY_DELAYS = (0.8, 2.0)
_RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})
_ALERT_COOLDOWN_MAX_ENTRIES = 500


class _TransientPushError(RuntimeError):
    """Internal marker for retryable HTTP 429/5xx push responses."""

    def __init__(self, message: str, *, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _extract_retry_after_seconds(response: Any) -> Optional[float]:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        val = float(str(raw).strip())
        if val > 0:
            return min(val, 5.0)
    except (TypeError, ValueError):
        return None
    return None


def _is_retryable_push_exc(exc: Exception) -> bool:
    if isinstance(exc, (_TransientPushError, httpx.TimeoutException, httpx.NetworkError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return int(exc.response.status_code) in _RETRYABLE_HTTP_STATUS
    return False


async def _run_with_push_retry(op):
    """Retry transient network/429/5xx push errors with light exponential backoff."""
    attempts = 1 + len(_PUSH_RETRY_DELAYS)
    for attempt in range(attempts):
        try:
            return await op()
        except Exception as exc:
            if attempt >= attempts - 1 or not _is_retryable_push_exc(exc):
                if isinstance(exc, _TransientPushError):
                    raise RuntimeError(str(exc)) from exc
                raise
            delay = _PUSH_RETRY_DELAYS[attempt]
            if isinstance(exc, _TransientPushError) and exc.retry_after is not None:
                delay = max(delay, min(exc.retry_after, 5.0))
            elif isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                ra = _extract_retry_after_seconds(exc.response)
                if ra is not None:
                    delay = max(delay, ra)
            if delay > 0:
                await asyncio.sleep(delay)


def _is_valid_url(url: str) -> bool:
    return is_safe_outbound_url(url)


async def _bounded_push_request(
    method: str,
    url: str,
    *,
    json_body: Optional[Dict[str, Any]] = None,
    content: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> None:
    """Send an outbound push request with SSRF guard and 64 KiB streaming response cap."""
    if not await is_safe_outbound_url_async(url):
        raise ValueError(f"不安全的推送地址已被拦截: {redact_sensitive_text(url)}")

    client = _get_http_client()
    req_kwargs: Dict[str, Any] = {}
    if headers:
        req_kwargs["headers"] = headers
    if method != "GET":
        if content is not None:
            req_kwargs["content"] = content
        elif json_body is not None:
            req_kwargs["json"] = json_body

    # Real httpx.AsyncClient uses streaming byte-capped reads to prevent OOM on hostile endpoints
    async def _do_request() -> None:
        if isinstance(client, httpx.AsyncClient):
            async with client.stream(method, url, **req_kwargs) as response:
                total = 0
                chunks: list[bytes] = []
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = _PUSH_RESPONSE_MAX_BYTES - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += min(len(chunk), remaining)
                    if total >= _PUSH_RESPONSE_MAX_BYTES:
                        break
                if response.status_code >= 400:
                    body_preview = redact_sensitive_text(
                        b"".join(chunks[:2]).decode("utf-8", errors="replace")[:200]
                    )
                    raise httpx.HTTPStatusError(
                        f"Push endpoint returned HTTP {response.status_code}: {body_preview}",
                        request=response.request,
                        response=response,
                    )
            return

        # Test-injected fake HTTP client compatibility path
        if method == "GET":
            response = await client.get(url, **req_kwargs)
        else:
            response = await client.post(url, **req_kwargs)
        response.raise_for_status()

    await _run_with_push_retry(_do_request)


def _as_int_or_none(value: Any) -> Optional[int]:
    try:
        if value is None or str(value).strip() == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


async def send_telegram_bot_message(
    *,
    bot_token: str,
    chat_id: str,
    text: str,
    message_thread_id: Optional[int] = None,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> None:
    clean_token = str(bot_token or "").strip()
    if not _BOT_TOKEN_RE.match(clean_token):
        raise ValueError("Telegram Bot Token 格式无效")
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text[:3900],
        "disable_web_page_preview": False,
    }
    if message_thread_id is not None:
        payload["message_thread_id"] = message_thread_id
    if isinstance(reply_markup, dict) and reply_markup:
        payload["reply_markup"] = reply_markup

    client = _get_http_client()

    async def _send() -> None:
        response = await client.post(
            f"https://api.telegram.org/bot{clean_token}/sendMessage",
            json=payload,
        )
        if response.status_code >= 400:
            err_preview = redact_sensitive_text((getattr(response, "text", "") or "")[:200])
            msg = f"Telegram Bot API returned HTTP {response.status_code}: {err_preview}"
            if int(response.status_code) in _RETRYABLE_HTTP_STATUS:
                raise _TransientPushError(
                    msg, retry_after=_extract_retry_after_seconds(response)
                )
            raise RuntimeError(msg)

        # Validate structured JSON response on real httpx responses (catches captive-portal HTML / ok=false)
        json_fn = getattr(response, "json", None)
        if callable(json_fn):
            try:
                data = json_fn()
            except Exception as exc:
                if isinstance(response, httpx.Response):
                    raise RuntimeError("Telegram Bot API returned non-JSON response") from exc
                return
            if isinstance(data, dict) and data.get("ok") is False:
                desc = redact_sensitive_text(str(data.get("description") or "unknown error")[:200])
                raise RuntimeError(f"Telegram Bot API error: {desc}")

    await _run_with_push_retry(_send)


async def answer_telegram_callback_query(
    *,
    bot_token: str,
    callback_query_id: str,
    text: str = "",
) -> None:
    clean_token = str(bot_token or "").strip()
    if not _BOT_TOKEN_RE.match(clean_token) or not str(callback_query_id or "").strip():
        return
    client = _get_http_client()
    payload: Dict[str, Any] = {"callback_query_id": str(callback_query_id).strip()}
    if text:
        payload["text"] = str(text)[:190]
    try:
        await client.post(
            f"https://api.telegram.org/bot{clean_token}/answerCallbackQuery",
            json=payload,
        )
    except Exception as exc:
        logger.debug("answerCallbackQuery failed: %s", redact_sensitive_text(str(exc)))


async def clear_telegram_message_reply_markup(
    *,
    bot_token: str,
    chat_id: str,
    message_id: int,
) -> None:
    clean_token = str(bot_token or "").strip()
    if not _BOT_TOKEN_RE.match(clean_token) or not chat_id or not message_id:
        return
    client = _get_http_client()
    try:
        await client.post(
            f"https://api.telegram.org/bot{clean_token}/editMessageReplyMarkup",
            json={"chat_id": chat_id, "message_id": int(message_id), "reply_markup": {"inline_keyboard": []}},
        )
    except Exception as exc:
        logger.debug("editMessageReplyMarkup failed: %s", redact_sensitive_text(str(exc)))


async def edit_telegram_bot_message_text(
    *,
    bot_token: str,
    chat_id: str,
    message_id: int,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> None:
    clean_token = str(bot_token or "").strip()
    if not _BOT_TOKEN_RE.match(clean_token) or not chat_id or not message_id:
        return
    client = _get_http_client()
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": int(message_id),
        "text": str(text or "")[:3900],
    }
    if isinstance(reply_markup, dict):
        payload["reply_markup"] = reply_markup
    try:
        await client.post(
            f"https://api.telegram.org/bot{clean_token}/editMessageText",
            json=payload,
        )
    except Exception as exc:
        logger.debug("editMessageText failed: %s", redact_sensitive_text(str(exc)))


async def send_keyword_push(settings: Dict[str, Any], payload: Dict[str, Any]) -> None:
    channel = (settings.get("keyword_monitor_push_channel") or "telegram").strip()
    title = str(payload.get("title") or "TG-SignPulse 关键词命中")
    body = str(payload.get("body") or "")
    url = str(payload.get("url") or "")

    if channel == "telegram":
        bot_token = (settings.get("telegram_bot_token") or "").strip()
        chat_id = (settings.get("telegram_bot_chat_id") or "").strip()
        if not bot_token or not chat_id:
            logger.warning("Keyword monitor Telegram notification is not configured")
            return
        text = f"{title}\n\n{body}"
        if url:
            text += f"\n\n链接: {url}"
        await send_telegram_bot_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=text,
            message_thread_id=_as_int_or_none(
                settings.get("telegram_bot_message_thread_id")
            ),
        )
        return

    if channel == "bark":
        bark_url = (settings.get("keyword_monitor_bark_url") or "").strip()
        if not bark_url or not _is_valid_url(bark_url):
            logger.warning("Keyword monitor Bark URL is invalid or not configured")
            return
        data = {"title": title, "body": body}
        if url:
            data["url"] = url
        await _bounded_push_request("POST", bark_url, json_body=data)
        return

    custom_url = (settings.get("keyword_monitor_custom_url") or "").strip()
    if not custom_url or not _is_valid_url(custom_url):
        logger.warning("Keyword monitor custom push URL is invalid or not configured")
        return

    request_payload = dict(payload)
    request_payload["title"] = title
    request_payload["body"] = body
    request_payload["url"] = url

    if any(token in custom_url for token in ("{title}", "{body}", "{url}")):
        final_url = (
            custom_url.replace("{title}", quote(title))
            .replace("{body}", quote(body))
            .replace("{url}", quote(url))
        )
        await _bounded_push_request("GET", final_url)
        return

    await _bounded_push_request("POST", custom_url, json_body=request_payload)


_ALERT_COOLDOWN_CACHE: Dict[str, float] = {}
SUPPORTED_WEBHOOK_PRESETS = ("custom", "serverchan", "pushplus", "ntfy", "wecom", "feishu", "dingtalk")


def clear_alert_cooldown_cache() -> None:
    _ALERT_COOLDOWN_CACHE.clear()


def build_webhook_preset_payload(
    preset: str,
    *,
    title: str,
    body: str,
    url: str = "",
) -> tuple[Dict[str, Any], Optional[str], Dict[str, str]]:
    """Return (json_body, raw_text_body, extra_headers) formatted for the chosen platform preset."""
    p = str(preset or "custom").strip().lower()
    full_text = f"{title}\n\n{body}" if body else title
    if url:
        full_text += f"\n\n链接: {url}"

    if p == "serverchan":
        return {"title": title, "desp": body + (f"\n\n[查看详情]({url})" if url else "")}, None, {}
    if p == "pushplus":
        return {"title": title, "content": full_text, "template": "txt"}, None, {}
    if p == "ntfy":
        hdrs = {"Title": title.encode("ascii", "ignore").decode("ascii") or "TG-SignPulse"}
        if url:
            hdrs["Click"] = url
        return {}, full_text, hdrs
    if p == "wecom":
        return {"msgtype": "markdown", "markdown": {"content": f"### {title}\n{body}" + (f"\n[查看链接]({url})" if url else "")}}, None, {}
    if p == "feishu":
        return {"msg_type": "text", "content": {"text": full_text}}, None, {}
    if p == "dingtalk":
        return {"msgtype": "text", "text": {"content": full_text}}, None, {}
    return {"title": title, "body": body, "url": url}, None, {}


async def _dispatch_single_channel(
    settings: Dict[str, Any],
    *,
    channel: str,
    title: str,
    body: str,
    url: str = "",
    telegram_reply_markup: Optional[Dict[str, Any]] = None,
) -> bool:
    if channel == "bark":
        bark_url = (
            settings.get("notify_bark_url")
            or settings.get("keyword_monitor_bark_url")
            or ""
        ).strip()
        if not bark_url or not _is_valid_url(bark_url):
            raise ValueError("Bark 推送 URL 未配置或格式无效")
        data: Dict[str, Any] = {"title": title, "body": body}
        if url:
            data["url"] = url
        await _bounded_push_request("POST", bark_url, json_body=data)
        return True

    if channel in ("webhook", "custom"):
        webhook_url = (
            settings.get("notify_webhook_url")
            or settings.get("keyword_monitor_custom_url")
            or ""
        ).strip()
        if not webhook_url or not _is_valid_url(webhook_url):
            raise ValueError("自定义 Webhook URL 未配置或格式无效")
        if any(token in webhook_url for token in ("{title}", "{body}", "{url}")):
            final_url = (
                webhook_url.replace("{title}", quote(title))
                .replace("{body}", quote(body))
                .replace("{url}", quote(url))
            )
            await _bounded_push_request("GET", final_url)
            return True
        preset = str(settings.get("notify_webhook_preset") or "custom").strip().lower()
        json_payload, raw_text, extra_headers = build_webhook_preset_payload(
            preset, title=title, body=body, url=url
        )
        if raw_text is not None:
            await _bounded_push_request(
                "POST",
                webhook_url,
                content=raw_text.encode("utf-8"),
                headers=extra_headers,
            )
        else:
            await _bounded_push_request(
                "POST",
                webhook_url,
                json_body=json_payload,
                headers=extra_headers,
            )
        return True

    # Default: telegram
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_bot_chat_id") or "").strip()
    if not bot_token or not chat_id:
        raise ValueError("Telegram Bot Token 或 Chat ID 未配置")
    text = f"{title}\n\n{body}" if body else title
    if url:
        text += f"\n\n链接: {url}"
    tg_kwargs: Dict[str, Any] = {
        "bot_token": bot_token,
        "chat_id": chat_id,
        "text": text,
        "message_thread_id": _as_int_or_none(
            settings.get("telegram_bot_message_thread_id")
        ),
    }
    if telegram_reply_markup:
        tg_kwargs["reply_markup"] = telegram_reply_markup
    await send_telegram_bot_message(**tg_kwargs)
    return True


async def send_system_notification(
    settings: Dict[str, Any],
    *,
    title: str,
    body: str,
    url: str = "",
    channel_override: Optional[str] = None,
    respect_quiet_hours: bool = False,
    dedupe_key: Optional[str] = None,
    telegram_reply_markup: Optional[Dict[str, Any]] = None,
) -> bool:
    """Unified notification sender supporting multi-channel fan-out, presets, quiet hours & cooldown dedupe."""
    import time

    if respect_quiet_hours and is_within_quiet_hours(settings.get("notify_quiet_hours")):
        logger.info(
            "Notification suppressed during global quiet hours (%s): %s",
            settings.get("notify_quiet_hours"),
            title,
        )
        return False

    try:
        raw_cd = int(settings.get("notify_cooldown_minutes") or 0)
    except (TypeError, ValueError):
        raw_cd = 0
    cooldown_mins = max(0, min(raw_cd, 1440))
    now_ts = time.monotonic()
    if dedupe_key and cooldown_mins > 0:
        last_ts = _ALERT_COOLDOWN_CACHE.get(dedupe_key)
        if last_ts is not None and (now_ts - last_ts) < cooldown_mins * 60:
            logger.info("Notification suppressed by cooldown (%dm): %s", cooldown_mins, dedupe_key)
            return False

    def _record_cooldown() -> None:
        if dedupe_key and cooldown_mins > 0:
            now_rec = time.monotonic()
            _ALERT_COOLDOWN_CACHE[dedupe_key] = now_rec
            if len(_ALERT_COOLDOWN_CACHE) > _ALERT_COOLDOWN_MAX_ENTRIES:
                cutoff = now_rec - 86400
                for k in [k for k, ts in _ALERT_COOLDOWN_CACHE.items() if ts < cutoff]:
                    _ALERT_COOLDOWN_CACHE.pop(k, None)
            if len(_ALERT_COOLDOWN_CACHE) > _ALERT_COOLDOWN_MAX_ENTRIES:
                excess = len(_ALERT_COOLDOWN_CACHE) - _ALERT_COOLDOWN_MAX_ENTRIES
                oldest_keys = sorted(
                    _ALERT_COOLDOWN_CACHE.items(), key=lambda item: item[1]
                )[:excess]
                for k, _ in oldest_keys:
                    _ALERT_COOLDOWN_CACHE.pop(k, None)

    prefix = str(settings.get("notify_title_prefix") or "").strip()[:40]
    if prefix and not title.startswith(prefix):
        title = f"{prefix} {title}"

    channels: list[str] = []
    if channel_override:
        channels = [channel_override.strip().lower()]
    else:
        raw_list = settings.get("notify_channels")
        if isinstance(raw_list, list) and raw_list:
            for c in raw_list:
                cs = str(c or "").strip().lower()
                if cs in ("telegram", "bark", "webhook") and cs not in channels:
                    channels.append(cs)
        if not channels:
            channels = [(settings.get("notify_channel") or "telegram").strip().lower()]

    if len(channels) == 1:
        ok = await _dispatch_single_channel(
            settings,
            channel=channels[0],
            title=title,
            body=body,
            url=url,
            telegram_reply_markup=telegram_reply_markup,
        )
        if ok:
            _record_cooldown()
        return ok

    succeeded = 0
    last_exc: Optional[Exception] = None
    for ch in channels:
        try:
            await _dispatch_single_channel(
                settings,
                channel=ch,
                title=title,
                body=body,
                url=url,
                telegram_reply_markup=telegram_reply_markup,
            )
            succeeded += 1
        except Exception as exc:
            last_exc = exc
            logger.warning("Multi-channel push failed on %s: %s", ch, exc)
    if succeeded > 0:
        _record_cooldown()
    if succeeded == 0 and last_exc is not None:
        raise last_exc
    return succeeded > 0


async def send_test_notification(settings: Dict[str, Any]) -> bool:
    """Send a test push notification using the currently configured channel."""
    channel = (settings.get("notify_channel") or "telegram").strip().lower()
    return await send_system_notification(
        settings,
        title="TG-SignPulse 测试通知",
        body=f"推送渠道（{channel}）配置正常，系统通知可正常送达。",
        channel_override=channel,
    )


async def send_workflow_failure_notification(
    settings: Dict[str, Any],
    *,
    workflow_name: str,
    failed_accounts: list[dict[str, Any]],
    total_accounts: int,
) -> bool:
    """Send a failure alert when a workflow run has failed accounts."""
    if not settings.get("telegram_bot_notify_enabled"):
        return False
    if not settings.get("telegram_bot_task_failure_enabled", True):
        return False
    if not failed_accounts:
        return False

    lines = [f"工作流: {workflow_name}", f"失败账号: {len(failed_accounts)}/{total_accounts}"]
    for item in failed_accounts[:8]:
        acc = item.get("account_name") or "unknown"
        err = str(item.get("error") or "执行失败")[:160]
        lines.append(f"- {acc}: {err}")
    if len(failed_accounts) > 8:
        lines.append(f"... 其余 {len(failed_accounts) - 8} 个账号失败")

    try:
        return await send_system_notification(
            settings,
            title="TG-SignPulse 工作流执行失败",
            body="\n".join(lines),
            respect_quiet_hours=True,
            dedupe_key=f"wf_fail:{workflow_name}",
        )
    except Exception as exc:
        logger.warning("Workflow failure notification skipped/failed: %s", exc)
        return False


async def send_login_notification(
    settings: Dict[str, Any],
    *,
    username: str,
    ip_address: str,
    device_name: str = "",
    login_method: str = "password",
    is_temporary: bool = False,
    temp_minutes: int = 120,
) -> None:
    if not settings.get("telegram_bot_notify_enabled"):
        return
    if not settings.get("telegram_bot_login_notify_enabled"):
        return

    if login_method == "telegram":
        method_label = "Telegram 数字审批"
    elif login_method == "passkey":
        method_label = "Passkey 密钥"
    else:
        method_label = "账号密码"
    session_label = f"临时会话 ({int(temp_minutes)} 分钟)" if is_temporary else "标准会话"
    lines = [f"用户: {username}"]
    if device_name:
        lines.append(f"设备: {device_name}")
    lines.extend(
        [
            f"来源 IP: {ip_address or 'unknown'}",
            f"登录方式: {method_label}",
            f"会话类型: {session_label}",
            f"时间: {_app_now().strftime('%Y-%m-%d %H:%M:%S')}",
        ]
    )
    markup = {
        "inline_keyboard": [
            [
                {
                    "text": "🚨 异常？一键踢下线全部设备",
                    "callback_data": f"cb:kickall:{username}",
                }
            ]
        ]
    }
    try:
        await send_system_notification(
            settings,
            title="TG-SignPulse 登录通知",
            body="\n".join(lines),
            telegram_reply_markup=markup,
        )
    except Exception as exc:
        logger.warning("Login notification skipped/failed: %s", exc)


async def send_daily_digest(
    settings: Dict[str, Any],
    *,
    date_str: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Build and send a compact daily summary of task/workflow runs."""

    if not force and not settings.get("daily_digest_enabled"):
        return {"sent": False, "skipped": True, "reason": "disabled"}

    target_date = (date_str or _app_now().strftime("%Y-%m-%d")).strip()[:10]
    entries: list[Dict[str, Any]] = []
    try:
        from backend.services.sign_tasks import get_sign_task_service

        entries.extend(
            get_sign_task_service().get_filtered_history_logs(date=target_date, limit=500)
        )
    except Exception as exc:
        logger.warning("Daily digest failed to read sign task logs: %s", exc)
    try:
        from backend.services.workflows import get_workflow_service

        entries.extend(
            get_workflow_service().get_unified_history_logs(date=target_date, limit=500)
        )
    except Exception as exc:
        logger.warning("Daily digest failed to read workflow logs: %s", exc)

    total = len(entries)
    success_items = [e for e in entries if bool(e.get("success"))]
    failed_items = [e for e in entries if not bool(e.get("success"))]

    lines = [
        f"日期: {target_date}",
        f"总执行: {total} 次（成功 {len(success_items)} / 失败 {len(failed_items)}）",
    ]

    extracted_lines: list[str] = []
    for item in success_items:
        msg = str(item.get("message") or "").strip()
        last_reply = str(item.get("last_target_message") or "").strip()
        snippet = last_reply or msg
        if snippet and snippet not in ("Task succeeded", "执行成功"):
            acc = item.get("account_name") or "-"
            task = item.get("task_name") or "-"
            extracted_lines.append(f"• {task} ({acc}): {snippet[:60]}")
        if len(extracted_lines) >= 10:
            break
    if extracted_lines:
        lines.append("\n关键结果:")
        lines.extend(extracted_lines)

    if failed_items:
        lines.append("\n失败清单:")
        for item in failed_items[:8]:
            acc = item.get("account_name") or "-"
            task = item.get("task_name") or "-"
            err = str(item.get("message") or "执行失败")[:80]
            lines.append(f"✗ {task} ({acc}): {err}")
        if len(failed_items) > 8:
            lines.append(f"... 其余 {len(failed_items) - 8} 条失败")

    if total == 0:
        lines.append("\n今日暂无任务执行记录。")

    # Wave 7 Yield & Risk Overview
    overview_lines: list[str] = []
    try:
        from datetime import datetime, timedelta, timezone

        from backend.core.database import get_session_local
        from backend.models.alpha_drop import AlphaDrop
        from backend.models.ephemeral_join import EphemeralJoin
        from backend.models.loot_item import LootItem

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        day_start = now_naive.replace(hour=0, minute=0, second=0, microsecond=0)
        soon_cutoff = now_naive + timedelta(hours=24)
        db = get_session_local()()
        try:
            loot_unused = db.query(LootItem).filter(LootItem.status == "unused").count()
            loot_today = db.query(LootItem).filter(LootItem.created_at >= day_start).count()
            loot_soon = (
                db.query(LootItem)
                .filter(
                    LootItem.status == "unused",
                    LootItem.expires_at.isnot(None),
                    LootItem.expires_at > now_naive,
                    LootItem.expires_at <= soon_cutoff,
                )
                .count()
            )
            if loot_unused or loot_today or loot_soon:
                overview_lines.append(
                    f"• 战利品库: 未使用 {loot_unused} / 今日新增 {loot_today} / 24h临期 {loot_soon}"
                )
            alpha_high = (
                db.query(AlphaDrop)
                .filter(AlphaDrop.status == "new", AlphaDrop.score >= 7)
                .count()
            )
            if alpha_high:
                overview_lines.append(f"• Alpha 雷达: {alpha_high} 条高分新线报待处理")
            due_joins = (
                db.query(EphemeralJoin)
                .filter(
                    EphemeralJoin.status == "active",
                    EphemeralJoin.leave_after_at.isnot(None),
                    EphemeralJoin.leave_after_at <= now_naive,
                )
                .count()
            )
            if due_joins:
                overview_lines.append(f"• 临时加群: {due_joins} 个群组待自动清理")
        finally:
            db.close()
    except Exception as exc:
        logger.debug("Daily digest DB metrics skipped: %s", exc)

    try:
        from backend.utils.tg_session import is_account_quarantined, list_account_names

        q_accs = [a for a in list_account_names() if is_account_quarantined(a)[0]]
        if q_accs:
            overview_lines.append(f"• 隔离账号 ({len(q_accs)}): {', '.join(q_accs[:8])}")
    except Exception as exc:
        logger.debug("Daily digest quarantine metrics skipped: %s", exc)

    try:
        from backend.services.workflows import get_workflow_service

        ledger_rows = get_workflow_service().get_extracted_ledger(limit=200)
        zombies = sum(1 for row in ledger_rows if row.get("health_status") == "zombie")
        if zombies:
            overview_lines.append(f"• 僵尸任务预警: {zombies} 个任务连续失败或长期停滞")
    except Exception as exc:
        logger.debug("Daily digest zombie metrics skipped: %s", exc)

    if overview_lines:
        lines.append("\n收益与风控总览:")
        lines.extend(overview_lines)

    body = "\n".join(lines)
    await send_system_notification(
        settings,
        title=f"TG-SignPulse 每日汇总 ({target_date})",
        body=body,
    )
    return {
        "sent": True,
        "date": target_date,
        "total": total,
        "success": len(success_items),
        "failed": len(failed_items),
    }


async def run_account_health_check_and_alert(
    settings: Dict[str, Any],
    *,
    force_notify_ok: bool = False,
) -> Dict[str, Any]:
    """Sequentially verify all accounts and push an alert if any session expired."""
    import asyncio

    from backend.services.telegram import get_telegram_service
    from backend.utils.memory import trim_memory

    tg_service = get_telegram_service()
    accounts = [str(a.get("name") or "").strip() for a in tg_service.list_accounts()]
    accounts = [a for a in accounts if a]

    ok_accounts: list[str] = []
    bad_accounts: list[Dict[str, str]] = []
    for idx, acc in enumerate(accounts):
        try:
            res = await tg_service.check_account_status(acc, timeout_seconds=10.0)
            if res.get("ok"):
                ok_accounts.append(acc)
                if settings.get("spambot_check_enabled"):
                    try:
                        from backend.services.anti_ban import check_account_spambot

                        sb = await check_account_spambot(acc)
                        if sb.get("status") in ("limited", "banned"):
                            bad_accounts.append(
                                {
                                    "account_name": acc,
                                    "message": f"@SpamBot {sb.get('status')}: {sb.get('message', '')[:100]}",
                                }
                            )
                    except Exception as sb_exc:
                        logger.debug("SpamBot check skipped for %s: %s", acc, sb_exc)
            else:
                bad_accounts.append(
                    {
                        "account_name": acc,
                        "message": str(res.get("message") or "登录态已失效"),
                    }
                )
        except Exception as exc:
            bad_accounts.append({"account_name": acc, "message": str(exc) or "检测异常"})
        if idx < len(accounts) - 1:
            await asyncio.sleep(0.3)

    trim_memory()

    alert_sent = False
    if bad_accounts:
        lines = [f"共巡检 {len(accounts)} 个账号，以下 {len(bad_accounts)} 个异常/失效："]
        for b in bad_accounts[:12]:
            lines.append(f"- {b['account_name']}: {b['message'][:120]}")
        lines.append("\n请尽快进入后台「账号管理」重新登录，避免定时任务漏签。")
        try:
            await send_system_notification(
                settings,
                title="TG-SignPulse 账号失效告警",
                body="\n".join(lines),
            )
            alert_sent = True
        except Exception as exc:
            logger.warning("Account health alert skipped/failed: %s", exc)
    elif force_notify_ok and accounts:
        try:
            await send_system_notification(
                settings,
                title="TG-SignPulse 账号巡检正常",
                body=f"全部 {len(accounts)} 个账号会话状态正常。",
            )
            alert_sent = True
        except Exception as exc:
            logger.warning("Account health ok notification skipped/failed: %s", exc)

    return {
        "total": len(accounts),
        "ok": len(ok_accounts),
        "failed": len(bad_accounts),
        "bad_accounts": bad_accounts,
        "alert_sent": alert_sent,
    }
