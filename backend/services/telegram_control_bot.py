"""Optional lightweight Telegram Bot remote control service (strictly chat_id whitelisted)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx

from backend.core.logging_utils import redact_sensitive_text
from backend.services.push_notifications import (
    answer_telegram_callback_query,
    clear_telegram_message_reply_markup,
    send_telegram_bot_message,
)
from backend.utils.url_safety import is_safe_proxy_host_async
from tg_signer.async_utils import create_logged_task

logger = logging.getLogger("backend.control_bot")


class TelegramControlBotService:
    """Opt-in long-polling Telegram control bot (0 overhead when disabled)."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._signature: Optional[tuple[str, str, str]] = None
        self._offset: int = 0
        self._lock = asyncio.Lock()

    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def handle_command(self, text: str) -> str:
        raw = str(text or "").strip()
        if not raw:
            return ""
        parts = raw.split(maxsplit=1)
        cmd = parts[0].split("@", 1)[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/help", "/start"):
            return (
                "TG-SignPulse 远程微控命令：\n"
                "/status - 查看 VPS 内存、运行时间与异常摘要\n"
                "/brief - 获取今日巡检简报（成功率/失败/待验证/队列）\n"
                "/tasks - 列出自动化工作流及状态\n"
                "/run <任务名或ID> - 立即运行指定工作流\n"
                "/ok [任务名或ID] - 放行正在等待人工验证的任务继续执行\n"
                "/pause <任务名或ID> - 暂停指定工作流\n"
                "/resume <任务名或ID> - 恢复启用指定工作流\n"
                "/ram - 立即释放空闲会话与内存"
            )

        if cmd == "/status":
            from backend.api.routes.config import _collect_runtime_status
            from backend.services.workflows import get_workflow_service

            st = _collect_runtime_status()
            waiting = get_workflow_service().list_waiting_human_workflows()
            up_m = max(1, st.uptime_seconds // 60)
            extra = ""
            if waiting:
                names = ", ".join(str(w.get("workflow_name") or w.get("workflow_id")) for w in waiting[:5])
                extra = f"\n• 等待人工验证 ({len(waiting)}): {names}（完成后回复 /ok 续跑）"
            return (
                f"TG-SignPulse 运行状态\n"
                f"• 进程内存: {st.rss_mb} MB\n"
                f"• 磁盘占用: {st.storage_mb} MB\n"
                f"• 已运行: {up_m} 分钟\n"
                f"• 定时排程: {st.scheduled_jobs} · 实时监控: {st.active_monitor_workflows}\n"
                f"• 异常任务: {st.failed_workflows_count} · 失效账号: {st.expired_accounts_count}"
                f"{extra}"
            )

        if cmd == "/brief":
            from backend.services.agent_ops import op_get_daily_briefing

            b = op_get_daily_briefing()
            today = b.get("today") or {}
            waiting = b.get("waiting_human_workflows") or []
            expired = b.get("expired_accounts") or []
            failed = b.get("failed_workflows") or []
            lines = [
                f"TG-SignPulse 今日巡检简报 ({b.get('date')})",
                f"• 今日执行: {today.get('total_runs', 0)} 次 · 成功率 {today.get('success_rate_pct', 100)}%",
                f"• 失败任务: {len(failed)} · 失效账号: {len(expired)} · 等待人工验证: {len(waiting)}",
            ]
            if waiting:
                lines.append("• 待人工验证: " + ", ".join(str(w.get("workflow_name")) for w in waiting[:5]) + "（回复 /ok 续跑）")
            if failed:
                lines.append("• 异常任务: " + ", ".join(str(w.get("name")) for w in failed[:5]))
            if expired:
                lines.append("• 需重登账号: " + ", ".join(expired[:5]))
            return "\n".join(lines)

        if cmd in ("/ok", "/continue"):
            from backend.services.workflows import get_workflow_service

            svc = get_workflow_service()
            waiting = svc.list_waiting_human_workflows()
            if not arg:
                if not waiting:
                    return "当前没有正在等待人工验证的任务。"
                resumed_names: list[str] = []
                for item in waiting:
                    r = svc.resume_human_verification(str(item["workflow_id"]))
                    if r.get("resumed"):
                        resumed_names.append(str(item.get("workflow_name") or item["workflow_id"]))
                if not resumed_names:
                    return "未找到可恢复的人工验证会话。"
                return f"已放行并继续执行：{'、'.join(resumed_names)} ✅"

            needle = arg.lower()
            target = next(
                (
                    item
                    for item in waiting
                    if str(item.get("workflow_id") or "").lower() == needle
                    or needle in str(item.get("workflow_name") or "").lower()
                ),
                None,
            )
            if not target:
                return f"未找到正在等待人工验证的任务：{arg}"
            r = svc.resume_human_verification(str(target["workflow_id"]))
            if r.get("resumed"):
                return f"已放行任务「{target.get('workflow_name')}」继续执行后续步骤 ✅"
            return f"任务「{target.get('workflow_name')}」当前未处于等待人工验证状态。"

        if cmd == "/tasks":
            from backend.services.workflows import get_workflow_service

            wfs = get_workflow_service().list_workflows()
            if not wfs:
                return "当前暂无工作流任务。"
            lines = [f"共 {len(wfs)} 条自动化任务："]
            for wf in wfs[:25]:
                flag = "✅" if wf.get("enabled", True) else "⏸"
                pin = "📌" if wf.get("pinned") else ""
                lines.append(f"{flag}{pin} {wf.get('name')} ({wf.get('trigger_mode')}) [{wf.get('id')}]")
            if len(wfs) > 25:
                lines.append(f"... 其余 {len(wfs) - 25} 条未展示")
            return "\n".join(lines)

        if cmd == "/ram":
            from backend.api.routes.config import _get_process_rss_mb
            from backend.services.web_chat import get_web_chat_service
            from backend.utils.memory import trim_memory

            before = _get_process_rss_mb()
            try:
                await get_web_chat_service().disconnect()
            except Exception:
                pass
            trim_memory()
            after = _get_process_rss_mb()
            return f"已释放空闲资源：{before} MB → {after} MB"

        if cmd in ("/run", "/pause", "/resume"):
            if not arg:
                return f"用法：{cmd} <任务名或ID>"
            from backend.services.workflows import get_workflow_service

            svc = get_workflow_service()
            wfs = svc.list_workflows()
            needle = arg.lower()
            matched = next(
                (w for w in wfs if str(w.get("id") or "").lower() == needle or str(w.get("name") or "").lower() == needle),
                None,
            )
            if not matched:
                matched = next(
                    (w for w in wfs if needle in str(w.get("name") or "").lower()),
                    None,
                )
            if not matched:
                return f"未找到匹配的任务：{arg}"
            wf_id = str(matched["id"])
            wf_name = str(matched.get("name") or wf_id)

            if cmd == "/run":
                try:
                    await svc.start_workflow_run(wf_id)
                    return f"已启动任务「{wf_name}」({wf_id})"
                except Exception as exc:
                    return f"启动失败：{redact_sensitive_text(str(exc))}"

            next_enabled = cmd == "/resume"
            svc.update_workflow(wf_id, enabled=next_enabled)
            try:
                from backend.scheduler import sync_jobs

                await sync_jobs()
            except Exception:
                pass
            return f"任务「{wf_name}」已{'恢复启用 ✅' if next_enabled else '暂停 ⏸'}"

        return "未识别的命令，发送 /help 查看可用指令。"

    async def process_update(self, update: Dict[str, Any], *, bot_token: str, allowed_chat_id: str) -> bool:
        """Process a single Telegram getUpdates payload; strictly rejects non-whitelisted chat_ids."""
        cb = update.get("callback_query")
        if isinstance(cb, dict):
            cb_id = str(cb.get("id") or "").strip()
            cb_msg = cb.get("message") or {}
            cb_chat = cb_msg.get("chat") or {}
            cb_chat_id = str(cb_chat.get("id") or "").strip()
            if not cb_chat_id or cb_chat_id != str(allowed_chat_id).strip():
                logger.debug("ControlBot ignored callback_query from unauthorized chat_id=%s", cb_chat_id)
                return False
            data = str(cb.get("data") or "").strip()
            if not data.startswith("ok:"):
                await answer_telegram_callback_query(
                    bot_token=bot_token, callback_query_id=cb_id, text="不支持的操作"
                )
                return False
            wf_arg = data[3:].strip()
            cmd_text = "/ok" if (not wf_arg or wf_arg == "all") else f"/ok {wf_arg}"
            reply = await self.handle_command(cmd_text)
            await answer_telegram_callback_query(
                bot_token=bot_token,
                callback_query_id=cb_id,
                text=reply or "已处理",
            )
            msg_id = cb_msg.get("message_id")
            if msg_id:
                await clear_telegram_message_reply_markup(
                    bot_token=bot_token,
                    chat_id=cb_chat_id,
                    message_id=int(msg_id),
                )
            if reply:
                await send_telegram_bot_message(
                    bot_token=bot_token,
                    chat_id=cb_chat_id,
                    text=reply,
                    message_thread_id=cb_msg.get("message_thread_id"),
                )
            return True

        msg = update.get("message") or update.get("edited_message")
        if not isinstance(msg, dict):
            return False
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id or chat_id != str(allowed_chat_id).strip():
            logger.debug("ControlBot ignored message from unauthorized chat_id=%s", chat_id)
            return False
        text = str(msg.get("text") or "").strip()
        if not text.startswith("/"):
            return False
        reply = await self.handle_command(text)
        if reply:
            await send_telegram_bot_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=reply,
                message_thread_id=msg.get("message_thread_id"),
            )
        return True

    async def _poll_loop(
        self, bot_token: str, allowed_chat_id: str, proxy_url: Optional[str] = None
    ) -> None:
        url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
        allowed_updates = '["message","callback_query"]'
        client_kwargs: Dict[str, Any] = {
            "timeout": httpx.Timeout(35.0, connect=10.0),
            "follow_redirects": False,
        }
        if proxy_url:
            client_kwargs["proxy"] = proxy_url
        consecutive_errors = 0
        async with httpx.AsyncClient(**client_kwargs) as client:
            # On cold start, drain stale queued updates so hours-old /run commands are never replayed
            if self._offset == 0:
                try:
                    drain = await client.get(
                        url,
                        params={"offset": -1, "timeout": 0, "allowed_updates": allowed_updates},
                    )
                    if drain.status_code == 200:
                        ddata = drain.json()
                        if ddata.get("ok") and isinstance(ddata.get("result"), list) and ddata["result"]:
                            self._offset = int(ddata["result"][-1].get("update_id") or 0) + 1
                except Exception:
                    pass

            while True:
                try:
                    resp = await client.get(
                        url,
                        params={
                            "offset": self._offset,
                            "timeout": 25,
                            "allowed_updates": allowed_updates,
                        },
                    )
                    if resp.status_code == 200:
                        consecutive_errors = 0
                        data = resp.json()
                        if data.get("ok") and isinstance(data.get("result"), list):
                            for upd in data["result"]:
                                upd_id = int(upd.get("update_id") or 0)
                                if upd_id >= self._offset:
                                    self._offset = upd_id + 1
                                try:
                                    await self.process_update(
                                        upd,
                                        bot_token=bot_token,
                                        allowed_chat_id=allowed_chat_id,
                                    )
                                except Exception as exc:
                                    logger.warning(
                                        "ControlBot command error: %s",
                                        redact_sensitive_text(str(exc)),
                                    )
                    else:
                        consecutive_errors += 1
                        logger.warning("ControlBot getUpdates returned HTTP %d", resp.status_code)
                        await asyncio.sleep(min(30.0, 5.0 * (2 ** min(consecutive_errors - 1, 3))))
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    consecutive_errors += 1
                    logger.debug("ControlBot poll error: %s", redact_sensitive_text(str(exc)))
                    await asyncio.sleep(min(30.0, 5.0 * (2 ** min(consecutive_errors - 1, 3))))

    async def _stop_unlocked(self) -> None:
        self._signature = None
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def sync_from_settings(self, settings: Optional[Dict[str, Any]] = None) -> None:
        if settings is None:
            from backend.services.config import get_config_service

            settings = get_config_service().get_global_settings()
        enabled = bool(settings.get("control_bot_enabled", False))
        token = str(settings.get("telegram_bot_token") or "").strip()
        chat_id = str(settings.get("telegram_bot_chat_id") or "").strip()
        raw_proxy = str(settings.get("global_proxy") or "").strip()
        proxy_url: Optional[str] = None
        if raw_proxy:
            try:
                parsed = urlparse(raw_proxy)
                scheme = (parsed.scheme or "").lower()
                host = (parsed.hostname or "").strip()
                port = parsed.port or (1080 if scheme.startswith("socks") else 8080)
                if scheme in ("http", "https", "socks5", "socks5h", "socks4") and host:
                    if await is_safe_proxy_host_async(host, int(port)):
                        proxy_url = raw_proxy.replace("socks5h://", "socks5://")
                    else:
                        logger.warning("ControlBot ignored unsafe global_proxy host")
            except Exception:
                proxy_url = None

        async with self._lock:
            if not enabled or not token or not chat_id:
                await self._stop_unlocked()
                return

            sig = (token, chat_id, proxy_url or "")
            if self._signature == sig and self.is_running():
                return

            prev_token = self._signature[0] if self._signature else None
            await self._stop_unlocked()
            if prev_token != token:
                self._offset = 0
            self._signature = sig
            self._task = create_logged_task(
                self._poll_loop(token, chat_id, proxy_url=proxy_url),
                logger=logger,
                description="telegram control bot poll loop",
            )
            logger.info("Telegram Control Bot started (whitelisted chat_id=%s)", chat_id)

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_unlocked()


_control_bot_service: Optional[TelegramControlBotService] = None


def get_control_bot_service() -> TelegramControlBotService:
    global _control_bot_service
    if _control_bot_service is None:
        _control_bot_service = TelegramControlBotService()
    return _control_bot_service
