"""Optional lightweight Telegram Bot remote control service (strictly chat_id whitelisted)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from backend.core.logging_utils import redact_sensitive_text
from backend.services.push_notifications import (
    answer_telegram_callback_query,
    edit_telegram_bot_message_text,
    send_telegram_bot_message,
)
from backend.utils.url_safety import is_safe_proxy_host_async
from tg_signer.async_utils import create_logged_task

logger = logging.getLogger("backend.control_bot")


class TelegramControlBotService:
    """Opt-in long-polling Telegram control bot (0 overhead when disabled)."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._signature: Optional[tuple[str, str, str, bool]] = None
        self._offset: int = 0
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._pending_heal_proposals: Dict[str, tuple[float, List[Dict[str, Any]]]] = {}

    def _get_lock(self) -> asyncio.Lock:
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if self._lock is None or (current_loop is not None and self._lock_loop is not current_loop):
            self._lock = asyncio.Lock()
            self._lock_loop = current_loop
        return self._lock

    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def handle_command(self, text: str) -> str:
        reply, _markup = await self.handle_command_rich(text)
        return reply

    async def handle_command_rich(self, text: str) -> tuple[str, Optional[Dict[str, Any]]]:
        raw = str(text or "").strip()
        if not raw:
            return "", None
        parts = raw.split(maxsplit=1)
        cmd = parts[0].split("@", 1)[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/help", "/start"):
            return (
                "TG-SignPulse 远程微控命令：\n"
                "/status - 查看 VPS 内存、运行时间与异常摘要\n"
                "/brief - 获取今日巡检简报（成功率/失败/队列）\n"
                "/tasks [#标签] - 列出自动化工作流（可按标签筛选）\n"
                "/run <任务名|ID|#标签> - 立即运行指定工作流或整组标签\n"
                "/pause <任务名或ID> - 暂停指定工作流\n"
                "/resume <任务名或ID> - 恢复启用指定工作流\n"
                "/loot - 查看最新未使用战利品/卡密并一键标已用\n"
                "/alpha - 查看高分新线报并一键建流或忽略\n"
                "/quarantine - 查看自动熔断隔离账号并一键解除\n"
                "/warmup - 立即执行一次账号轻互动保活\n"
                "/catchup - 立即扫描并补跑今日漏签任务\n"
                "/hygiene - 查看临时加群状态并一键清理到期群\n"
                "/heal <任务名或ID> - 生成 AI 自愈修复方案并一键应用\n"
                "/spambot [账号名] - 查看或探测 @SpamBot 双向状态\n"
                "/proxies - 查看代理池健康度并一键测活或重分配\n"
                "/kickall [用户名] - 强制踢下线全部已登录 Web 设备\n"
                "/ram - 立即释放空闲会话与内存",
                None,
            )

        if cmd == "/status":
            from backend.api.routes.config import _collect_runtime_status

            st = _collect_runtime_status()
            up_m = max(1, st.uptime_seconds // 60)
            return (
                f"TG-SignPulse 运行状态\n"
                f"• 进程内存: {st.rss_mb} MB\n"
                f"• 磁盘占用: {st.storage_mb} MB\n"
                f"• 已运行: {up_m} 分钟\n"
                f"• 定时排程: {st.scheduled_jobs} · 实时监控: {st.active_monitor_workflows}\n"
                f"• 异常任务: {st.failed_workflows_count} · 失效账号: {st.expired_accounts_count}",
                None,
            )

        if cmd == "/brief":
            from backend.services.agent_ops import op_get_daily_briefing

            b = op_get_daily_briefing()
            today = b.get("today") or {}
            expired = b.get("expired_accounts") or []
            failed = b.get("failed_workflows") or []
            lines = [
                f"TG-SignPulse 今日巡检简报 ({b.get('date')})",
                f"• 今日执行: {today.get('total_runs', 0)} 次 · 成功率 {today.get('success_rate_pct', 100)}%",
                f"• 失败任务: {len(failed)} · 失效账号: {len(expired)}",
            ]
            if failed:
                lines.append("• 异常任务: " + ", ".join(str(w.get("name")) for w in failed[:5]))
            if expired:
                lines.append("• 需重登账号: " + ", ".join(expired[:5]))
            return "\n".join(lines), None

        if cmd == "/tasks":
            from backend.services.workflows import get_workflow_service

            wfs = get_workflow_service().list_workflows()
            tag_filter = arg.strip().lstrip("#").lower() if arg.strip() else ""
            if tag_filter:
                wfs = [
                    w for w in wfs
                    if any(str(t).lower() == tag_filter for t in (w.get("tags") or []))
                ]
            if not wfs:
                return (
                    f"未找到标签 #{tag_filter} 下的工作流。" if tag_filter else "当前暂无工作流任务。",
                    None,
                )
            head = f"标签 #{tag_filter} 下共 {len(wfs)} 条任务：" if tag_filter else f"共 {len(wfs)} 条自动化任务："
            lines = [head]
            for wf in wfs[:25]:
                flag = "✅" if wf.get("enabled", True) else "⏸"
                pin = "📌" if wf.get("pinned") else ""
                tg_list = [f"#{t}" for t in (wf.get("tags") or [])[:3]]
                tg_txt = f" {' '.join(tg_list)}" if tg_list else ""
                lines.append(f"{flag}{pin} {wf.get('name')} ({wf.get('trigger_mode')}){tg_txt} [{wf.get('id')}]")
            if len(wfs) > 25:
                lines.append(f"... 其余 {len(wfs) - 25} 条未展示")
            return "\n".join(lines), None

        if cmd == "/loot":
            from backend.core.database import get_session_local
            from backend.services.loot_vault import list_loot_items

            db = get_session_local()()
            try:
                res = list_loot_items(db, status="unused", limit=8)
            finally:
                db.close()
            items = res.get("items") or []
            summary = res.get("summary") or {}
            if not items:
                return f"战利品库暂无未使用条目（总计 {summary.get('total', 0)} 项）。", None
            lines = [f"🎁 未使用战利品/卡密（共 {summary.get('unused', len(items))} 项，展示前 {len(items)} 项）："]
            kb_rows: List[List[Dict[str, str]]] = []
            for it in items:
                val_prev = str(it.get("value") or "")
                if len(val_prev) > 40:
                    val_prev = val_prev[:37] + "..."
                lines.append(f"#{it['id']} [{it.get('category')}] {val_prev} ({it.get('account_name') or '-'})")
                kb_rows.append([{"text": f"✅ 标已用 #{it['id']}", "callback_data": f"cb:loot_used:{it['id']}"}])
            return "\n".join(lines), {"inline_keyboard": kb_rows}

        if cmd == "/catchup":
            from backend.services.workflow_modules.catchup import run_daily_catchup_sweep

            res = await run_daily_catchup_sweep()
            return (
                f"漏签补跑检查完成：\n"
                f"• 待补跑任务: {res.get('checked', 0)}\n"
                f"• 已触发补跑: {res.get('triggered', 0)}",
                None,
            )

        if cmd == "/hygiene":
            from backend.core.database import get_session_local
            from backend.services.ephemeral_joins import list_ephemeral_joins

            db = get_session_local()()
            try:
                res = list_ephemeral_joins(db, limit=1)
            finally:
                db.close()
            sm = res.get("summary") or {}
            markup = (
                {"inline_keyboard": [[{"text": "🧹 清理到期群", "callback_data": "cb:hygiene_clean"}]]}
                if int(sm.get("due") or 0) > 0
                else None
            )
            return (
                f"临时加群清理概况：\n"
                f"• 追踪中: {sm.get('active', 0)} · 待退群到期: {sm.get('due', 0)}\n"
                f"• 已退群: {sm.get('left', 0)} · 已保留: {sm.get('kept', 0)}",
                markup,
            )

        if cmd == "/spambot":
            from backend.utils.tg_session import get_account_profile, list_account_names

            if arg:
                from backend.services.anti_ban import check_account_spambot

                res = await check_account_spambot(arg)
                return f"@SpamBot 探测 [{res['account_name']}]: {res['status']}\n{res['message']}", None
            accs = list_account_names()
            if not accs:
                return "暂无已配置账号。", None
            lines = ["@SpamBot 账号双向状态："]
            for a in accs[:20]:
                prof = get_account_profile(a)
                st = prof.get("spambot_status") or "未检测"
                lines.append(f"• {a}: {st}")
            lines.append("提示：发送 /spambot <账号名> 立即实测。")
            return "\n".join(lines), None

        if cmd == "/alpha":
            from backend.core.database import get_session_local
            from backend.services.alpha_radar import list_alpha_drops

            db = get_session_local()()
            try:
                drops = list_alpha_drops(db, status="new", limit=5)
            finally:
                db.close()
            if not drops:
                return "暂无待处理的 Alpha 新线报。", None
            lines = [f"📡 待处理 Alpha 线报（{len(drops)} 条）："]
            kb_rows: list[list[Dict[str, str]]] = []
            for d in drops:
                did = int(d["id"])
                lines.append(f"• [{d['score']}/10] #{did} {d['title']}")
                kb_rows.append(
                    [
                        {"text": f"✨ 建流 #{did}", "callback_data": f"cb:alpha_draft:{did}"},
                        {"text": f"忽略 #{did}", "callback_data": f"cb:alpha_dismiss:{did}"},
                    ]
                )
            return "\n".join(lines), {"inline_keyboard": kb_rows}

        if cmd == "/quarantine":
            from backend.utils.tg_session import is_account_quarantined, list_account_names

            q_items = []
            for a in list_account_names():
                qf, qr, qu = is_account_quarantined(a)
                if qf:
                    q_items.append((a, qr, qu))
            if not q_items:
                return "当前没有处于熔断隔离状态的账号 ✅", None
            lines = [f"🛡 隔离账号（{len(q_items)} 个）："]
            kb_rows = []
            for acc_name, qr, _qu in q_items[:10]:
                lines.append(f"• {acc_name}: {qr[:60]}")
                kb_rows.append([{"text": f"🔓 解除 {acc_name}", "callback_data": f"cb:unquarantine:{acc_name}"}])
            return "\n".join(lines), {"inline_keyboard": kb_rows}

        if cmd == "/warmup":
            from backend.services.warmup import run_account_warmup_sweep

            res = await run_account_warmup_sweep()
            return (
                f"🔥 账号轻保活完成：\n"
                f"检查 {res.get('checked', 0)} · 成功 {res.get('warmed', 0)} · 跳过 {res.get('skipped', 0)} · 失败 {res.get('failed', 0)}",
                None,
            )

        if cmd == "/proxies":
            from backend.core.database import get_session_local
            from backend.services.proxy_pool import list_proxy_nodes

            db = get_session_local()()
            try:
                pool = list_proxy_nodes(db)
            finally:
                db.close()
            summary = pool.get("summary") or {}
            items = list(pool.get("items") or [])
            if not items:
                return "当前代理池为空，可在系统设置中批量导入。", None
            items.sort(key=lambda x: int(x.get("health_score") if x.get("health_score") is not None else 70))
            lines = [
                f"🌐 代理池健康概览：共 {summary.get('total', 0)} 个 · 健康 {summary.get('healthy', 0)} · 异常 {summary.get('degraded', 0)} · 失效 {summary.get('dead', 0)}",
            ]
            for node in items[:6]:
                lat = f" · {node['latency_ms']}ms" if node.get("latency_ms") is not None else ""
                lines.append(
                    f"• {node.get('masked_url')} ({node.get('health_score', 70)}分{lat} · 绑{node.get('assigned_count', 0)}号)"
                )
            kb_row = [{"text": "🔄 全部测活", "callback_data": "cb:proxy_check_all"}]
            if (summary.get("degraded", 0) or 0) > 0 or (summary.get("dead", 0) or 0) > 0:
                kb_row.append({"text": "🔀 重分配异常账号", "callback_data": "cb:proxy_reassign"})
            return "\n".join(lines), {"inline_keyboard": [kb_row]}

        if cmd == "/kickall":
            from backend.core.auth import revoke_all_user_tokens

            if arg:
                revoke_all_user_tokens(arg)
                return f"🚨 已强制踢下线账号「{arg}」的全部 Web 登录设备。", None
            from backend.core.database import get_session_local
            from backend.models.user import User

            db = get_session_local()()
            try:
                names = [str(u.username) for u in db.query(User).all() if u.username]
            finally:
                db.close()
            for uname in names:
                revoke_all_user_tokens(uname)
            return f"🚨 已强制踢下线全部管理员账号（共 {len(names)} 个）的所有 Web 设备。", None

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
            return f"已释放空闲资源：{before} MB → {after} MB", None

        if cmd in ("/run", "/pause", "/resume", "/heal"):
            if not arg:
                return f"用法：{cmd} <任务名或ID>", None
            from backend.services.workflows import get_workflow_service

            svc = get_workflow_service()
            wfs = svc.list_workflows()
            if cmd == "/run" and arg.startswith("#"):
                tag_key = arg[1:].strip().lower()
                if not tag_key:
                    return "请提供有效标签，例如：/run #机场签到", None
                group_wfs = [
                    w for w in wfs
                    if w.get("enabled", True)
                    and w.get("trigger_mode") != "monitor"
                    and any(str(t).lower() == tag_key for t in (w.get("tags") or []))
                ]
                if not group_wfs:
                    return f"标签 #{tag_key} 下没有可运行的启用任务。", None
                total_matched = len(group_wfs)
                max_batch = 10
                if total_matched > max_batch:
                    group_wfs = group_wfs[:max_batch]
                ok_names: list[str] = []
                err_names: list[str] = []
                for w in group_wfs:
                    try:
                        await svc.start_workflow_run(str(w["id"]))
                        ok_names.append(str(w.get("name") or w["id"]))
                    except Exception as exc:
                        err_names.append(f"{w.get('name') or w['id']}({redact_sensitive_text(str(exc))[:30]})")
                msg = f"标签 #{tag_key} 批量启动：成功 {len(ok_names)}/{len(group_wfs)}"
                if total_matched > max_batch:
                    msg += f"（已按单批上限截断，共 {total_matched} 个）"
                if ok_names:
                    msg += "\n• 已触发: " + ", ".join(ok_names[:8])
                if err_names:
                    msg += "\n• 失败: " + ", ".join(err_names[:5])
                return msg, None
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
                return f"未找到匹配的任务：{arg}", None
            wf_id = str(matched["id"])
            wf_name = str(matched.get("name") or wf_id)

            if cmd == "/heal":
                from backend.services.workflow_modules.self_heal import generate_heal_proposal

                prop = await generate_heal_proposal(svc, wf_id)
                changes = prop.get("changes") or []
                lines = [
                    f"🔧 自愈诊断「{wf_name}」({prop.get('mode')})",
                    str(prop.get("summary") or ""),
                ]
                markup = None
                if changes:
                    now_mono = time.monotonic()
                    # Bound cache to 20 entries and prune expired proposals (>15m)
                    expired = [k for k, (ts, _) in self._pending_heal_proposals.items() if (now_mono - ts) > 900.0]
                    for ek in expired:
                        self._pending_heal_proposals.pop(ek, None)
                    while len(self._pending_heal_proposals) >= 20:
                        self._pending_heal_proposals.pop(next(iter(self._pending_heal_proposals)), None)
                    self._pending_heal_proposals[wf_id] = (now_mono, list(prop.get("proposed_steps") or []))
                    for ch in changes[:5]:
                        lines.append(f"• {ch.get('step_type')}.{ch.get('field')}: {ch.get('before')} → {ch.get('after')}")
                    markup = {
                        "inline_keyboard": [
                            [{"text": "🔧 一键应用自愈", "callback_data": f"cb:heal_apply:{wf_id}"}]
                        ]
                    }
                return "\n".join(lines), markup

            if cmd == "/run":
                try:
                    await svc.start_workflow_run(wf_id)
                    return f"已启动任务「{wf_name}」({wf_id})", None
                except Exception as exc:
                    return f"启动失败：{redact_sensitive_text(str(exc))}", None

            next_enabled = cmd == "/resume"
            try:
                svc.update_workflow(wf_id, enabled=next_enabled)
            except Exception as exc:
                return f"操作失败：{redact_sensitive_text(str(exc))}", None
            try:
                from backend.scheduler import sync_jobs

                await sync_jobs()
            except Exception as exc:
                logger.warning("ControlBot sync_jobs after %s failed: %s", cmd, exc)
            return f"任务「{wf_name}」已{'恢复启用 ✅' if next_enabled else '暂停 ⏸'}", None

        return "未识别的命令，发送 /help 查看可用指令。", None

    async def _handle_callback_query(
        self,
        cbq: Dict[str, Any],
        *,
        bot_token: str,
        allowed_chat_id: str,
        commands_enabled: bool = True,
    ) -> bool:
        cbq_id = str(cbq.get("id") or "").strip()
        cb_msg = cbq.get("message") or {}
        cb_chat = cb_msg.get("chat") or {}
        chat_id = str(cb_chat.get("id") or "").strip()
        if not chat_id or chat_id != str(allowed_chat_id).strip():
            logger.debug("ControlBot ignored callback from unauthorized chat_id=%s", chat_id)
            return False
        data = str(cbq.get("data") or "").strip()
        if not commands_enabled and not (
            data.startswith("tglogin:") or data.startswith("cb:kickall:")
        ):
            logger.debug("ControlBot callback-only mode ignored callback=%s", data[:32])
            return False
        reply = ""
        toast = "已处理"

        try:
            if data.startswith("tglogin:"):
                from backend.services.tg_login import get_tg_login_service

                res = get_tg_login_service().handle_callback(data)
                toast = str(res.get("toast") or "已处理")
                if cbq_id:
                    await answer_telegram_callback_query(
                        bot_token=bot_token,
                        callback_query_id=cbq_id,
                        text=toast,
                    )
                raw_msg_id = cb_msg.get("message_id")
                orig_text = str(cb_msg.get("text") or "").strip()
                if raw_msg_id is not None and res.get("verdict_line"):
                    try:
                        msg_id = int(raw_msg_id)
                        next_text = (
                            f"{orig_text}\n\n{res['verdict_line']}"
                            if orig_text
                            else str(res["verdict_line"])
                        )
                        await edit_telegram_bot_message_text(
                            bot_token=bot_token,
                            chat_id=chat_id,
                            message_id=msg_id,
                            text=next_text,
                            reply_markup={"inline_keyboard": []},
                        )
                    except (TypeError, ValueError):
                        pass
                return True
            if data.startswith("cb:kickall:"):
                from backend.core.auth import revoke_all_user_tokens

                target_user = data.split(":", 2)[2].strip()[:100]
                if not target_user:
                    return False
                revoke_all_user_tokens(target_user)
                toast = "已强制踢下线全部设备"
                if cbq_id:
                    await answer_telegram_callback_query(
                        bot_token=bot_token,
                        callback_query_id=cbq_id,
                        text=toast,
                    )
                raw_msg_id = cb_msg.get("message_id")
                orig_text = str(cb_msg.get("text") or "").strip()
                verdict = f"🚨 已强制踢下线账号「{target_user}」的全部设备"
                if raw_msg_id is not None:
                    try:
                        await edit_telegram_bot_message_text(
                            bot_token=bot_token,
                            chat_id=chat_id,
                            message_id=int(raw_msg_id),
                            text=f"{orig_text}\n\n{verdict}" if orig_text else verdict,
                            reply_markup={"inline_keyboard": []},
                        )
                    except (TypeError, ValueError):
                        pass
                return True
            if data.startswith("cb:loot_used:"):
                item_id = int(data.split(":", 2)[2])
                from backend.core.database import get_session_local
                from backend.services.loot_vault import update_loot_item

                db = get_session_local()()
                try:
                    upd = update_loot_item(db, item_id, status="used")
                finally:
                    db.close()
                if upd is not None:
                    toast = f"#{item_id} 已标已用"
                    reply = f"✅ 战利品 #{item_id} 已标记为已使用。"
                else:
                    toast = "记录不存在"
                    reply = f"未找到战利品 #{item_id}。"
            elif data == "cb:hygiene_clean":
                from backend.services.ephemeral_joins import cleanup_due_ephemeral_joins

                res = await cleanup_due_ephemeral_joins()
                toast = f"已退群 {res.get('left', 0)}"
                reply = f"🧹 临时群清理完成：检查 {res.get('checked', 0)}，已退 {res.get('left', 0)}，失败 {res.get('failed', 0)}。"
            elif data.startswith("cb:alpha_draft:"):
                drop_id = int(data.split(":", 2)[2])
                from backend.core.database import get_session_local
                from backend.models.alpha_drop import AlphaDrop
                from backend.services.alpha_radar import serialize_alpha_drop
                from backend.services.workflows import get_workflow_service

                db = get_session_local()()
                try:
                    row = db.query(AlphaDrop).filter(AlphaDrop.id == drop_id).first()
                    if row is None:
                        toast = "线报不存在"
                        reply = f"未找到线报 #{drop_id}。"
                    else:
                        info = serialize_alpha_drop(row)
                        links = " ".join(info["bot_links"][:3])
                        prompt = f"每天定时给 {links or info['title']} 自动签到并领取奖励：{info['summary'][:200]}"
                        wf_svc = get_workflow_service()
                        draft_res = await wf_svc.generate_workflow_draft(prompt, preferred_category="scheduled")
                        d_obj = draft_res.get("draft") if isinstance(draft_res, dict) and isinstance(draft_res.get("draft"), dict) else draft_res
                        wf_name = str((d_obj or {}).get("name") or info["title"] or f"Alpha #{drop_id}")[:120]
                        created_wf = wf_svc.create_workflow(
                            name=wf_name,
                            description=str((d_obj or {}).get("description") or info["summary"][:200]),
                            category=(d_obj or {}).get("category") or "scheduled",
                            account_names=(d_obj or {}).get("account_names") or ["*"],
                            target_bot=str((d_obj or {}).get("target_bot") or (info["bot_links"][0] if info["bot_links"] else "")),
                            target_bots=(d_obj or {}).get("target_bots") or (info["bot_links"][:3] if info["bot_links"] else None),
                            steps=list((d_obj or {}).get("steps") or [{"type": "smart_checkin"}]),
                            trigger_mode=str((d_obj or {}).get("trigger_mode") or "range"),
                            schedule_time=str((d_obj or {}).get("schedule_time") or "08:00"),
                            range_start=str((d_obj or {}).get("range_start") or "08:00"),
                            range_end=str((d_obj or {}).get("range_end") or "09:30"),
                            enabled=False,
                        )
                        row.status = "drafted"
                        db.commit()
                        toast = "已创建暂停工作流"
                        reply = f"✨ 已基于线报 #{drop_id} 创建暂停态工作流「{created_wf['name']}」。"
                finally:
                    db.close()
            elif data.startswith("cb:alpha_dismiss:"):
                drop_id = int(data.split(":", 2)[2])
                from backend.core.database import get_session_local
                from backend.services.alpha_radar import update_alpha_drop_status

                db = get_session_local()()
                try:
                    upd = update_alpha_drop_status(db, drop_id, "dismissed")
                finally:
                    db.close()
                toast = "已忽略" if upd else "不存在"
                reply = f"已忽略线报 #{drop_id}。" if upd else f"未找到线报 #{drop_id}。"
            elif data.startswith("cb:unquarantine:"):
                acc_raw = data.split(":", 2)[2].strip()
                from backend.utils.names import validate_storage_name
                from backend.utils.tg_session import clear_account_quarantine

                acc_clean = validate_storage_name(acc_raw, field_name="account_name")
                clear_account_quarantine(acc_clean)
                toast = f"已解除 {acc_clean}"
                reply = f"🔓 已解除账号 {acc_clean} 的隔离状态。"
            elif data == "cb:proxy_check_all":
                from backend.services.proxy_pool import check_all_proxies

                res = await check_all_proxies()
                toast = f"测活 {res.get('checked', 0)} 个"
                reply = f"🔄 代理池测活完成：共 {res.get('checked', 0)} · 健康 {res.get('healthy', 0)} · 失效 {res.get('dead', 0)}。"
            elif data == "cb:proxy_reassign":
                from backend.core.database import get_session_local
                from backend.services.proxy_pool import reassign_degraded_proxies

                db = get_session_local()()
                try:
                    rr = reassign_degraded_proxies(db)
                    toast = f"已重分配 {rr.get('reassigned_count', 0)} 号"
                    reply = f"🔀 已将 {rr.get('reassigned_count', 0)} 个异常代理账号切换至健康节点。"
                except ValueError as exc:
                    toast = "无可用代理"
                    reply = f"重分配失败：{redact_sensitive_text(str(exc))}"
                finally:
                    db.close()
            elif data.startswith("cb:heal_apply:"):
                wf_id = data.split(":", 2)[2].strip()
                cached = self._pending_heal_proposals.pop(wf_id, None)
                if not cached or (time.monotonic() - cached[0]) > 900.0:
                    toast = "方案已过期"
                    reply = f"自愈方案已过期，请重新发送 /heal {wf_id}。"
                else:
                    from backend.services.workflow_modules.self_heal import apply_heal_proposal
                    from backend.services.workflows import get_workflow_service

                    apply_heal_proposal(get_workflow_service(), wf_id, cached[1])
                    try:
                        from backend.scheduler import sync_jobs

                        await sync_jobs()
                    except Exception:
                        pass
                    toast = "已应用修复"
                    reply = f"🔧 已应用工作流 {wf_id} 的自愈修复并重置失败计数。"
            else:
                return False
        except Exception as exc:
            toast = "执行失败"
            reply = f"操作失败：{redact_sensitive_text(str(exc))}"

        if cbq_id:
            try:
                await answer_telegram_callback_query(
                    bot_token=bot_token,
                    callback_query_id=cbq_id,
                    text=toast,
                )
            except Exception:
                pass
        if reply:
            await send_telegram_bot_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=reply,
            )
        return True

    async def process_update(
        self,
        update: Dict[str, Any],
        *,
        bot_token: str,
        allowed_chat_id: str,
        commands_enabled: bool = True,
    ) -> bool:
        """Process a single Telegram getUpdates payload; strictly rejects non-whitelisted chat_ids."""
        if not isinstance(update, dict):
            return False
        cbq = update.get("callback_query")
        if isinstance(cbq, dict):
            return await self._handle_callback_query(
                cbq,
                bot_token=bot_token,
                allowed_chat_id=allowed_chat_id,
                commands_enabled=commands_enabled,
            )
        if not commands_enabled:
            return False
        msg = update.get("message") or update.get("edited_message")
        if not isinstance(msg, dict):
            return False
        chat = msg.get("chat")
        if not isinstance(chat, dict):
            return False
        chat_id = str(chat.get("id") or "").strip()
        if not chat_id or chat_id != str(allowed_chat_id).strip():
            logger.debug("ControlBot ignored message from unauthorized chat_id=%s", chat_id)
            return False
        text = str(msg.get("text") or "").strip()
        if not text.startswith("/"):
            return False
        markup: Optional[Dict[str, Any]] = None
        try:
            reply, markup = await self.handle_command_rich(text)
        except Exception as exc:
            logger.warning("ControlBot handle_command failed: %s", redact_sensitive_text(str(exc)))
            reply = f"指令执行异常：{redact_sensitive_text(str(exc))}"
        if reply:
            raw_thread = msg.get("message_thread_id")
            try:
                thread_id = int(raw_thread) if raw_thread is not None and str(raw_thread).strip() != "" else None
            except (TypeError, ValueError):
                thread_id = None
            send_kwargs: Dict[str, Any] = {
                "bot_token": bot_token,
                "chat_id": chat_id,
                "text": reply,
                "message_thread_id": thread_id,
            }
            if markup is not None:
                send_kwargs["reply_markup"] = markup
            await send_telegram_bot_message(**send_kwargs)
        return True

    async def _poll_loop(
        self,
        bot_token: str,
        allowed_chat_id: str,
        proxy_url: Optional[str] = None,
        *,
        commands_enabled: bool = True,
    ) -> None:
        url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
        allowed_updates = (
            '["message","callback_query"]' if commands_enabled else '["callback_query"]'
        )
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
                        if (
                            isinstance(ddata, dict)
                            and ddata.get("ok")
                            and isinstance(ddata.get("result"), list)
                            and ddata["result"]
                            and isinstance(ddata["result"][-1], dict)
                        ):
                            self._offset = int(ddata["result"][-1].get("update_id") or 0) + 1
                except Exception as exc:
                    logger.debug("ControlBot initial drain skipped: %s", redact_sensitive_text(str(exc)))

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
                        try:
                            data = resp.json()
                        except Exception as exc:
                            consecutive_errors += 1
                            logger.warning(
                                "ControlBot getUpdates returned non-JSON payload: %s",
                                redact_sensitive_text(str(exc)),
                            )
                            await asyncio.sleep(min(30.0, 5.0 * (2 ** min(consecutive_errors - 1, 3))))
                            continue
                        if not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("result"), list):
                            consecutive_errors += 1
                            desc = redact_sensitive_text(
                                str(data.get("description") if isinstance(data, dict) else "malformed payload")
                            )
                            logger.warning("ControlBot getUpdates returned error payload: %s", desc)
                            await asyncio.sleep(min(30.0, 5.0 * (2 ** min(consecutive_errors - 1, 3))))
                            continue

                        consecutive_errors = 0
                        for upd in data["result"]:
                            if not isinstance(upd, dict):
                                continue
                            try:
                                upd_id = int(upd.get("update_id") or 0)
                            except (TypeError, ValueError):
                                continue
                            if upd_id >= self._offset:
                                self._offset = upd_id + 1
                            try:
                                await self.process_update(
                                    upd,
                                    bot_token=bot_token,
                                    allowed_chat_id=allowed_chat_id,
                                    commands_enabled=commands_enabled,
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
        commands_enabled = bool(settings.get("control_bot_enabled", False))
        callbacks_needed = bool(settings.get("telegram_login_enabled", False)) or (
            bool(settings.get("telegram_bot_notify_enabled", False))
            and bool(settings.get("telegram_bot_login_notify_enabled", False))
        )
        should_run = commands_enabled or callbacks_needed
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

        async with self._get_lock():
            if not should_run or not token or not chat_id:
                await self._stop_unlocked()
                return

            sig = (token, chat_id, proxy_url or "", commands_enabled)
            if self._signature == sig and self.is_running():
                return

            prev_token = self._signature[0] if self._signature else None
            await self._stop_unlocked()
            if prev_token != token:
                self._offset = 0
            self._signature = sig
            mode_desc = "full control" if commands_enabled else "callback-only"
            self._task = create_logged_task(
                self._poll_loop(
                    token,
                    chat_id,
                    proxy_url=proxy_url,
                    commands_enabled=commands_enabled,
                ),
                logger=logger,
                description=f"telegram control bot poll loop ({mode_desc})",
            )
            logger.info(
                "Telegram Control Bot started in %s mode (whitelisted chat_id=%s)",
                mode_desc,
                chat_id,
            )

    async def stop(self) -> None:
        async with self._get_lock():
            await self._stop_unlocked()


_control_bot_service: Optional[TelegramControlBotService] = None


def get_control_bot_service() -> TelegramControlBotService:
    global _control_bot_service
    if _control_bot_service is None:
        _control_bot_service = TelegramControlBotService()
    return _control_bot_service
