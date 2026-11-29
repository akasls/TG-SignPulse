from __future__ import annotations

import logging
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger("backend.push_notifications")

_http_client: Optional[httpx.AsyncClient] = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=10,
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            follow_redirects=True,
        )
    return _http_client


def _is_valid_url(url: str) -> bool:
    url_str = str(url or "").strip().lower()
    return url_str.startswith("http://") or url_str.startswith("https://")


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
) -> None:
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text[:3900],
        "disable_web_page_preview": False,
    }
    if message_thread_id is not None:
        payload["message_thread_id"] = message_thread_id

    client = _get_http_client()
    response = await client.post(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        json=payload,
    )
    response.raise_for_status()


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
        client = _get_http_client()
        response = await client.post(bark_url, json=data)
        response.raise_for_status()
        return

    custom_url = (settings.get("keyword_monitor_custom_url") or "").strip()
    if not custom_url or not _is_valid_url(custom_url):
        logger.warning("Keyword monitor custom push URL is invalid or not configured")
        return

    request_payload = dict(payload)
    request_payload["title"] = title
    request_payload["body"] = body
    request_payload["url"] = url

    client = _get_http_client()
    if any(token in custom_url for token in ("{title}", "{body}", "{url}")):
        final_url = (
            custom_url.replace("{title}", quote(title))
            .replace("{body}", quote(body))
            .replace("{url}", quote(url))
        )
        response = await client.get(final_url)
        response.raise_for_status()
        return

    response = await client.post(custom_url, json=request_payload)
    response.raise_for_status()


async def send_system_notification(
    settings: Dict[str, Any],
    *,
    title: str,
    body: str,
    url: str = "",
    channel_override: Optional[str] = None,
) -> bool:
    """Unified notification sender supporting Telegram Bot, Bark, and custom Webhook."""
    channel = (
        channel_override
        or settings.get("notify_channel")
        or "telegram"
    ).strip().lower()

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
        client = _get_http_client()
        response = await client.post(bark_url, json=data)
        response.raise_for_status()
        return True

    if channel in ("webhook", "custom"):
        webhook_url = (
            settings.get("notify_webhook_url")
            or settings.get("keyword_monitor_custom_url")
            or ""
        ).strip()
        if not webhook_url or not _is_valid_url(webhook_url):
            raise ValueError("自定义 Webhook URL 未配置或格式无效")
        client = _get_http_client()
        if any(token in webhook_url for token in ("{title}", "{body}", "{url}")):
            final_url = (
                webhook_url.replace("{title}", quote(title))
                .replace("{body}", quote(body))
                .replace("{url}", quote(url))
            )
            response = await client.get(final_url)
            response.raise_for_status()
            return True
        response = await client.post(
            webhook_url,
            json={"title": title, "body": body, "url": url},
        )
        response.raise_for_status()
        return True

    # Default: telegram
    bot_token = (settings.get("telegram_bot_token") or "").strip()
    chat_id = (settings.get("telegram_bot_chat_id") or "").strip()
    if not bot_token or not chat_id:
        raise ValueError("Telegram Bot Token 或 Chat ID 未配置")
    text = f"{title}\n\n{body}" if body else title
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
    return True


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
        )
    except Exception as exc:
        logger.warning("Workflow failure notification skipped/failed: %s", exc)
        return False


async def send_login_notification(
    settings: Dict[str, Any],
    *,
    username: str,
    ip_address: str,
) -> None:
    if not settings.get("telegram_bot_notify_enabled"):
        return
    if not settings.get("telegram_bot_login_notify_enabled"):
        return

    body = f"用户: {username}\nIP: {ip_address or 'unknown'}"
    try:
        await send_system_notification(
            settings,
            title="TG-SignPulse 登录通知",
            body=body,
        )
    except Exception as exc:
        logger.warning("Login notification skipped/failed: %s", exc)
