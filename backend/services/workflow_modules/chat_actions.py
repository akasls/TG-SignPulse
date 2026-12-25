"""Workflow chat action steps mixin (batch join, start_bot, leave, manage, rule-based cleanup)."""

from __future__ import annotations

import asyncio
import inspect
import random
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

from backend.utils.telegram_links import (
    extract_join_targets_from_message,
    parse_bot_url,
    parse_delay_seconds,
    parse_join_target,
    parse_join_targets_text,
)


def _apply_shuffle_and_cap(
    items: List[Any],
    step: Dict[str, Any],
    log_fn: Callable[[str], None],
    label: str,
) -> List[Any]:
    out = list(items)
    if bool(step.get("shuffle_targets", False)) and len(out) > 1:
        random.shuffle(out)
        log_fn(f"{label}：已随机打乱 {len(out)} 个目标顺序（防关联）")
    try:
        max_per = max(0, min(200, int(step.get("max_per_run", 0) or 0)))
    except (TypeError, ValueError):
        max_per = 0
    if max_per > 0 and len(out) > max_per:
        log_fn(f"{label}：已按单次上限截取前 {max_per}/{len(out)} 个目标")
        out = out[:max_per]
    return out


def _to_naive_utc(dt: Any) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    return None


def _classify_dialog_chat(chat: Any) -> str:
    if bool(getattr(chat, "is_deleted", False)) or bool(getattr(chat, "is_deactivated", False)):
        return "deleted"
    type_str = str(getattr(chat, "type", "") or "").lower()
    if "bot" in type_str:
        return "bot"
    if "channel" in type_str:
        return "channel"
    if "group" in type_str:
        return "group"
    if "private" in type_str:
        has_identity = any(
            str(getattr(chat, attr, "") or "").strip()
            for attr in ("first_name", "last_name", "title", "username")
        )
        return "private" if has_identity else "deleted"
    return "other"


class WorkflowChatActionsMixin:
    """Reusable Telegram bulk chat operation step handlers mixed into WorkflowExecutorMixin."""

    async def _execute_start_bot(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
        *,
        render_tpl: Callable[[str, Dict[str, Any]], str],
        summarize_msg: Callable[[Any], str],
    ) -> None:
        raw_targets = render_tpl(
            str(step.get("targets") or step.get("bot_url") or ""), ctx.get("trigger_vars") or {}
        ).strip()
        bot_items = [x.strip() for x in re.split(r"[\r\n,，]+", raw_targets) if x.strip()]
        if not bot_items:
            raise ValueError("「批量启动 Bot」节点未配置任何机器人链接或 @用户名")

        bot_items = _apply_shuffle_and_cap(bot_items, step, log_fn, "批量启动 Bot")
        ignore_errors = bool(step.get("ignore_errors", True))
        wait_reply = float(step.get("wait_reply_seconds", 2) or 0)
        auto_mute = bool(step.get("auto_mute", False))
        auto_archive = bool(step.get("auto_archive", False))
        started_ok = 0

        for idx, raw_item in enumerate(bot_items):
            try:
                parsed = parse_bot_url(raw_item)
                chat = await self._call_tg_with_flood_retry(
                    lambda p=parsed: client.get_chat(p.peer),
                    log_fn,
                    f"获取机器人 {parsed.display}",
                )
                chat_id = getattr(chat, "id", parsed.peer)
                username = getattr(chat, "username", None) or parsed.username
                title = getattr(chat, "first_name", None) or getattr(chat, "title", None) or parsed.display

                ctx["current_chat_id"] = chat_id
                ctx["current_bot_username"] = username
                ctx["current_start_param"] = parsed.start_param
                log_fn(f"已定位机器人: {title} ({parsed.display}, ID={chat_id})")

                sent = await self._send_start_command(
                    client, chat_id, username, parsed.start_param, log_fn
                )
                if sent is not None:
                    ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                    ctx["last_sent_chat_id"] = chat_id

                if wait_reply > 0:
                    await asyncio.sleep(wait_reply)
                    try:
                        recent = await self._fetch_recent_messages(client, chat_id, limit=3)
                        for msg in recent:
                            from_user = getattr(msg, "from_user", None)
                            if not getattr(from_user, "is_self", False):
                                summary = summarize_msg(msg)
                                if summary:
                                    log_fn(f"机器人回复: {summary}")
                                break
                    except Exception:
                        pass

                if auto_mute or auto_archive:
                    from backend.services.ephemeral_joins import mute_and_archive_chat

                    await mute_and_archive_chat(
                        client, chat_id, log_fn, mute=auto_mute, archive=auto_archive
                    )
                started_ok += 1
            except Exception as exc:
                log_fn(f"启动机器人 {raw_item} 失败: {exc}")
                if not ignore_errors:
                    raise
            if idx < len(bot_items) - 1:
                gap = parse_delay_seconds(step.get("join_interval", "1-3"), default=1.5)
                if gap > 0:
                    await asyncio.sleep(gap)

        log_fn(f"批量启动 Bot 完成 ({started_ok}/{len(bot_items)})")

    async def _execute_leave_chat(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
        *,
        render_tpl: Callable[[str, Dict[str, Any]], str],
    ) -> None:
        from backend.services.ephemeral_joins import _ALREADY_LEFT_MARKERS

        raw_targets = render_tpl(
            str(step.get("targets") or ""), ctx.get("trigger_vars") or {}
        ).strip()
        items = [x.strip() for x in re.split(r"[\r\n,，]+", raw_targets) if x.strip()]
        if not items:
            fallback = ctx.get("current_chat_id")
            if fallback is None:
                raise ValueError("「退群/取消订阅」未填写目标，且当前无默认目标会话")
            items = [str(fallback)]

        items = _apply_shuffle_and_cap(items, step, log_fn, "退群/取消订阅")
        delete_history = bool(step.get("delete_history", False))
        ignore_errors = bool(step.get("ignore_errors", True))
        left_ok = 0

        def _parse_chat_peer(raw_val: str) -> tuple[Any, str]:
            cleaned = raw_val.strip()
            if re.fullmatch(r"-?\d+", cleaned):
                return int(cleaned), cleaned
            jt = parse_join_target(cleaned, skip_bot_links=False)
            if jt is not None and not jt.is_invite:
                return jt.target, jt.display
            parsed = parse_bot_url(cleaned)
            return parsed.peer, parsed.display

        for idx, raw_item in enumerate(items):
            try:
                peer, display = _parse_chat_peer(raw_item)
                await self._call_tg_with_flood_retry(
                    lambda p=peer: client.leave_chat(p, delete=delete_history),
                    log_fn,
                    f"退出 {display}",
                )
                log_fn(f"已退出会话 {display}" + ("（并删除历史）" if delete_history else ""))
                left_ok += 1
            except Exception as exc:
                err_up = str(exc).upper()
                if any(mk in err_up for mk in _ALREADY_LEFT_MARKERS):
                    log_fn(f"已不在会话 {raw_item} 中，跳过")
                    left_ok += 1
                else:
                    log_fn(f"退出 {raw_item} 失败: {exc}")
                    if not ignore_errors:
                        raise
            if idx < len(items) - 1:
                gap = parse_delay_seconds(step.get("interval", "1-3"), default=1.5)
                if gap > 0:
                    await asyncio.sleep(gap)

        log_fn(f"退群/取消订阅处理完成 ({left_ok}/{len(items)})")

    async def _execute_manage_chat(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
        *,
        render_tpl: Callable[[str, Dict[str, Any]], str],
    ) -> None:
        from backend.services.ephemeral_joins import _ALREADY_LEFT_MARKERS, mute_and_archive_chat

        raw_targets = render_tpl(
            str(step.get("targets") or ""), ctx.get("trigger_vars") or {}
        ).strip()
        items = [x.strip() for x in re.split(r"[\r\n,，]+", raw_targets) if x.strip()]
        if not items:
            fallback = ctx.get("current_chat_id")
            if fallback is None:
                raise ValueError("「删除/拉黑会话」未填写目标，且当前无默认目标会话")
            items = [str(fallback)]

        items = _apply_shuffle_and_cap(items, step, log_fn, "删除/拉黑会话")
        action = str(step.get("action") or "delete_and_block").strip().lower()
        revoke = bool(step.get("revoke", False))
        ignore_errors = bool(step.get("ignore_errors", True))
        done_ok = 0

        def _parse_manage_peer(raw_val: str) -> tuple[Any, str]:
            cleaned = raw_val.strip()
            if re.fullmatch(r"-?\d+", cleaned):
                return int(cleaned), cleaned
            jt = parse_join_target(cleaned, skip_bot_links=False)
            if jt is not None and not jt.is_invite:
                return jt.target, jt.display
            try:
                parsed = parse_bot_url(cleaned)
                return parsed.peer, parsed.display
            except Exception:
                bare = cleaned.lstrip("@")
                return bare, f"@{bare}" if bare else cleaned

        for idx, raw_item in enumerate(items):
            try:
                peer, display = _parse_manage_peer(raw_item)
                if action == "delete_and_block":
                    chat_id = peer
                    chat_type_str = ""
                    try:
                        chat_obj = await self._call_tg_with_flood_retry(
                            lambda p=peer: client.get_chat(p),
                            log_fn,
                            f"识别会话类型 {display}",
                        )
                        chat_id = getattr(chat_obj, "id", peer)
                        chat_type_str = str(getattr(chat_obj, "type", "") or "").lower()
                    except Exception:
                        pass
                    if "group" in chat_type_str or "channel" in chat_type_str:
                        try:
                            await self._call_tg_with_flood_retry(
                                lambda cid=chat_id: client.leave_chat(cid, delete=True),
                                log_fn,
                                f"退群并删除 {display}",
                            )
                            log_fn(f"检测到群/频道，已退出并删除 {display}")
                        except Exception as exc:
                            if any(mk in str(exc).upper() for mk in _ALREADY_LEFT_MARKERS):
                                log_fn(f"已不在会话 {display} 中，跳过")
                            else:
                                raise
                    else:
                        await self._call_tg_with_flood_retry(
                            lambda cid=chat_id: client.block_user(cid),
                            log_fn,
                            f"拉黑/停用 {display}",
                        )
                        await self._call_tg_with_flood_retry(
                            lambda cid=chat_id: client.delete_chat_history(cid, revoke=revoke, just_clear=False),
                            log_fn,
                            f"删除对话 {display}",
                        )
                        log_fn(f"已拉黑并删除对话 {display}")
                elif action == "block_only":
                    await self._call_tg_with_flood_retry(
                        lambda p=peer: client.block_user(p),
                        log_fn,
                        f"拉黑 {display}",
                    )
                    log_fn(f"已拉黑/停用 {display}")
                elif action == "unblock":
                    await self._call_tg_with_flood_retry(
                        lambda p=peer: client.unblock_user(p),
                        log_fn,
                        f"解除拉黑 {display}",
                    )
                    log_fn(f"已解除拉黑 {display}")
                elif action == "delete_history":
                    await self._call_tg_with_flood_retry(
                        lambda p=peer: client.delete_chat_history(p, revoke=revoke, just_clear=False),
                        log_fn,
                        f"删除对话历史 {display}",
                    )
                    log_fn(f"已删除对话历史 {display}")
                elif action == "mute_archive":
                    await mute_and_archive_chat(client, peer, log_fn, mute=True, archive=True)
                elif action == "unarchive":
                    await self._call_tg_with_flood_retry(
                        lambda p=peer: client.unarchive_chats(p),
                        log_fn,
                        f"取消归档 {display}",
                    )
                    log_fn(f"已取消归档 {display}")
                done_ok += 1
            except Exception as exc:
                log_fn(f"处理会话 {raw_item} ({action}) 失败: {exc}")
                if not ignore_errors:
                    raise
            if idx < len(items) - 1:
                gap = parse_delay_seconds(step.get("interval", "1-3"), default=1.5)
                if gap > 0:
                    await asyncio.sleep(gap)

        log_fn(f"会话批量处理完成 ({done_ok}/{len(items)})")

    async def _execute_join_chat(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
    ) -> None:
        targets = parse_join_targets_text(step.get("targets", ""))
        auto_extract = bool(step.get("auto_extract_from_reply", False))
        bot_chat_id = None
        bot_username = None

        if auto_extract:
            bot_chat_id, bot_username = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            exclude = [bot_username] if bot_username else []
            recent = await self._fetch_recent_messages(client, bot_chat_id, limit=5)
            seen_keys = {t.dedupe_key for t in targets}
            for msg in recent:
                from_user = getattr(msg, "from_user", None)
                if getattr(from_user, "is_self", False):
                    continue
                for item in extract_join_targets_from_message(msg, exclude_usernames=exclude):
                    if item.dedupe_key not in seen_keys:
                        seen_keys.add(item.dedupe_key)
                        targets.append(item)

        if not targets:
            if auto_extract:
                log_fn("未在机器人最新回复中检测到需要加入的群组/频道，跳过")
                return
            raise ValueError("未解析到可加入的群组或频道")

        targets = _apply_shuffle_and_cap(targets, step, log_fn, "加群/订频道")
        ignore_errors = bool(step.get("ignore_errors", True))
        auto_verify = bool(step.get("auto_verify_group", True))
        verify_timeout = float(step.get("verify_timeout", 12) or 12)
        use_ai = bool(step.get("use_ai_verify", True))
        joined_count = 0
        for idx, target in enumerate(targets):
            try:
                join_status, joined_chat_id = await self._join_single_target(
                    client, target.target, target.display, log_fn
                )
                joined_count += 1
                if join_status == "joined" and joined_chat_id is not None:
                    auto_mute = bool(step.get("auto_mute", False))
                    auto_archive = bool(step.get("auto_archive", False))
                    keep_days = int(step.get("ephemeral_keep_days", 0) or 0)
                    muted_ok = False
                    archived_ok = False
                    if auto_mute or auto_archive:
                        from backend.services.ephemeral_joins import mute_and_archive_chat

                        muted_ok, archived_ok = await mute_and_archive_chat(
                            client, joined_chat_id, log_fn, mute=auto_mute, archive=auto_archive
                        )
                    if keep_days > 0:
                        from backend.services.ephemeral_joins import record_ephemeral_join

                        record_ephemeral_join(
                            account_name=str(ctx.get("account_name") or ""),
                            chat_id=joined_chat_id,
                            chat_title=target.display,
                            chat_username=str(getattr(target, "username", "") or ""),
                            workflow_id=str(ctx.get("workflow_id") or ""),
                            workflow_name=str(ctx.get("workflow_name") or ""),
                            keep_days=keep_days,
                            auto_muted=muted_ok,
                            auto_archived=archived_ok,
                        )
                await self._post_join_verify_if_needed(
                    client,
                    join_status,
                    joined_chat_id,
                    ctx,
                    auto_verify=auto_verify,
                    verify_timeout=verify_timeout,
                    use_ai=use_ai,
                    log_fn=log_fn,
                )
            except Exception as exc:
                log_fn(f"加入 {target.display} 失败: {exc}")
                if not ignore_errors:
                    raise
            if idx < len(targets) - 1:
                gap = parse_delay_seconds(step.get("join_interval", "1-3"), default=1.5)
                if gap > 0:
                    await asyncio.sleep(gap)
        log_fn(f"加入群组/频道处理完成 ({joined_count}/{len(targets)})")

        if bot_chat_id is not None:
            verify_btn = str(step.get("verify_button_text") or "").strip()
            verified_by_btn = False
            if verify_btn:
                log_fn(f"加群完成，尝试点击验证按钮「{verify_btn}」...")
                verified_by_btn = await self._click_button_in_chat(
                    client,
                    bot_chat_id,
                    verify_btn,
                    wait_timeout=8.0,
                    log_fn=log_fn,
                    ctx=ctx,
                )
            if not verified_by_btn and step.get("resend_start_after_join"):
                log_fn("加群完成，重新发送 /start 刷新机器人状态...")
                sent = await self._send_start_command(
                    client,
                    bot_chat_id,
                    bot_username,
                    ctx.get("current_start_param"),
                    log_fn,
                )
                if sent is not None:
                    ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                await asyncio.sleep(1.5)

    async def _execute_cleanup_dialogs(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
    ) -> None:
        from backend.services.ephemeral_joins import _ALREADY_LEFT_MARKERS, mute_and_archive_chat

        raw_types = step.get("chat_types") or ["group", "channel"]
        allowed_types = {str(t).strip().lower() for t in raw_types if str(t).strip()}
        if not allowed_types:
            allowed_types = {"group", "channel"}

        action = str(step.get("action") or "leave").strip().lower()
        if action not in ("leave", "delete_and_block", "mute_archive"):
            action = "leave"
        include_kws = [
            k.strip().lower()
            for k in re.split(r"[\r\n,，]+", str(step.get("include_keywords") or ""))
            if k.strip()
        ]
        exclude_kws = [
            k.strip().lower()
            for k in re.split(r"[\r\n,，]+", str(step.get("exclude_keywords") or ""))
            if k.strip()
        ]
        inactive_days = max(0, min(3650, int(step.get("inactive_days", 0) or 0)))
        only_archived = bool(step.get("only_archived", False))
        exclude_pinned = bool(step.get("exclude_pinned", True))
        max_count = max(1, min(200, int(step.get("max_count", 20) or 20)))
        scan_limit = max(20, min(500, int(step.get("scan_limit", 200) or 200)))
        dry_run = bool(step.get("dry_run", True))
        ignore_errors = bool(step.get("ignore_errors", True))

        kwargs: Dict[str, Any] = {"limit": scan_limit}
        try:
            sig = inspect.signature(client.get_dialogs)
            params = sig.parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if exclude_pinned and ("exclude_pinned" in params or has_varkw):
                kwargs["exclude_pinned"] = True
            if only_archived and ("from_archive" in params or has_varkw):
                kwargs["from_archive"] = True
        except (TypeError, ValueError):
            pass

        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        scanned = 0
        matched: List[Dict[str, Any]] = []

        async for dialog in client.get_dialogs(**kwargs):
            scanned += 1
            if exclude_pinned and bool(getattr(dialog, "is_pinned", False)):
                continue
            if only_archived and int(getattr(dialog, "folder_id", 0) or 0) != 1:
                continue
            chat = getattr(dialog, "chat", None)
            if chat is None:
                continue
            kind = _classify_dialog_chat(chat)
            if kind not in allowed_types:
                continue
            chat_id = getattr(chat, "id", None)
            if chat_id is None:
                continue
            title = (
                str(getattr(chat, "title", "") or "").strip()
                or " ".join(
                    p for p in (str(getattr(chat, "first_name", "") or "").strip(), str(getattr(chat, "last_name", "") or "").strip()) if p
                )
                or str(getattr(chat, "username", "") or "").strip()
                or ("Deleted Account" if kind == "deleted" else str(chat_id))
            )
            username = str(getattr(chat, "username", "") or "").strip()
            hay = f"{title} {username} {chat_id}".lower()
            if include_kws and not any(kw in hay for kw in include_kws):
                continue
            if exclude_kws and any(kw in hay for kw in exclude_kws):
                continue
            if inactive_days > 0:
                top_msg = getattr(dialog, "top_message", None)
                msg_dt = _to_naive_utc(getattr(top_msg, "date", None))
                if msg_dt is not None:
                    age_days = (now_utc - msg_dt).total_seconds() / 86400.0
                    if age_days < inactive_days:
                        continue
            matched.append(
                {
                    "chat_id": chat_id,
                    "title": title,
                    "username": username,
                    "kind": kind,
                }
            )
            if len(matched) >= max_count:
                break

        if dry_run:
            summary = f"[预览模式] 扫描 {scanned} 个会话，命中 {len(matched)} 个（未执行实际操作）"
            log_fn(summary)
            for item in matched[:20]:
                log_fn(f"  • {item['title']} ({item['chat_id']}, {item['kind']})")
            tv = ctx.setdefault("trigger_vars", {})
            tv["last_reply"] = summary
            return

        if not matched:
            summary = f"扫描 {scanned} 个会话，无匹配待清理项"
            log_fn(summary)
            ctx.setdefault("trigger_vars", {})["last_reply"] = summary
            return

        ok_count = 0
        for idx, item in enumerate(matched):
            cid = item["chat_id"]
            kind = item["kind"]
            disp = f"{item['title']} ({cid})"
            try:
                if action == "mute_archive":
                    await mute_and_archive_chat(client, cid, log_fn, mute=True, archive=True)
                elif action == "delete_and_block":
                    if kind in ("group", "channel"):
                        try:
                            await self._call_tg_with_flood_retry(
                                lambda c=cid: client.leave_chat(c, delete=True),
                                log_fn,
                                f"退群并删除 {disp}",
                            )
                        except Exception as exc:
                            if not any(mk in str(exc).upper() for mk in _ALREADY_LEFT_MARKERS):
                                raise
                    else:
                        try:
                            await self._call_tg_with_flood_retry(
                                lambda c=cid: client.block_user(c),
                                log_fn,
                                f"拉黑 {disp}",
                            )
                        except Exception as exc:
                            if kind != "deleted":
                                raise
                            log_fn(f"已注销账号拉黑跳过 {disp}: {exc}")
                        await self._call_tg_with_flood_retry(
                            lambda c=cid: client.delete_chat_history(c, revoke=False, just_clear=False),
                            log_fn,
                            f"删除对话 {disp}",
                        )
                else:  # leave
                    if kind in ("group", "channel"):
                        try:
                            await self._call_tg_with_flood_retry(
                                lambda c=cid: client.leave_chat(c, delete=False),
                                log_fn,
                                f"退出 {disp}",
                            )
                        except Exception as exc:
                            if not any(mk in str(exc).upper() for mk in _ALREADY_LEFT_MARKERS):
                                raise
                    else:
                        await self._call_tg_with_flood_retry(
                            lambda c=cid: client.delete_chat_history(c, revoke=False, just_clear=False),
                            log_fn,
                            f"删除对话 {disp}",
                        )
                log_fn(f"已清理会话 ({action}): {disp}")
                ok_count += 1
            except Exception as exc:
                log_fn(f"清理会话 {disp} 失败: {exc}")
                if not ignore_errors:
                    raise
            if idx < len(matched) - 1:
                gap = parse_delay_seconds(step.get("interval", "1-3"), default=1.5)
                if gap > 0:
                    await asyncio.sleep(gap)

        summary = f"扫描清理完成 ({ok_count}/{len(matched)})"
        log_fn(summary)
        ctx.setdefault("trigger_vars", {})["last_reply"] = summary
