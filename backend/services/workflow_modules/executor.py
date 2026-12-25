"""Workflow step execution engine mixin (Telegram actions, HTTP, Mini App verify, branching)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence

from backend.services.workflow_modules.resilience import (
    compute_retry_backoff_seconds,
    extract_flood_wait_seconds,
    has_explicit_branches,
    is_fatal_auth_error,
    resolve_condition_branch_target,
    resolve_next_cursor,
)
from backend.utils.account_locks import get_account_lock
from backend.utils.telegram_links import (
    button_text_matches,
    extract_bot_start_links_from_message,
    extract_join_targets_from_message,
    extract_webapp_buttons_from_message,
    find_direct_verify_button,
    find_post_verify_confirm_button,
    is_verification_message,
    message_mentions_user,
    parse_bot_url,
    parse_delay_seconds,
    parse_join_targets_text,
    solve_simple_math_expression,
)
from backend.utils.tg_session import (
    get_account_vars,
    get_global_semaphore,
    set_account_status,
    update_account_var,
)
from backend.utils.time import utc_now_iso
from backend.utils.url_safety import (
    extract_json_path,
    is_safe_outbound_url,
    parse_set_cookie_pairs,
    safe_fetch_bounded,
    sanitize_var_name,
)

logger = logging.getLogger("backend.workflows")


def _resolve_timeout_seconds(env_name: str, default: float, *, minimum: float = 10.0) -> float:
    raw = str(os.getenv(env_name) or "").strip()
    if raw:
        try:
            return max(minimum, float(raw))
        except ValueError:
            pass
    return default


def _resolve_step_hard_timeout(step: Dict[str, Any]) -> float:
    base = _resolve_timeout_seconds("WORKFLOW_STEP_TIMEOUT_SECONDS", 120.0, minimum=15.0)
    hint = 0.0
    for key in ("wait_timeout", "wait_reply_seconds", "timeout", "timeout_seconds"):
        try:
            hint = max(hint, float(step.get(key) or 0))
        except (TypeError, ValueError):
            pass
    if step.get("type") == "open_webapp" and step.get("captcha_auto_solve"):
        hint = max(hint, 110.0)
    elif step.get("type") == "smart_checkin" and step.get("auto_verify", True):
        hint = max(hint, 120.0)
    return max(base, hint + 45.0)


def _extract_tg_webapp_init_data(signed_url: str) -> str:
    """Extract tgWebAppData (initData) from a signed Telegram RequestWebView URL fragment or query."""
    from urllib.parse import parse_qs, urlsplit

    raw = str(signed_url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        for source in (parts.fragment, parts.query):
            if not source:
                continue
            qs = parse_qs(source, keep_blank_values=False)
            vals = qs.get("tgWebAppData")
            if vals and vals[0]:
                return str(vals[0]).strip()
    except Exception:
        return ""
    return ""


def _format_step_elapsed(elapsed_sec: float) -> str:
    ms = int(max(0.0, elapsed_sec) * 1000)
    if ms < 1000:
        return f"{ms}ms"
    return f"{elapsed_sec:.2f}s" if elapsed_sec < 10 else f"{elapsed_sec:.1f}s"


_NUMERIC_TOKEN_RE = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")


def _parse_numeric_value(raw: Any) -> Optional[float]:
    text = str(raw if raw is not None else "").strip()
    if not text:
        return None
    m = _NUMERIC_TOKEN_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _format_numeric_value(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.4f}".rstrip("0").rstrip(".")


def _wf_helpers():
    from backend.services.workflows import (
        _ANTI_BOT_CAPTCHA_MARKERS,
        _render_wf_template,
        _split_lines_or_commas,
        _summarize_message,
        normalize_target_bots,
    )

    return (
        _ANTI_BOT_CAPTCHA_MARKERS,
        _render_wf_template,
        _split_lines_or_commas,
        _summarize_message,
        normalize_target_bots,
    )


class WorkflowExecutorMixin:
    """Mixin implementing per-account workflow execution, step actions, and branch routing."""

    async def _execute_for_account(
        self,
        *,
        account_name: str,
        workflow: Optional[Dict[str, Any]] = None,
        steps: List[Dict[str, Any]],
        log_fn: Callable[[str], None],
        extra_vars: Optional[Dict[str, str]] = None,
        step_callback: Optional[Callable[[str, str], None]] = None,
        _call_stack: Optional[List[str]] = None,
        _reuse_client: Any = None,
        _shared_run_state: Optional[Dict[str, Any]] = None,
    ) -> tuple[bool, str, int, str]:
        (
            _ANTI_BOT_CAPTCHA_MARKERS,
            _render_wf_template,
            _split_lines_or_commas,
            _summarize_message,
            normalize_target_bots,
        ) = _wf_helpers()
        completed = 0
        if _reuse_client is not None:
            client = _reuse_client
        else:
            try:
                from backend.services.anti_ban import check_and_consume_daily_budget
                from backend.services.config import get_config_service

                budget = int(get_config_service().get_global_settings().get("daily_account_action_budget") or 0)
                if budget > 0:
                    allowed, cur_cnt = check_and_consume_daily_budget(account_name, budget)
                    if not allowed:
                        msg = f"账号 {account_name} 已达今日动作配额上限 ({cur_cnt}/{budget})，防风控自动跳过"
                        log_fn(msg)
                        return False, msg, 0, ""
            except Exception:
                pass
            try:
                client = self._build_client(account_name)
            except Exception as exc:
                return False, str(exc), 0, ""

        account_lock = get_account_lock(account_name)
        ctx: Dict[str, Any] = {
            "current_chat_id": None,
            "current_bot_username": None,
            "current_start_param": None,
            "last_joined_chat_id": None,
            "last_sent_msg_id": 0,
            "last_callback_answer": "",
            "extracted_values": [],
            "me": None,
            "account_name": account_name,
            "workflow_id": str((workflow or {}).get("id") or ""),
            "workflow_name": str((workflow or {}).get("name") or ""),
            "workflow": workflow or {},
            "call_stack": list(_call_stack) if _call_stack else ([str((workflow or {}).get("id") or "")] if (workflow or {}).get("id") else []),
            "_shared_run_state": _shared_run_state,
        }

        try:
            timeout_override = getattr(self, "_account_timeout_seconds", None)
            if timeout_override is not None:
                account_timeout = max(0.05, float(timeout_override))
            else:
                account_timeout = _resolve_timeout_seconds("WORKFLOW_ACCOUNT_TIMEOUT_SECONDS", 300.0, minimum=30.0)
            lock_override = getattr(self, "_account_lock_timeout_seconds", None)
            if lock_override is not None:
                lock_wait_timeout = max(0.05, float(lock_override))
            else:
                lock_wait_timeout = _resolve_timeout_seconds(
                    "WORKFLOW_ACCOUNT_LOCK_TIMEOUT_SECONDS", 180.0, minimum=5.0
                )

            lock_acquired = False
            if _reuse_client is None:
                lock_wait_t0: Optional[float] = None
                if account_lock.locked():
                    lock_wait_t0 = time.monotonic()
                    log_fn(
                        f"账号 {account_name} 正在执行其他任务，排队等待账号锁释放（上限 {lock_wait_timeout:g}s）..."
                    )
                try:
                    async with asyncio.timeout(lock_wait_timeout):
                        await account_lock.acquire()
                    lock_acquired = True
                except TimeoutError:
                    msg = f"等待账号 {account_name} 执行锁超时（超过 {lock_wait_timeout:g}s），已跳过以防并发阻塞"
                    log_fn(msg)
                    return False, msg, completed, ""

                if lock_wait_t0 is not None:
                    waited = time.monotonic() - lock_wait_t0
                    if waited >= 0.05:
                        log_fn(f"账号 {account_name} 已获取执行锁（等待 {_format_step_elapsed(waited)}），继续执行")

            try:
                async with contextlib.AsyncExitStack() as _exec_stack:
                    if _reuse_client is None:
                        await _exec_stack.enter_async_context(get_global_semaphore())
                    await _exec_stack.enter_async_context(asyncio.timeout(account_timeout))
                    if _reuse_client is None and client is not None:
                        await _exec_stack.enter_async_context(client)
                    if True:
                        try:
                            if client is not None and hasattr(client, "get_me"):
                                ctx["me"] = await client.get_me()
                        except Exception:
                            ctx["me"] = None

                        # Resolve single or multi-target list configured on Trigger node
                        wf_targets = normalize_target_bots(
                            (workflow or {}).get("target_bots"),
                            (workflow or {}).get("target_bot"),
                            validate=False,
                        )
                        target_slots: List[str] = wf_targets if wf_targets else [""]
                        is_multi_target = len(target_slots) > 1
                        continue_on_target_error = bool((workflow or {}).get("continue_on_target_error", True))
                        target_interval = str((workflow or {}).get("target_interval") or "2-5")
                        all_extracted: List[str] = []
                        target_errors: List[str] = []
                        targets_ok = 0

                        for t_idx, target_bot in enumerate(target_slots, start=1):
                            ctx["current_chat_id"] = None
                            ctx["current_bot_username"] = None
                            ctx["current_start_param"] = None
                            ctx["last_joined_chat_id"] = None
                            ctx["last_sent_msg_id"] = 0
                            ctx["last_callback_answer"] = ""
                            ctx["started_chats"] = set()
                            ctx["extracted_values"] = []
                            ctx["stop_early"] = False
                            now_local = datetime.now()
                            target_label = target_bot or "默认目标"
                            ctx["trigger_vars"] = {
                                "account": account_name,
                                "workflow": str((workflow or {}).get("name") or ""),
                                "target": target_label,
                                "date": now_local.strftime("%Y-%m-%d"),
                                "time": now_local.strftime("%H:%M:%S"),
                                "last_reply": "",
                                "text": "",
                                "extracted": "",
                                "keyword": "",
                                "group1": "",
                                "chat_title": target_label,
                                "sender": "",
                                "url": "",
                            }
                            try:
                                for vk, vv in get_account_vars(account_name).items():
                                    ctx["trigger_vars"][f"var.{vk}"] = vv
                            except Exception:
                                pass
                            try:
                                from backend.services.config import get_config_service

                                for gk, gv in get_config_service().get_global_vars().items():
                                    ctx["trigger_vars"][f"global.{gk}"] = gv
                            except Exception:
                                pass
                            if isinstance(extra_vars, dict):
                                for ek, ev in extra_vars.items():
                                    ctx["trigger_vars"][str(ek)] = str(ev)
                            if is_multi_target:
                                log_fn(f"── 目标 [{t_idx}/{len(target_slots)}] {target_label} ──")
                            try:
                                if target_bot and client is not None:
                                    if target_bot.lower() == "me":
                                        ctx["current_chat_id"] = "me"
                                        log_fn("已定位目标会话: 收藏夹 (me)")
                                    else:
                                        parsed = parse_bot_url(target_bot)
                                        chat = await self._call_tg_with_flood_retry(
                                            lambda p=parsed: client.get_chat(p.peer),
                                            log_fn,
                                            f"定位目标对象 {parsed.display}",
                                        )
                                        chat_id = getattr(chat, "id", parsed.peer)
                                        username = getattr(chat, "username", None) or parsed.username
                                        title = getattr(chat, "first_name", None) or getattr(chat, "title", None) or parsed.display
                                        ctx["current_chat_id"] = chat_id
                                        ctx["current_bot_username"] = username
                                        ctx["current_start_param"] = parsed.start_param
                                        log_fn(f"已定位目标会话: {title} ({parsed.display}, ID={chat_id})")
                                        if bool((workflow or {}).get("auto_start_target", False)):
                                            ctx.setdefault("started_chats", set()).add(chat_id)
                                            sent = await self._send_start_command(
                                                client, chat_id, username, parsed.start_param, log_fn
                                            )
                                            if sent is not None:
                                                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                                            await asyncio.sleep(2.0)

                                snipe_raw = str((ctx.get("trigger_vars") or {}).get("_snipe_target_ts") or "").strip()
                                if snipe_raw and t_idx == 1:
                                    try:
                                        wait_snipe = float(snipe_raw) - time.time()
                                        if 0.05 < wait_snipe <= 15.0:
                                            log_fn(f"精准卡点预热完成，倒计时 {wait_snipe:.2f}s 准点发射...")
                                            await asyncio.sleep(wait_snipe)
                                            log_fn("精准卡点预热完成，准点发射 ✓")
                                    except (TypeError, ValueError):
                                        pass

                                step_index_by_id = {
                                    str(s.get("id") or ""): i for i, s in enumerate(steps) if s.get("id")
                                }
                                wf_edges = list((workflow or {}).get("edges") or [])
                                cursor: Optional[int] = 0
                                exec_guard = 0
                                loop_extra = sum(
                                    max(1, min(20, int(s.get("max_iterations") or 3))) * max(1, len(steps))
                                    for s in steps
                                    if s.get("type") == "loop"
                                )
                                max_execs = min(300, max(len(steps) * 2 + 4, 20) + loop_extra)
                                while cursor is not None and 0 <= cursor < len(steps):
                                    if exec_guard >= max_execs:
                                        raise RuntimeError(
                                            f"工作流执行步数超过安全上限 ({max_execs})，可能存在循环分支，已中止"
                                        )
                                    exec_guard += 1
                                    step = steps[cursor]
                                    step_id = str(step.get("id") or "")
                                    idx = cursor + 1
                                    ctx["next_step_id"] = None
                                    if step_callback and step_id:
                                        try:
                                            step_callback("running", step_id)
                                        except Exception:
                                            pass
                                    log_fn(f"节点 {idx}/{len(steps)}: {self._step_label(step)}")
                                    max_retries = max(0, min(int(step.get("retry_count", 0) or 0), 3))
                                    on_error = str(step.get("on_error") or "stop").strip().lower()
                                    step_timeout = _resolve_step_hard_timeout(step)
                                    step_succeeded = False
                                    last_step_exc: Optional[Exception] = None
                                    step_t0 = time.monotonic()
                                    flood_waited = False
                                    max_flood_wait = float(getattr(self, "_max_flood_wait_seconds", 30.0))
                                    attempt = 0
                                    while attempt <= max_retries:
                                        try:
                                            await asyncio.wait_for(
                                                self._execute_step(client, step, ctx, log_fn),
                                                timeout=step_timeout,
                                            )
                                            step_succeeded = True
                                            break
                                        except asyncio.CancelledError:
                                            raise
                                        except asyncio.TimeoutError:
                                            last_step_exc = RuntimeError(
                                                f"节点执行超时 ({int(step_timeout)}s)"
                                            )
                                            if attempt < max_retries:
                                                cfg_delay = float(step.get("retry_delay", 0) or 0)
                                                backoff = min(60.0, cfg_delay) if cfg_delay > 0 else compute_retry_backoff_seconds(attempt)
                                                log_fn(
                                                    f"节点执行超时，将在 {backoff:g}s 后进行第 {attempt + 1}/{max_retries} 次重试..."
                                                )
                                                await asyncio.sleep(backoff)
                                                attempt += 1
                                            else:
                                                break
                                        except Exception as step_exc:
                                            last_step_exc = step_exc
                                            if is_fatal_auth_error(step_exc):
                                                break
                                            flood_sec = extract_flood_wait_seconds(step_exc)
                                            if flood_sec is not None:
                                                if not flood_waited and flood_sec <= max_flood_wait:
                                                    flood_waited = True
                                                    sleep_sec = float(
                                                        getattr(self, "_flood_wait_sleep_override", flood_sec + 1.0)
                                                    )
                                                    log_fn(
                                                        f"触发 Telegram 限流（FloodWait {flood_sec}s），自动避让 {sleep_sec:g}s 后重试..."
                                                    )
                                                    await asyncio.sleep(sleep_sec)
                                                    continue
                                                last_step_exc = RuntimeError(
                                                    f"触发 Telegram 限流（需等待 {flood_sec} 秒），已安全跳过防止风控"
                                                )
                                                break
                                            if attempt < max_retries:
                                                cfg_delay = float(step.get("retry_delay", 0) or 0)
                                                backoff = min(60.0, cfg_delay) if cfg_delay > 0 else compute_retry_backoff_seconds(attempt)
                                                log_fn(
                                                    f"节点执行失败（{step_exc}），将在 {backoff:g}s 后进行第 {attempt + 1}/{max_retries} 次重试..."
                                                )
                                                await asyncio.sleep(backoff)
                                                attempt += 1
                                            else:
                                                break
                                    step_elapsed = time.monotonic() - step_t0
                                    if not step_succeeded:
                                        if on_error == "continue" and not is_fatal_auth_error(last_step_exc):
                                            log_fn(
                                                f"节点失败已按策略忽略并继续 ({_format_step_elapsed(step_elapsed)}): {last_step_exc}"
                                            )
                                        else:
                                            if step_callback and step_id:
                                                ctx["last_failed_step_id"] = step_id
                                                try:
                                                    step_callback("failed", step_id)
                                                except Exception:
                                                    pass
                                            raise last_step_exc or RuntimeError("节点执行失败")
                                    else:
                                        log_fn(f"✓ 节点 {idx} 完成 ({_format_step_elapsed(step_elapsed)})")
                                        if step_callback and step_id:
                                            try:
                                                step_callback("done", step_id)
                                            except Exception:
                                                pass
                                    if not is_multi_target:
                                        completed += 1
                                    if ctx.get("stop_early"):
                                        break
                                    after_delay = parse_delay_seconds(step.get("delay_after"), default=0.0)
                                    if after_delay > 0:
                                        log_fn(f"节点后等待 {after_delay:.1f} 秒...")
                                        await asyncio.sleep(after_delay)
                                    jump_id = ctx.pop("next_step_id", None)
                                    cursor = resolve_next_cursor(
                                        step, cursor, steps, step_index_by_id, wf_edges, jump_id
                                    )

                                targets_ok += 1
                                if is_multi_target:
                                    completed = len(steps)
                                    for ev in ctx.get("extracted_values") or []:
                                        all_extracted.append(f"{target_label}: {ev}")
                                else:
                                    all_extracted.extend(ctx.get("extracted_values") or [])
                            except asyncio.CancelledError:
                                raise
                            except Exception as target_exc:
                                if is_fatal_auth_error(target_exc):
                                    err_str = str(target_exc) or type(target_exc).__name__
                                    log_fn(f"检测到账号登录态失效（{err_str}），已触发熔断并跳过剩余目标以防风控")
                                    try:
                                        set_account_status(
                                            account_name,
                                            status="invalid",
                                            message=err_str[:180],
                                            needs_relogin=True,
                                        )
                                    except Exception:
                                        pass
                                    raise
                                if not is_multi_target:
                                    raise
                                err_str = str(target_exc) or type(target_exc).__name__
                                target_errors.append(f"{target_label} ({err_str})")
                                log_fn(f"目标 {target_label} 执行失败: {err_str}")
                                for ev in ctx.get("extracted_values") or []:
                                    all_extracted.append(f"{target_label}: {ev}")
                                if not continue_on_target_error:
                                    raise

                            if is_multi_target and t_idx < len(target_slots):
                                gap = parse_delay_seconds(target_interval, default=2.0)
                                if gap > 0:
                                    log_fn(f"等待 {gap:.1f} 秒后切换下一个目标...")
                                    await asyncio.sleep(gap)

                        ctx["extracted_values"] = all_extracted
                        if is_multi_target and target_errors:
                            summary_err = f"{targets_ok}/{len(target_slots)} 目标成功，失败: {'; '.join(target_errors[:4])}"
                            return False, summary_err, completed, " | ".join(all_extracted)
            finally:
                if lock_acquired:
                    account_lock.release()
            extracted_summary = " | ".join(ctx.get("extracted_values") or [])
            if workflow and bool(workflow.get("auto_reschedule_cooldown", False)) and not ctx.get("cooldown_scheduled_at"):
                sample_cd = " ".join(
                    [
                        str((ctx.get("trigger_vars") or {}).get("last_reply") or ""),
                        str(ctx.get("last_callback_answer") or ""),
                        extracted_summary,
                    ]
                )
                try:
                    from backend.services.workflow_modules.cooldown import (
                        parse_cooldown_seconds,
                        schedule_dynamic_cooldown_run,
                    )

                    cd_secs = parse_cooldown_seconds(sample_cd)
                    if cd_secs and workflow.get("id"):
                        run_at = schedule_dynamic_cooldown_run(str(workflow["id"]), account_name, cd_secs)
                        if run_at:
                            ctx["cooldown_scheduled_at"] = run_at
                            log_fn(f"识别到动态冷却 {cd_secs}s，已自动预约下次运行: {run_at} ✓")
                except Exception:
                    pass
            return True, "", completed, extracted_summary
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            extracted_summary = " | ".join(ctx.get("extracted_values") or [])
            msg = f"单账号执行超时（超过 {int(account_timeout)}s 硬上限），已释放连接锁以防阻塞队列"
            log_fn(msg)
            return False, msg, completed, extracted_summary
        except Exception as exc:
            extracted_summary = " | ".join(ctx.get("extracted_values") or [])
            err_text = str(exc) or type(exc).__name__
            if workflow and bool(workflow.get("auto_reschedule_cooldown", False)) and not ctx.get("cooldown_scheduled_at"):
                try:
                    from backend.services.workflow_modules.cooldown import (
                        parse_cooldown_seconds,
                        schedule_dynamic_cooldown_run,
                    )

                    cd_secs = parse_cooldown_seconds(
                        f"{err_text} {(ctx.get('trigger_vars') or {}).get('last_reply', '')}"
                    )
                    if cd_secs and workflow.get("id"):
                        run_at = schedule_dynamic_cooldown_run(str(workflow["id"]), account_name, cd_secs)
                        if run_at:
                            ctx["cooldown_scheduled_at"] = run_at
                            log_fn(f"失败回复含冷却时间 {cd_secs}s，已自动预约下次运行: {run_at}")
                except Exception:
                    pass
            if workflow and workflow.get("id") and hasattr(self, "save_failure_snapshot"):
                try:
                    from backend.services.workflow_modules.self_heal import capture_failure_snapshot

                    snap = await capture_failure_snapshot(
                        self,
                        client,
                        ctx,
                        error_msg=err_text,
                        failed_step_id=ctx.get("last_failed_step_id"),
                    )
                    if snap is not None:
                        self.save_failure_snapshot(str(workflow["id"]), snap)
                except Exception:
                    pass
            return False, err_text, completed, extracted_summary

    @staticmethod
    def _step_label(step: Dict[str, Any]) -> str:
        t = step.get("type")
        if t == "start_bot":
            return f"打开机器人 ({step.get('bot_url', '')})"
        if t == "auto_join_required":
            return "自动加入机器人要求的群组/频道"
        if t == "join_chat":
            return "加入群组/频道"
        if t == "verify_group":
            return "智能过验证"
        if t == "send_message":
            text = str(step.get("text") or "")
            preview = text if len(text) <= 40 else text[:37] + "..."
            return f"发送消息「{preview}」"
        if t == "click_button":
            return f"点击按钮「{step.get('button_text', '')}」"
        if t == "open_webapp":
            lbl = step.get("button_text") or step.get("webapp_url") or "自动匹配"
            return f"打开小程序 ({lbl})"
        if t == "check_result":
            return "验证结果"
        if t == "condition":
            return f"条件判断（{step.get('keywords', '')[:20]}）"
        if t == "set_var":
            return f"设置变量 {{{step.get('var_name', '')}}}"
        if t == "run_workflow":
            return f"调用子工作流 ({step.get('target_workflow_id', '')})"
        if t == "switch_target":
            return f"切换目标 -> {step.get('target', '')}"
        if t == "forward_message":
            return f"转发消息 -> {step.get('target_chat', '')}"
        if t == "push_notify":
            return f"推送通知 ({step.get('channel', 'default')})"
        if t == "reply_message":
            text = str(step.get("text") or "")
            preview = text if len(text) <= 30 else text[:27] + "..."
            return f"快捷回复「{preview}」"
        if t == "ai_reply":
            return f"AI 智能处理 ({step.get('action', 'push')})"
        if t == "wait":
            return f"等待延迟 ({step.get('seconds', '2')}s)"
        if t == "react_message":
            return f"表情互动 ({step.get('emojis', '👍')})"
        if t == "vote_poll":
            opt_lbl = step.get("option_text") or f"#{step.get('option_index', 1)}"
            return f"自动投票 ({opt_lbl})"
        if t == "comment_post":
            return "频道评论跟评 (AI)" if step.get("use_ai") else f"频道评论跟评 ({str(step.get('text') or '')[:18]})"
        if t == "loop":
            return f"循环控制 (≤{step.get('max_iterations', 3)}次)"
        return str(t)

    async def _resolve_peer_or_me(
        self,
        client: Any,
        target: str,
        log_fn: Callable[[str], None],
    ) -> Any:
        cleaned = str(target or "").strip()
        if cleaned.lower() == "me":
            return "me"
        parsed = parse_bot_url(cleaned)
        chat = await self._call_tg_with_flood_retry(
            lambda: client.get_chat(parsed.peer),
            log_fn,
            f"解析目标会话 {parsed.display}",
        )
        return getattr(chat, "id", parsed.peer)

    async def execute_monitor_trigger(
        self,
        workflow_id: str,
        *,
        account_name: str,
        client: Any,
        message: Any,
        match_info: Dict[str, str],
    ) -> Dict[str, Any]:
        """Execute a monitor workflow's canvas nodes when an incoming message matches."""
        wf = self.get_workflow(workflow_id)
        if not wf or not wf.get("enabled", True):
            return {"ok": False, "error": "工作流不存在或已停用"}

        steps = self._order_steps_from_graph(wf)
        if not steps:
            return {"ok": False, "error": "工作流无启用节点"}

        chat = getattr(message, "chat", None)
        chat_id = getattr(chat, "id", None)
        chat_title = str(
            getattr(chat, "title", None)
            or getattr(chat, "first_name", None)
            or getattr(chat, "username", None)
            or chat_id
            or ""
        ).strip()
        from_user = getattr(message, "from_user", None)
        sender_name = ""
        if from_user is not None:
            first = str(getattr(from_user, "first_name", None) or "").strip()
            last = str(getattr(from_user, "last_name", None) or "").strip()
            sender_name = f"{first} {last}".strip() or (
                f"@{getattr(from_user, 'username', '')}"
                if getattr(from_user, "username", None)
                else str(getattr(from_user, "id", ""))
            )
        msg_text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
        msg_id = int(getattr(message, "id", 0) or 0)
        msg_url = str(getattr(message, "link", None) or "").strip()
        if not msg_url and chat is not None:
            uname = getattr(chat, "username", None)
            if uname and msg_id:
                msg_url = f"https://t.me/{uname}/{msg_id}"
            elif isinstance(chat_id, int) and str(chat_id).startswith("-100") and msg_id:
                msg_url = f"https://t.me/c/{str(chat_id)[4:]}/{msg_id}"

        trigger_vars: Dict[str, str] = {
            "text": msg_text,
            "keyword": str(match_info.get("keyword") or ""),
            "match": str(match_info.get("match") or ""),
            "group1": str(match_info.get("group1") or ""),
            "sender": sender_name or "unknown",
            "chat_title": chat_title or str(chat_id or ""),
            "chat_id": str(chat_id or ""),
            "url": msg_url,
            "account": account_name,
        }

        logs: List[str] = []
        started_at = utc_now_iso()
        run_id = uuid.uuid4().hex[:12]

        def _log(line: str) -> None:
            ts = time.strftime("%H:%M:%S")
            logs.append(f"[{ts}] [{account_name}] {line}")

        _log(
            f"监控命中关键词「{trigger_vars['keyword']}」| 来源: {trigger_vars['chat_title']} / {trigger_vars['sender']}"
        )

        ctx: Dict[str, Any] = {
            "current_chat_id": chat_id,
            "current_bot_username": getattr(chat, "username", None) if chat is not None else None,
            "current_start_param": None,
            "last_joined_chat_id": None,
            "last_sent_msg_id": msg_id,
            "last_callback_answer": "",
            "extracted_values": [],
            "trigger_message": message,
            "trigger_vars": trigger_vars,
            "me": None,
            "account_name": account_name,
            "workflow_id": str((wf or {}).get("id") or ""),
            "workflow_name": str((wf or {}).get("name") or ""),
            "workflow": wf or {},
        }
        try:
            for vk, vv in get_account_vars(account_name).items():
                trigger_vars.setdefault(f"var.{vk}", vv)
        except Exception:
            pass
        try:
            from backend.services.config import get_config_service

            for gk, gv in get_config_service().get_global_vars().items():
                trigger_vars.setdefault(f"global.{gk}", gv)
        except Exception:
            pass

        completed = 0
        ok = True
        err_msg = ""
        try:
            try:
                if hasattr(client, "get_me"):
                    ctx["me"] = await client.get_me()
            except Exception:
                ctx["me"] = None

            step_index_by_id = {
                str(s.get("id") or ""): i for i, s in enumerate(steps) if s.get("id")
            }
            wf_edges = list((wf or {}).get("edges") or [])
            cursor: Optional[int] = 0
            exec_guard = 0
            max_execs = max(len(steps) * 2 + 4, 20)
            while cursor is not None and 0 <= cursor < len(steps):
                if exec_guard >= max_execs:
                    raise RuntimeError(
                        f"监控工作流执行步数超过安全上限 ({max_execs})，可能存在循环分支，已中止"
                    )
                exec_guard += 1
                step = steps[cursor]
                idx = cursor + 1
                ctx["next_step_id"] = None
                _log(f"节点 {idx}/{len(steps)}: {self._step_label(step)}")
                max_retries = max(0, min(int(step.get("retry_count", 0) or 0), 3))
                on_error = str(step.get("on_error") or "stop").strip().lower()
                step_timeout = _resolve_step_hard_timeout(step)
                step_ok = False
                last_exc: Optional[Exception] = None
                step_t0 = time.monotonic()
                flood_waited = False
                max_flood_wait = float(getattr(self, "_max_flood_wait_seconds", 30.0))
                attempt = 0
                while attempt <= max_retries:
                    try:
                        await asyncio.wait_for(
                            self._execute_step(client, step, ctx, _log),
                            timeout=step_timeout,
                        )
                        step_ok = True
                        break
                    except asyncio.CancelledError:
                        raise
                    except asyncio.TimeoutError:
                        last_exc = RuntimeError(f"节点执行超时 ({int(step_timeout)}s)")
                        if attempt < max_retries:
                            cfg_delay = float(step.get("retry_delay", 0) or 0)
                            backoff = min(60.0, cfg_delay) if cfg_delay > 0 else compute_retry_backoff_seconds(attempt)
                            _log(f"节点执行超时，{backoff:g}s 后重试 ({attempt + 1}/{max_retries})...")
                            await asyncio.sleep(backoff)
                            attempt += 1
                        else:
                            break
                    except Exception as step_exc:
                        last_exc = step_exc
                        if is_fatal_auth_error(step_exc):
                            try:
                                set_account_status(
                                    account_name,
                                    status="invalid",
                                    message=f"会话已失效: {step_exc}",
                                    needs_relogin=True,
                                )
                            except Exception:
                                pass
                            break
                        flood_sec = extract_flood_wait_seconds(step_exc)
                        if flood_sec is not None:
                            if not flood_waited and flood_sec <= max_flood_wait:
                                flood_waited = True
                                sleep_sec = float(
                                    getattr(self, "_flood_wait_sleep_override", flood_sec + 1.0)
                                )
                                _log(
                                    f"触发 Telegram 限流（FloodWait {flood_sec}s），自动避让 {sleep_sec:g}s 后重试..."
                                )
                                await asyncio.sleep(sleep_sec)
                                continue
                            last_exc = RuntimeError(
                                f"触发 Telegram 限流（需等待 {flood_sec} 秒），已安全跳过防止风控"
                            )
                            break
                        if attempt < max_retries:
                            cfg_delay = float(step.get("retry_delay", 0) or 0)
                            backoff = min(60.0, cfg_delay) if cfg_delay > 0 else compute_retry_backoff_seconds(attempt)
                            _log(f"节点执行失败（{step_exc}），{backoff:g}s 后重试 ({attempt + 1}/{max_retries})...")
                            await asyncio.sleep(backoff)
                            attempt += 1
                        else:
                            break
                step_elapsed = time.monotonic() - step_t0
                if not step_ok:
                    if on_error == "continue" and not is_fatal_auth_error(last_exc):
                        _log(f"节点失败已忽略并继续 ({_format_step_elapsed(step_elapsed)}): {last_exc}")
                    else:
                        raise last_exc or RuntimeError("监控动作执行失败")
                else:
                    _log(f"✓ 节点 {idx} 完成 ({_format_step_elapsed(step_elapsed)})")
                completed += 1
                if ctx.get("stop_early"):
                    break
                after_delay = parse_delay_seconds(step.get("delay_after"), default=0.0)
                if after_delay > 0:
                    await asyncio.sleep(after_delay)
                jump_id = ctx.pop("next_step_id", None)
                cursor = resolve_next_cursor(
                    step, cursor, steps, step_index_by_id, wf_edges, jump_id
                )
            _log("监控动作执行完成 ✓")
        except Exception as exc:
            ok = False
            err_msg = str(exc) or type(exc).__name__
            _log(f"监控动作执行失败: {err_msg}")

        finished_at = utc_now_iso()
        extracted_summary = " | ".join(ctx.get("extracted_values") or []) or trigger_vars["match"]
        snapshot = {
            "run_id": run_id,
            "state": "finished",
            "success": ok,
            "total_accounts": 1,
            "success_count": 1 if ok else 0,
            "failed_count": 0 if ok else 1,
            "started_at": started_at,
            "finished_at": finished_at,
            "account_results": [
                {
                    "account_name": account_name,
                    "status": "success" if ok else "failed",
                    "error": err_msg,
                    "extracted": extracted_summary[:120],
                    "steps_completed": completed,
                    "steps_total": len(steps),
                    "started_at": started_at,
                    "finished_at": finished_at,
                }
            ],
            "logs": logs[-200:],
        }
        await self._save_history_entry_async(wf["id"], snapshot, workflow_name=wf.get("name"))
        return {"ok": ok, "error": err_msg, "completed": completed, "logs": logs}

    async def _call_tg_with_flood_retry(
        self,
        fn: Callable[[], Any],
        log_fn: Callable[[str], None],
        operation: str,
        max_retries: int = 2,
    ) -> Any:
        for attempt in range(max_retries + 1):
            try:
                return await fn()
            except Exception as exc:
                wait_val = extract_flood_wait_seconds(exc)
                if wait_val is not None:
                    if attempt < max_retries and wait_val <= 60:
                        log_fn(f"{operation} 触发 Telegram 限流，等待 {wait_val}s 后重试...")
                        await asyncio.sleep(wait_val + 1)
                        continue
                    raise RuntimeError(
                        f"{operation} 触发 Telegram 限流（需等待 {wait_val}s），已自动退避中止"
                    ) from exc
                raise

    async def _resolve_step_chat(
        self,
        client: Any,
        explicit_target: str,
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
        *,
        prefer_joined: bool = False,
    ) -> tuple[Any, Optional[str]]:
        if explicit_target:
            parsed = parse_bot_url(explicit_target)
            chat = await self._call_tg_with_flood_retry(
                lambda: client.get_chat(parsed.peer),
                log_fn,
                f"解析会话 {parsed.display}",
            )
            chat_id = getattr(chat, "id", parsed.peer)
            username = getattr(chat, "username", None) or parsed.username
            return chat_id, username

        if prefer_joined and ctx.get("last_joined_chat_id") is not None:
            return ctx["last_joined_chat_id"], None
        if ctx.get("current_chat_id") is not None:
            return ctx["current_chat_id"], ctx.get("current_bot_username")
        if ctx.get("last_joined_chat_id") is not None:
            return ctx["last_joined_chat_id"], None

        raise ValueError("未指定目标会话，请先连接「启动机器人」或「加入群组」节点，或在当前节点填写目标链接")

    async def _fetch_recent_messages(
        self,
        client: Any,
        chat_id: Any,
        limit: int = 8,
    ) -> List[Any]:
        messages: List[Any] = []
        async for msg in client.get_chat_history(chat_id, limit=limit):
            messages.append(msg)
        return messages

    async def _join_single_target(
        self,
        client: Any,
        target_str: str,
        display: str,
        log_fn: Callable[[str], None],
    ) -> tuple[str, Any]:
        """Join a group/channel. Returns (status, chat_id_or_None)."""
        try:
            chat = await self._call_tg_with_flood_retry(
                lambda: client.join_chat(target_str),
                log_fn,
                f"加入 {display}",
            )
            chat_id = getattr(chat, "id", None)
            log_fn(f"已成功加入: {display}" + (f" (ID={chat_id})" if chat_id else ""))
            return "joined", chat_id
        except Exception as exc:
            err_name = type(exc).__name__.upper()
            err_text = str(exc).upper()
            if "USERALREADYPARTICIPANT" in err_name or "USER_ALREADY_PARTICIPANT" in err_text:
                log_fn(f"已在群组/频道中，跳过: {display}")
                chat_id = None
                if not target_str.startswith("http"):
                    try:
                        c = await client.get_chat(target_str)
                        chat_id = getattr(c, "id", None)
                    except Exception:
                        pass
                return "already", chat_id
            if "INVITEREQUESTSENT" in err_name or "INVITE_REQUEST_SENT" in err_text:
                log_fn(f"已提交入群申请，等待审批或验证机器人私聊: {display}")
                return "requested", None
            raise

    async def _click_inline_callback(
        self,
        client: Any,
        chat_id: Any,
        msg: Any,
        btn: Any,
        log_fn: Callable[[str], None],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> bool:
        label = str(getattr(btn, "text", "") or "").strip()
        callback_data = getattr(btn, "callback_data", None)
        if callback_data is not None:
            try:
                res = await self._call_tg_with_flood_retry(
                    lambda: client.request_callback_answer(
                        chat_id=chat_id,
                        message_id=msg.id,
                        callback_data=callback_data,
                    ),
                    log_fn,
                    f"点击按钮 [{label}]",
                )
                cb_msg = getattr(res, "message", None)
                if cb_msg:
                    log_fn(f"按钮回调提示: {cb_msg}")
                    if ctx is not None:
                        ctx["last_callback_answer"] = str(cb_msg)
                return True
            except Exception as exc:
                click_fn = getattr(msg, "click", None)
                if callable(click_fn):
                    await click_fn(label)
                    log_fn(f"已通过 message.click 点击按钮 [{label}]")
                    return True
                raise exc

        click_fn = getattr(msg, "click", None)
        if callable(click_fn):
            await click_fn(label)
            log_fn(f"已点击按钮 [{label}]")
            return True
        return False

    async def _try_webapp_verification(
        self,
        client: Any,
        chat_id: Any,
        msg: Any,
        label: str,
        web_url: str,
        log_fn: Callable[[str], None],
        *,
        ctx: Optional[Dict[str, Any]] = None,
        save_as: str = "webapp",
        fetch_page: bool = True,
        captcha_auto_solve: bool = False,
        post_click_text: str = "",
        post_click_selector: str = "",
        actions: Optional[List[Dict[str, Any]]] = None,
    ) -> bool:
        """
        Open Telegram Mini App via RequestWebView, extract tgWebAppData (initData) into template vars,
        and optionally perform a bounded GET check.
        When captcha_auto_solve=True, automatically solves supported third-party anti-bot challenges
        (Turnstile/reCAPTCHA/hCaptcha) via the configured CAPTCHA solver.
        """
        (
            _ANTI_BOT_CAPTCHA_MARKERS,
            _render_wf_template,
            _split_lines_or_commas,
            _summarize_message,
            normalize_target_bots,
        ) = _wf_helpers()

        log_fn(f"检测到小程序按钮 [{label}]: {web_url}")
        signed_url = ""
        bot_peer_id = getattr(getattr(msg, "from_user", None), "id", None) or chat_id

        # 1. Obtain signed WebView URL via mockable helper or raw Telegram RequestWebView
        if hasattr(client, "request_web_view"):
            try:
                res = await client.request_web_view(chat_id=chat_id, bot_id=bot_peer_id, url=web_url)
                signed_url = str(getattr(res, "url", res) or "").strip()
            except Exception as exc:
                log_fn(f"请求小程序会话失败: {exc}")
                return False
        elif hasattr(client, "invoke") and hasattr(client, "resolve_peer"):
            try:
                from pyrogram import raw

                peer = await client.resolve_peer(chat_id)
                bot_peer = await client.resolve_peer(bot_peer_id)
                res = await self._call_tg_with_flood_retry(
                    lambda: client.invoke(
                        raw.functions.messages.RequestWebView(
                            peer=peer,
                            bot=bot_peer,
                            platform="android",
                            url=web_url,
                        )
                    ),
                    log_fn,
                    f"打开小程序 [{label}]",
                )
                signed_url = str(getattr(res, "url", "") or "").strip()
            except Exception as exc:
                log_fn(f"请求 Telegram WebView 失败: {exc}")
                return False
        else:
            log_fn("当前客户端不支持 Telegram Mini App RequestWebView，跳过自动打开")
            return False

        if not signed_url:
            log_fn("未能获取小程序签名链接")
            return False

        init_data = _extract_tg_webapp_init_data(signed_url)
        if ctx is not None:
            tvars = ctx.setdefault("trigger_vars", {})
            prefix = sanitize_var_name(save_as, default="webapp")
            tvars["webapp.url"] = signed_url
            tvars["webapp.init_data"] = init_data
            tvars[f"{prefix}_url"] = signed_url
            tvars[f"{prefix}_init_data"] = init_data
            if init_data:
                log_fn(f"已提取小程序 initData → {{{prefix}_init_data}} / {{webapp.init_data}} ✓")

        if not fetch_page and not captcha_auto_solve and not actions:
            log_fn("已获取小程序会话链接（按配置跳过页面加载）✓")
            return True

        status_code: Optional[int] = None
        body = ""
        fetch_error: Optional[Exception] = None
        prefetch_proxy = ""
        try:
            from backend.services.captcha_solver import resolve_captcha_config
            from backend.services.config import get_config_service

            prefetch_proxy = resolve_captcha_config(
                get_config_service().get_global_settings()
            ).get("proxy", "")
        except Exception:
            prefetch_proxy = ""
        if fetch_page:
            # 2. Load the signed WebView URL with SSRF + redirect + byte-cap protection
            try:
                if hasattr(client, "fetch_web_view_url"):
                    status_code, body = await client.fetch_web_view_url(signed_url)
                else:
                    if not is_safe_outbound_url(signed_url):
                        log_fn("拒绝访问不安全的小程序链接")
                        return False
                    fetch_kw: Dict[str, Any] = {
                        "headers": {"User-Agent": "Mozilla/5.0 (Linux; Android 13) TelegramWebApp"},
                        "timeout": 6.0 if captcha_auto_solve else 15.0,
                        "max_bytes": 131072,
                        "max_redirects": 3,
                    }
                    if prefetch_proxy:
                        fetch_kw["proxy"] = prefetch_proxy
                    status_code, raw_body, _ = await safe_fetch_bounded(
                        "GET",
                        signed_url,
                        **fetch_kw,
                    )
                    body = raw_body[:8000]
            except Exception as exc:
                fetch_error = exc
                if not captcha_auto_solve:
                    log_fn(f"访问小程序验证页失败: {exc}")
                    return False
                log_fn(f"轻量访问小程序首页受限，继续尝试自动过人机验证: {exc or type(exc).__name__}")

        if ctx is not None and status_code is not None:
            ctx.setdefault("trigger_vars", {})["webapp.status"] = str(status_code)

        body_lower = str(body or "").lower()
        has_captcha_gate = any(marker in body_lower for marker in _ANTI_BOT_CAPTCHA_MARKERS)
        if (
            not has_captcha_gate
            and captcha_auto_solve
            and (
                fetch_error is not None
                or status_code is None
                or int(status_code) in (403, 429, 503)
            )
        ):
            # Cloudflare challenge pages may omit known markers in truncated HTML or block raw HTTP GET
            has_captcha_gate = True

        # When captcha_auto_solve is enabled, always run the headless browser so SPA Mini Apps
        # that mount Cloudflare Turnstile dynamically via JS are also solved properly.
        need_browser = captcha_auto_solve or bool(actions)
        if need_browser:
            if has_captcha_gate:
                log_fn(
                    "检测到小程序包含第三方人机验证挑战（如 Turnstile/reCAPTCHA/hCaptcha）"
                )
            log_fn(
                "已开启小程序自动过人机验证，正在调用打码平台求解..."
                if captcha_auto_solve
                else "正在内置浏览器中执行小程序多步动作..."
            )
            auto_res: Dict[str, Any] = {"ok": False, "reason": "自动过 CF 验证未执行"}
            used_proxy = ""
            try:
                from backend.services.captcha_solver import resolve_captcha_config
                from backend.services.config import get_config_service
                from backend.services.workflow_modules.webapp_browser import (
                    auto_pass_webapp_captcha,
                )

                captcha_cfg = resolve_captcha_config(
                    get_config_service().get_global_settings()
                )
                used_proxy = captcha_cfg.get("proxy", "")
                auto_kwargs: Dict[str, Any] = {
                    "log_fn": log_fn,
                    "captcha_provider": captcha_cfg.get("provider", "") if captcha_auto_solve else "",
                    "captcha_api_key": captcha_cfg.get("api_key", "") if captcha_auto_solve else "",
                    "proxy": used_proxy,
                }
                optional_auto_kwargs: Dict[str, Any] = {
                    "captcha_base_url": captcha_cfg.get("base_url", "") if captcha_auto_solve else "",
                    "post_click_text": str(post_click_text or "").strip(),
                    "post_click_selector": str(post_click_selector or "").strip(),
                    "initial_html": str(body or ""),
                }
                if actions:
                    optional_auto_kwargs["actions"] = actions
                try:
                    import inspect

                    sig = inspect.signature(auto_pass_webapp_captcha)
                    has_varkw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in sig.parameters.values()
                    )
                    for k, v in optional_auto_kwargs.items():
                        if has_varkw or k in sig.parameters:
                            auto_kwargs[k] = v
                except Exception:
                    auto_kwargs.update(optional_auto_kwargs)
                auto_res = await auto_pass_webapp_captcha(
                    signed_url,
                    **auto_kwargs,
                )
            except Exception as exc:
                auto_res = {"ok": False, "reason": f"自动过 CF 验证异常: {exc}"}

            if auto_res.get("ok"):
                prefix = sanitize_var_name(save_as, default="webapp")
                cookies_val = str(auto_res.get("cookies") or "")
                cf_clearance = str(auto_res.get("cf_clearance") or "")
                ua_val = str(auto_res.get("user_agent") or "")
                token_val = str(auto_res.get("token") or "")
                page_text_val = str(auto_res.get("page_text") or "")
                ext_vars = auto_res.get("extracted_vars") or {}
                if ctx is not None:
                    tvars = ctx.setdefault("trigger_vars", {})
                    tvars["webapp.cookies"] = cookies_val
                    tvars["webapp.cf_clearance"] = cf_clearance
                    tvars["webapp.user_agent"] = ua_val
                    tvars["webapp.turnstile_token"] = token_val
                    tvars["webapp.captcha_token"] = token_val
                    tvars["webapp.page_text"] = page_text_val
                    tvars[f"{prefix}_cookies"] = cookies_val
                    tvars[f"{prefix}_cf_clearance"] = cf_clearance
                    tvars[f"{prefix}_user_agent"] = ua_val
                    tvars[f"{prefix}_turnstile_token"] = token_val
                    tvars[f"{prefix}_captcha_token"] = token_val
                    tvars[f"{prefix}_page_text"] = page_text_val
                    if isinstance(ext_vars, dict):
                        for ek, ev in ext_vars.items():
                            clean_ek = sanitize_var_name(ek, default="")
                            if clean_ek and ev is not None:
                                ev_str = str(ev)
                                tvars[clean_ek] = ev_str
                                tvars[f"{prefix}.{clean_ek}"] = ev_str
                                ctx.setdefault("extracted_values", []).append(ev_str)
                        if ctx.get("extracted_values"):
                            tvars["extracted"] = ", ".join(ctx["extracted_values"])
                    if page_text_val:
                        tvars["last_reply"] = page_text_val[:1000]
                    if used_proxy:
                        ctx["webapp_proxy"] = used_proxy
                extra_hint = "，cf_clearance 已写入 {webapp.cf_clearance} / cookies 已写入 {webapp.cookies}" if cf_clearance or cookies_val else ""
                log_fn(
                    f"已自动通过 CF 人机验证 ✓（{auto_res.get('reason') or 'Turnstile 已通过'}）{extra_hint}"
                )
                return True
            log_fn(
                f"自动过 CF 人机验证失败: {auto_res.get('reason') or '未知原因'}"
            )
            return False

        if has_captcha_gate:
            log_fn(
                "检测到小程序包含第三方人机验证挑战（如 Turnstile/reCAPTCHA/hCaptcha），请开启自动打码并配置打码平台"
            )
            return False

        if status_code is not None and 200 <= int(status_code) < 400:
            log_fn(f"已自动打开小程序验证页 (HTTP {status_code}) ✓")
            return True

        log_fn(f"小程序页面返回异常状态码: HTTP {status_code}")
        return False

    @staticmethod
    def _collect_clickable_buttons(msg: Any) -> List[tuple[str, Any, str]]:
        """Collect (kind, button_obj, text) from inline or reply keyboard."""
        reply_markup = getattr(msg, "reply_markup", None)
        if reply_markup is None:
            return []
        result: List[tuple[str, Any, str]] = []
        inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
        for row in inline_kb:
            for btn in row or []:
                label = str(getattr(btn, "text", "") or "").strip()
                if label and getattr(btn, "callback_data", None) is not None:
                    result.append(("inline", btn, label))
        reply_kb = getattr(reply_markup, "keyboard", None) or []
        for row in reply_kb:
            for btn in row or []:
                label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                if label:
                    result.append(("reply", btn, label))
        return result

    async def _solve_verification_message(
        self,
        client: Any,
        chat_id: Any,
        msg: Any,
        *,
        extra_keywords: List[str],
        use_ai: bool,
        ai_prompt: str,
        allow_pm_redirect: bool,
        log_fn: Callable[[str], None],
        ctx: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Attempt to solve a single group/PM verification message.
        Supports:
        1. Guard bot PM deep-link URL button (t.me/GuardBot?start=verify_...)
        2. Direct human-check callback button ('我不是机器人' / '点击验证' / 'Verify')
        3. Arithmetic/math captcha (local safe solver + optional AI fallback -> click button or reply)
        4. Image captcha (AI choose option or AI OCR text reply)
        """
        (
            _ANTI_BOT_CAPTCHA_MARKERS,
            _render_wf_template,
            _split_lines_or_commas,
            _summarize_message,
            normalize_target_bots,
        ) = _wf_helpers()
        summary = _summarize_message(msg)
        if summary:
            log_fn(f"检测到验证消息: {summary}")

        # 1. PM Guard Bot deep-link button (e.g. Rose / GroupHelp / Combot)
        if allow_pm_redirect:
            bot_links = extract_bot_start_links_from_message(msg)
            if bot_links:
                guard_target = bot_links[0]
                log_fn(f"发现私聊验证机器人链接: {guard_target.display} (?start={guard_target.start_param})")
                try:
                    guard_chat = await self._call_tg_with_flood_retry(
                        lambda: client.get_chat(guard_target.peer),
                        log_fn,
                        f"打开验证机器人 {guard_target.display}",
                    )
                    guard_chat_id = getattr(guard_chat, "id", guard_target.peer)
                    await self._send_start_command(
                        client,
                        guard_chat_id,
                        guard_target.username,
                        guard_target.start_param,
                        log_fn,
                    )
                    await asyncio.sleep(1.5)
                    pm_msgs = await self._fetch_recent_messages(client, guard_chat_id, limit=4)
                    for pm in pm_msgs:
                        from_u = getattr(pm, "from_user", None)
                        if getattr(from_u, "is_self", False):
                            continue
                        solved_pm = await self._solve_verification_message(
                            client,
                            guard_chat_id,
                            pm,
                            extra_keywords=extra_keywords,
                            use_ai=use_ai,
                            ai_prompt=ai_prompt,
                            allow_pm_redirect=False,
                            log_fn=log_fn,
                        )
                        if solved_pm:
                            log_fn(f"私聊验证机器人 {guard_target.display} 验证已提交 ✓")
                            return True
                    # Sending /start <token> itself is often sufficient to verify
                    log_fn(f"已向验证机器人 {guard_target.display} 发送验证启动指令")
                    return True
                except Exception as exc:
                    log_fn(f"私聊验证机器人 {guard_target.display} 处理失败: {exc}")

        # 1.5. Telegram Mini App / WebApp verification button
        webapp_buttons = extract_webapp_buttons_from_message(msg)
        if webapp_buttons:
            auto_captcha = False
            try:
                from backend.services.captcha_solver import resolve_captcha_config
                from backend.services.config import get_config_service

                cfg = resolve_captcha_config(get_config_service().get_global_settings())
                auto_captcha = bool(cfg.get("provider") and cfg.get("api_key"))
            except Exception:
                auto_captcha = False
            for label, web_url in webapp_buttons:
                if await self._try_webapp_verification(
                    client,
                    chat_id,
                    msg,
                    label,
                    web_url,
                    log_fn,
                    ctx=ctx,
                    captcha_auto_solve=auto_captcha,
                ):
                    await self._click_post_verify_confirm(
                        client, chat_id, msg, [], log_fn, ctx=ctx
                    )
                    return True

        content = f"{getattr(msg, 'text', None) or ''}\n{getattr(msg, 'caption', None) or ''}".strip()
        clickable = self._collect_clickable_buttons(msg)

        # 2. Image captcha (photo present) -> AI Vision first, then third-party ImageToText fallback (NO manual takeover)
        if getattr(msg, "photo", None) is not None:
            ai = self._get_ai_tools() if use_ai else None
            has_ocr_fallback = bool(
                hasattr(self, "_has_global_captcha_solver") and self._has_global_captcha_solver()
            )
            if ai is None and not has_ocr_fallback:
                log_fn("检测到图片验证码，请配置 AI 识图模型或第三方打码平台即可自动通过")
                return False
            img_bytes = b""
            try:
                buf = await client.download_media(msg.photo.file_id, in_memory=True)
                if buf is None:
                    log_fn("下载验证码图片失败（返回为空）")
                    return False
                try:
                    buf.seek(0)
                    img_bytes = buf.read()
                finally:
                    try:
                        buf.close()
                    except Exception:
                        pass
            except Exception as exc:
                log_fn(f"下载验证码图片失败: {exc}")
                return False

            if ai is not None:
                try:
                    if clickable:
                        options = [(idx, label) for idx, (_, _, label) in enumerate(clickable, start=1)]
                        log_fn("AI 正在识别图片验证码并匹配验证按钮...")
                        chosen = await ai.choose_options_by_image(
                            img_bytes,
                            content or "Select the correct verification option",
                            options,
                            system_prompt=ai_prompt or None,
                        )
                        clicked_any = False
                        for idx_choice in chosen or []:
                            if 1 <= idx_choice <= len(clickable):
                                kind, btn_obj, label = clickable[idx_choice - 1]
                                log_fn(f"AI 选择验证选项: [{label}]")
                                if kind == "inline":
                                    if await self._click_inline_callback(client, chat_id, msg, btn_obj, log_fn, ctx=ctx):
                                        clicked_any = True
                                else:
                                    await client.send_message(chat_id, label)
                                    clicked_any = True
                        if clicked_any:
                            return True
                    else:
                        log_fn("AI 正在识别图片验证码文本...")
                        ocr_text = (
                            await ai.extract_text_by_image(img_bytes, system_prompt=ai_prompt or None)
                        ).strip()
                        if ocr_text:
                            log_fn(f"AI 识别验证码结果: {ocr_text}，发送回复")
                            await self._send_verification_reply(client, chat_id, msg, ocr_text, log_fn)
                            return True
                except Exception as exc:
                    log_fn(f"AI 识别图片验证码失败（尝试打码平台兜底）: {exc}")

            if has_ocr_fallback and img_bytes:
                try:
                    from backend.services.captcha_solver import solve_image_captcha_from_settings

                    log_fn("正在调用第三方打码平台 ImageToText 自动识别验证码图片...")
                    solved_txt = (await solve_image_captcha_from_settings(img_bytes)).strip()
                    if solved_txt:
                        if clickable:
                            for kind, btn_obj, label in clickable:
                                if label.strip().lower() == solved_txt.lower() or button_text_matches(solved_txt, label):
                                    log_fn(f"打码平台识别匹配按钮: [{label}]")
                                    if kind == "inline":
                                        return await self._click_inline_callback(client, chat_id, msg, btn_obj, log_fn, ctx=ctx)
                                    await client.send_message(chat_id, label)
                                    return True
                        log_fn(f"打码平台识别验证码结果: {solved_txt}，发送回复")
                        await self._send_verification_reply(client, chat_id, msg, solved_txt, log_fn)
                        return True
                except Exception as exc:
                    log_fn(f"打码平台 ImageToText 识别失败: {exc}")
            return False

        # 3. Direct math captcha (built-in safe solver, zero AI cost)
        math_ans = solve_simple_math_expression(content)
        if math_ans is not None:
            log_fn(f"识别到算术验证题，计算结果: {math_ans}")
            if clickable:
                for kind, btn_obj, label in clickable:
                    if label.strip() == math_ans or button_text_matches(math_ans, label):
                        log_fn(f"点击算术答案按钮: [{label}]")
                        if kind == "inline":
                            return await self._click_inline_callback(client, chat_id, msg, btn_obj, log_fn, ctx=ctx)
                        await client.send_message(chat_id, label)
                        return True
            await self._send_verification_reply(client, chat_id, msg, math_ans, log_fn)
            return True

        # 4. Direct human-check callback button ('我不是机器人', '点击验证', '同意', 'Verify'...)
        direct_btn = find_direct_verify_button(msg, extra_keywords=extra_keywords)
        if direct_btn is not None:
            log_fn(f"自动点击入群验证按钮: [{direct_btn.text}]")
            return await self._click_inline_callback(client, chat_id, msg, direct_btn, log_fn, ctx=ctx)

        # 5. Complex text quiz fallback via AI (if configured & has buttons or question cues)
        if use_ai and content and (
            any(
                k in content.lower()
                for k in (
                    "回答",
                    "答案",
                    "计算",
                    "选择",
                    "请选",
                    "等于",
                    "多少",
                    "请输入",
                    "请回复",
                    "验证码",
                    "算式",
                    "题",
                    "?",
                    "？",
                    "solve",
                    "answer",
                )
            )
            or bool(clickable)
        ):
            ai = self._get_ai_tools()
            if ai is not None:
                try:
                    log_fn("使用 AI 分析文本验证题...")
                    query_for_ai = content
                    if clickable:
                        option_labels = [lbl for _, _, lbl in clickable if lbl]
                        if option_labels:
                            query_for_ai = (
                                f"{content}\n\n可选按钮（请只输出最匹配的单个选项原文）："
                                + " | ".join(option_labels)
                            )
                    ai_ans = (await ai.calculate_problem(query_for_ai, system_prompt=ai_prompt or None)).strip()
                    if ai_ans:
                        log_fn(f"AI 答题结果: {ai_ans}")
                        if clickable:
                            for kind, btn_obj, label in clickable:
                                if button_text_matches(ai_ans, label):
                                    if kind == "inline":
                                        return await self._click_inline_callback(client, chat_id, msg, btn_obj, log_fn, ctx=ctx)
                                    await client.send_message(chat_id, label)
                                    return True
                        await self._send_verification_reply(client, chat_id, msg, ai_ans, log_fn)
                        return True
                except Exception as exc:
                    log_fn(f"AI 解题失败: {exc}")

        return False

    async def _send_verification_reply(
        self,
        client: Any,
        chat_id: Any,
        msg: Any,
        text: str,
        log_fn: Callable[[str], None],
    ) -> None:
        msg_id = getattr(msg, "id", None)
        try:
            await client.send_message(chat_id, text, reply_to_message_id=msg_id)
        except TypeError:
            await client.send_message(chat_id, text)
        log_fn(f"已回复验证答案: {text}")

    async def _verify_group_challenge(
        self,
        client: Any,
        chat_id: Any,
        ctx: Dict[str, Any],
        *,
        wait_timeout: float,
        extra_keywords: List[str],
        use_ai: bool,
        ai_prompt: str,
        log_fn: Callable[[str], None],
    ) -> bool:
        """
        Poll recent messages for a verification challenge and solve it.
        - In group/supergroup chats (chat_id < 0): scans up to 30 messages and STRICTLY matches
          only verification messages addressed to our own account (me), preventing accidental
          clicks on other members' verification prompts in busy groups.
        - In bot PM chats (chat_id > 0): solves bot check-in/verification challenges directly.
        """
        deadline = time.perf_counter() + max(wait_timeout, 1.0)
        me = ctx.get("me")
        is_group_chat = isinstance(chat_id, int) and chat_id < 0
        history_limit = 30 if is_group_chat else 8
        same_chat_sent = ctx.get("last_sent_chat_id") in (None, chat_id)
        min_msg_id = 0 if (is_group_chat or not same_chat_sent) else int(ctx.get("last_sent_msg_id") or 0)
        seen_msg_ids: set[int] = set()

        while True:
            try:
                recent = await self._fetch_recent_messages(client, chat_id, limit=history_limit)
            except Exception as exc:
                log_fn(f"读取消息跳过验证检测: {exc}")
                return False

            if not is_group_chat and min_msg_id > 0:
                fresh = [m for m in recent if (getattr(m, "id", 0) or 0) >= min_msg_id]
                if fresh:
                    recent = fresh

            candidates = []
            for msg in recent:
                mid = getattr(msg, "id", None)
                if mid in seen_msg_ids:
                    continue
                if not is_verification_message(msg):
                    continue
                if is_group_chat and me is not None:
                    # Strictly filter to our own verification message in busy groups
                    if not message_mentions_user(msg, me):
                        continue
                mentions_me = message_mentions_user(msg, me)
                candidates.append((0 if mentions_me else 1, msg))

            candidates.sort(key=lambda pair: pair[0])
            for _, msg in candidates:
                mid = getattr(msg, "id", None)
                if mid is not None:
                    seen_msg_ids.add(mid)
                solved = await self._solve_verification_message(
                    client,
                    chat_id,
                    msg,
                    extra_keywords=extra_keywords,
                    use_ai=use_ai,
                    ai_prompt=ai_prompt,
                    allow_pm_redirect=True,
                    log_fn=log_fn,
                    ctx=ctx,
                )
                if solved:
                    log_fn("智能验证已处理 ✓")
                    return True

            if time.perf_counter() >= deadline:
                return False
            await asyncio.sleep(1.0)

    async def _check_join_request_pm_verification(
        self,
        client: Any,
        *,
        extra_keywords: List[str],
        use_ai: bool,
        ai_prompt: str,
        log_fn: Callable[[str], None],
    ) -> bool:
        """After InviteRequestSent, check latest bot PM dialogs for approval verification challenges."""
        if not hasattr(client, "get_dialogs"):
            return False
        await asyncio.sleep(2.0)
        try:
            async for dialog in client.get_dialogs(limit=6):
                chat = getattr(dialog, "chat", None)
                top_msg = getattr(dialog, "top_message", None)
                if chat is None or top_msg is None:
                    continue
                chat_type = str(getattr(chat, "type", "") or "").lower()
                if "bot" not in chat_type and not getattr(getattr(top_msg, "from_user", None), "is_bot", False):
                    continue
                if not is_verification_message(top_msg):
                    continue
                solved = await self._solve_verification_message(
                    client,
                    getattr(chat, "id", None),
                    top_msg,
                    extra_keywords=extra_keywords,
                    use_ai=use_ai,
                    ai_prompt=ai_prompt,
                    allow_pm_redirect=False,
                    log_fn=log_fn,
                )
                if solved:
                    log_fn("已自动完成入群审批机器人的私聊验证 ✓")
                    return True
        except Exception as exc:
            logger.debug("Join request PM scan skipped: %s", exc)
        return False

    async def _send_start_command(
        self,
        client: Any,
        chat_id: Any,
        username: Optional[str],
        start_param: Optional[str],
        log_fn: Callable[[str], None],
    ) -> Any:
        cmd = f"/start {start_param}" if start_param else "/start"
        if start_param and hasattr(client, "invoke") and hasattr(client, "resolve_peer"):
            try:
                from pyrogram import raw

                peer = await client.resolve_peer(username or chat_id)
                await self._call_tg_with_flood_retry(
                    lambda: client.invoke(
                        raw.functions.messages.StartBot(
                            bot=peer,
                            peer=peer,
                            random_id=int(uuid.uuid4().int % (2**63 - 1)),
                            start_param=start_param,
                        )
                    ),
                    log_fn,
                    f"StartBot {username or chat_id}",
                )
                log_fn(f"已通过 Deep Link 启动机器人: {cmd}")
                return None
            except Exception as exc:
                logger.debug("StartBot RPC fallback to send_message: %s", exc)

        sent = await self._call_tg_with_flood_retry(
            lambda: client.send_message(chat_id, cmd),
            log_fn,
            f"发送 {cmd}",
        )
        log_fn(f"已发送启动命令: {cmd}")
        return sent

    async def _click_post_verify_confirm(
        self,
        client: Any,
        chat_id: Any,
        matched_msg: Any,
        confirm_candidates: List[str],
        log_fn: Callable[[str], None],
        *,
        ctx: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Click the post-verification confirmation button (e.g. '✅ 已验证，继续').

        When confirm_candidates is empty, automatically detects common confirmation buttons
        on matched_msg so users don't have to manually type button text.
        """
        confirmed = False
        btn = find_post_verify_confirm_button(matched_msg, custom_keywords=confirm_candidates)
        if btn is not None and matched_msg is not None:
            lbl = str(getattr(btn, "text", "") or "").strip()
            log_fn(f"小程序验证通过，自动点击确认按钮 [{lbl}]...")
            confirmed = await self._click_inline_callback(
                client, chat_id, matched_msg, btn, log_fn, ctx=ctx
            )
        if not confirmed and chat_id is not None:
            try:
                recent = await self._fetch_recent_messages(client, chat_id, limit=4)
                for rm in recent:
                    if getattr(getattr(rm, "from_user", None), "is_self", False):
                        continue
                    alt_btn = find_post_verify_confirm_button(rm, custom_keywords=confirm_candidates)
                    if alt_btn is not None:
                        lbl = str(getattr(alt_btn, "text", "") or "").strip()
                        log_fn(f"小程序验证通过，在最新消息中点击确认按钮 [{lbl}]...")
                        confirmed = await self._click_inline_callback(
                            client, chat_id, rm, alt_btn, log_fn, ctx=ctx
                        )
                        if confirmed:
                            break
            except Exception:
                pass
        if not confirmed and confirm_candidates:
            for kw in confirm_candidates:
                confirmed = await self._click_button_in_chat(
                    client,
                    chat_id,
                    kw,
                    wait_timeout=4.0,
                    min_message_id=int((ctx or {}).get("last_sent_msg_id") or 0),
                    log_fn=log_fn,
                    ctx=ctx,
                    _allow_auto_gate=False,
                )
                if confirmed:
                    break
        if confirmed:
            await asyncio.sleep(1.2)
            log_fn("已点击验证后确认继续按钮 ✓")
        elif confirm_candidates:
            log_fn(f"未找到确认按钮「{', '.join(confirm_candidates)}」，继续执行后续节点")
        return confirmed

    @staticmethod
    def _has_global_captcha_solver() -> bool:
        try:
            from backend.services.captcha_solver import resolve_captcha_config
            from backend.services.config import get_config_service

            cfg = resolve_captcha_config(get_config_service().get_global_settings())
            return bool(cfg.get("provider") and cfg.get("api_key"))
        except Exception:
            return False

    async def _try_auto_pass_verify_gate_messages(
        self,
        client: Any,
        chat_id: Any,
        messages: Sequence[Any],
        tried_gate_ids: set[int],
        log_fn: Callable[[str], None],
        *,
        ctx: Optional[Dict[str, Any]] = None,
        reason_hint: str = "",
        fail_on_gate_error: bool = False,
    ) -> bool:
        """Transparently solve a Mini App security verification gate and click its confirm button."""
        if not self._has_global_captcha_solver():
            return False
        for msg in messages:
            mid = int(getattr(msg, "id", 0) or 0)
            if mid in tried_gate_ids:
                continue
            if not is_verification_message(msg):
                continue
            wa_btns = extract_webapp_buttons_from_message(msg)
            if not wa_btns:
                continue
            tried_gate_ids.add(mid)
            wa_label, wa_url = wa_btns[0]
            hint_suffix = f"（{reason_hint}）" if reason_hint else ""
            log_fn(f"检测到前置安全验证小程序 [{wa_label}]，自动过验证{hint_suffix}...")
            ok_gate = await self._try_webapp_verification(
                client,
                chat_id,
                msg,
                wa_label,
                wa_url,
                log_fn,
                ctx=ctx,
                captcha_auto_solve=True,
            )
            if ok_gate:
                await self._click_post_verify_confirm(
                    client, chat_id, msg, [], log_fn, ctx=ctx
                )
                return True
            if fail_on_gate_error:
                raise RuntimeError(
                    f"前置安全验证小程序 [{wa_label}] 自动验证未通过，已中止以防重复触发验证"
                )
        return False

    async def _click_button_in_chat(
        self,
        client: Any,
        chat_id: Any,
        button_text: str,
        *,
        wait_timeout: float,
        min_message_id: int = 0,
        log_fn: Callable[[str], None],
        ctx: Optional[Dict[str, Any]] = None,
        _allow_auto_gate: bool = True,
    ) -> bool:
        deadline = time.perf_counter() + max(wait_timeout, 1.0)
        tried_gate_ids: set[int] = set()
        while True:
            messages = await self._fetch_recent_messages(client, chat_id, limit=10)
            ordered = [m for m in messages if (getattr(m, "id", 0) or 0) >= min_message_id]
            if not ordered:
                ordered = messages

            for msg in ordered:
                reply_markup = getattr(msg, "reply_markup", None)
                if reply_markup is None:
                    continue

                inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
                for row in inline_kb:
                    for btn in row or []:
                        label = str(getattr(btn, "text", "") or "").strip()
                        if not label or not button_text_matches(button_text, label):
                            continue
                        callback_data = getattr(btn, "callback_data", None)
                        btn_url = getattr(btn, "url", None)
                        web_app = getattr(btn, "web_app", None)
                        web_url = getattr(web_app, "url", None) if web_app is not None else None
                        log_fn(f"匹配到内联按钮 [{label}] (关键词: {button_text})")

                        if callback_data is not None:
                            return await self._click_inline_callback(
                                client, chat_id, msg, btn, log_fn, ctx=ctx
                            )

                        if web_url:
                            auto_captcha = self._has_global_captcha_solver()
                            ok_w = await self._try_webapp_verification(
                                client,
                                chat_id,
                                msg,
                                label,
                                str(web_url),
                                log_fn,
                                ctx=ctx,
                                captcha_auto_solve=auto_captcha,
                            )
                            if ok_w:
                                await self._click_post_verify_confirm(
                                    client, chat_id, msg, [], log_fn, ctx=ctx
                                )
                            return ok_w

                        if btn_url:
                            log_fn(f"按钮 [{label}] 为链接按钮: {btn_url}")
                            return await self._follow_button_url(
                                client,
                                str(btn_url),
                                label,
                                log_fn,
                                ctx=ctx,
                                follow_url=bool((ctx or {}).get("_current_follow_url", True)),
                            )

                        click_fn = getattr(msg, "click", None)
                        if callable(click_fn):
                            await click_fn(label)
                            log_fn(f"已点击按钮 [{label}]")
                            return True

                reply_kb = getattr(reply_markup, "keyboard", None) or []
                for row in reply_kb:
                    for btn in row or []:
                        label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                        if not label or not button_text_matches(button_text, label):
                            continue
                        web_app = None if isinstance(btn, str) else getattr(btn, "web_app", None)
                        web_url = getattr(web_app, "url", None) if web_app is not None else None
                        if web_url:
                            log_fn(f"匹配到菜单小程序按钮 [{label}]")
                            auto_captcha = self._has_global_captcha_solver()
                            return await self._try_webapp_verification(
                                client,
                                chat_id,
                                msg,
                                label,
                                str(web_url),
                                log_fn,
                                ctx=ctx,
                                captcha_auto_solve=auto_captcha,
                            )
                        log_fn(f"匹配到菜单按钮 [{label}]，发送按钮文本")
                        sent_kb = await self._call_tg_with_flood_retry(
                            lambda lbl=label: client.send_message(chat_id, lbl),
                            log_fn,
                            f"点击菜单 [{label}]",
                        )
                        if ctx is not None and sent_kb is not None:
                            ctx["last_sent_msg_id"] = getattr(sent_kb, "id", 0) or 0
                            ctx["last_sent_chat_id"] = chat_id
                        return True

            # Transparent auto-pass: if the target button (e.g. "签到") hasn't appeared yet
            # because the Bot showed a Mini App security verification gate first, automatically
            # solve it and click its confirmation button when a global CAPTCHA solver is configured.
            if _allow_auto_gate and await self._try_auto_pass_verify_gate_messages(
                client,
                chat_id,
                ordered,
                tried_gate_ids,
                log_fn,
                ctx=ctx,
                reason_hint=f"完成后再点击「{button_text}」",
            ):
                deadline = max(deadline, time.perf_counter() + 6.0)
                continue

            # Self-healing wake-up: if target button wasn't found and we haven't sent /start
            # to this chat yet in the current run, send /start once automatically so beginners
            # never hit "button not found" just because they forgot to toggle auto-/start.
            if _allow_auto_gate and ctx is not None:
                started_chats = ctx.setdefault("started_chats", set())
                if chat_id not in started_chats and not ctx.get("last_sent_msg_id"):
                    started_chats.add(chat_id)
                    log_fn(f"未在最近消息中看到按钮「{button_text}」，自动发送 /start 唤醒机器人菜单...")
                    try:
                        sent_wake = await self._send_start_command(
                            client,
                            chat_id,
                            ctx.get("current_bot_username"),
                            ctx.get("current_start_param"),
                            log_fn,
                        )
                        if sent_wake is not None:
                            ctx["last_sent_msg_id"] = getattr(sent_wake, "id", 0) or 0
                        deadline = max(deadline, time.perf_counter() + 6.0)
                        await asyncio.sleep(1.5)
                        continue
                    except Exception as exc:
                        log_fn(f"自动发送 /start 唤醒失败（继续等待）: {exc}")

            if time.perf_counter() >= deadline:
                return False
            await asyncio.sleep(1.0)

    async def _post_join_verify_if_needed(
        self,
        client: Any,
        join_status: str,
        joined_chat_id: Any,
        ctx: Dict[str, Any],
        *,
        auto_verify: bool,
        verify_timeout: float,
        use_ai: bool,
        log_fn: Callable[[str], None],
    ) -> None:
        if not auto_verify:
            return
        if join_status == "joined" and joined_chat_id is not None:
            ctx["last_joined_chat_id"] = joined_chat_id
            log_fn("检测新加入群组是否存在入群机器人验证...")
            solved = await self._verify_group_challenge(
                client,
                joined_chat_id,
                ctx,
                wait_timeout=verify_timeout,
                extra_keywords=[],
                use_ai=use_ai,
                ai_prompt="",
                log_fn=log_fn,
            )
            if not solved:
                log_fn("未检测到需要处理的入群验证消息")
        elif join_status == "requested":
            await self._check_join_request_pm_verification(
                client,
                extra_keywords=[],
                use_ai=use_ai,
                ai_prompt="",
                log_fn=log_fn,
            )

    async def _execute_smart_checkin(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
    ) -> None:
        """Adaptive all-in-one bot check-in state machine.

        Automatically orchestrates /start wake-up, Mini App CAPTCHA gates, required channel joins,
        in-chat math/image/button captchas, check-in button clicking (or command fallback),
        and reward/result verification without requiring users to wire 5-7 plumbing nodes.
        """
        (
            _ANTI_BOT_CAPTCHA_MARKERS,
            _render_wf_template,
            _split_lines_or_commas,
            _summarize_message,
            normalize_target_bots,
        ) = _wf_helpers()

        chat_id, bot_username = await self._resolve_step_chat(
            client, step.get("target", ""), ctx, log_fn
        )
        action_hint = _render_wf_template(
            str(step.get("action_hint") or "").strip(), ctx.get("trigger_vars") or {}
        ).strip()
        auto_join = bool(step.get("auto_join", True))
        auto_verify = bool(step.get("auto_verify", True))
        max_rounds = max(2, min(int(step.get("max_rounds", 5) or 5), 8))
        wait_timeout = max(2.0, min(float(step.get("wait_timeout", 8) or 8), 30.0))
        settle_sleep = min(1.8, max(0.2, wait_timeout * 0.2))

        def _split_kw(raw_str: Any) -> List[str]:
            parts = str(raw_str or "").replace("，", ",").replace("\n", ",").split(",")
            return [p.strip() for p in parts if p.strip()]

        custom_success_kws = _split_kw(step.get("success_keywords"))
        custom_failure_kws = _split_kw(step.get("failure_keywords"))
        default_strong_success = (
            "签到成功",
            "已签到",
            "已经签到",
            "已签过",
            "今日已签",
            "今天已经签",
            "明天再来",
            "打卡成功",
            "领取成功",
            "already checked",
            "checked in",
            "check-in successful",
        )
        default_post_action_success = default_strong_success + (
            "获得",
            "积分",
            "金币",
            "奖励",
            "成功",
        )
        failure_kws = custom_failure_kws or [
            "黑名单",
            "已封禁",
            "账号异常",
            "禁止签到",
            "签到失败",
            "验证失败",
            "维护中",
        ]
        extract_pattern = str(step.get("extract_regex") or "").strip() or (
            r"(\d+(?:\.\d+)?)\s*(?:积分|金币|分|GB|MB|天|元)"
        )
        save_var = sanitize_var_name(step.get("save_as"), default="")

        btn_hints_custom = (
            [p.strip() for p in action_hint.replace("，", ",").split(",") if p.strip()]
            if (action_hint and not action_hint.startswith("/"))
            else []
        )
        default_btn_hints = (
            "签到",
            "打卡",
            "每日签到",
            "领取",
            "每日福利",
            "福利",
            "领积分",
            "check-in",
            "checkin",
            "sign in",
            "sign",
            "claim",
            "daily",
        )
        confirm_exclude_hints = (
            "已验证",
            "我已验证",
            "验证完成",
            "verified",
            "继续",
            "主菜单",
            "返回",
            "取消",
            "关闭",
            "立即验证",
            "安全验证",
        )
        join_cue_words = ("加入", "关注", "频道", "群组", "订阅", "join", "subscribe", "channel", "group")
        join_confirm_hints = ("我已加入", "已加入", "已关注", "验证", "刷新", "继续")

        started_chats = ctx.setdefault("started_chats", set())
        did_checkin_action = False
        sent_command = False

        # Step 0: Wake up bot (either direct slash command from action_hint or /start)
        if action_hint.startswith("/"):
            log_fn(f"智能签到：发送指定指令「{action_hint}」...")
            sent = await self._call_tg_with_flood_retry(
                lambda: client.send_message(chat_id, action_hint),
                log_fn,
                f"智能签到发送 {action_hint}",
            )
            if sent is not None:
                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                ctx["last_sent_chat_id"] = chat_id
            sent_command = True
            did_checkin_action = True
            await asyncio.sleep(settle_sleep)
        elif chat_id not in started_chats:
            started_chats.add(chat_id)
            log_fn("智能签到：发送 /start 唤醒机器人...")
            sent = await self._send_start_command(
                client,
                chat_id,
                bot_username or ctx.get("current_bot_username"),
                ctx.get("current_start_param"),
                log_fn,
            )
            if sent is not None:
                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                ctx["last_sent_chat_id"] = chat_id
            await asyncio.sleep(settle_sleep)

        tried_gate_ids: set[int] = set()
        tried_verify_ids: set[int] = set()
        joined_keys: set[str] = set()
        clicked_btns: set[str] = set()
        settled_once = False
        last_seen_reply = ""

        def _extract_reward(raw_text: str) -> None:
            if not raw_text:
                return
            try:
                m = re.search(extract_pattern, raw_text)
                if m:
                    val = (m.group(1) if m.groups() else m.group(0)).strip()
                    if val:
                        ctx.setdefault("extracted_values", []).append(val)
                        tv = ctx.setdefault("trigger_vars", {})
                        tv["extracted"] = ", ".join(ctx["extracted_values"])
                        if save_var:
                            tv[save_var] = val
                            log_fn(f"智能签到提取结果: {val} (已存入 {{{save_var}}})")
                        else:
                            log_fn(f"智能签到提取结果: {val}")
                        if bool(step.get("save_to_vault", False)):
                            from backend.services.loot_vault import record_loot_from_workflow

                            record_loot_from_workflow(
                                value=val,
                                category=str(step.get("vault_category") or "voucher"),
                                workflow_id=str(ctx.get("workflow_id") or ""),
                                workflow_name=str(ctx.get("workflow_name") or ""),
                                account_name=str(ctx.get("account_name") or ""),
                                source_target=str(tv.get("target") or ""),
                                note=raw_text[:200],
                                expire_days=int(step.get("vault_expire_days") or 0),
                            )
                            log_fn("已存入战利品库 ✓")
            except re.error:
                pass

        for round_idx in range(1, max_rounds + 1):
            min_msg_id = int(ctx.get("last_sent_msg_id") or 0)
            recent = await self._fetch_recent_messages(client, chat_id, limit=8)
            fresh = [m for m in recent if (getattr(m, "id", 0) or 0) >= min_msg_id]
            ordered = fresh or recent
            bot_msgs = [
                m for m in ordered if not getattr(getattr(m, "from_user", None), "is_self", False)
            ]

            texts: List[str] = []
            cb_toast = str(ctx.get("last_callback_answer") or "").strip()
            if cb_toast:
                texts.append(cb_toast)
            for msg in bot_msgs:
                content = f"{getattr(msg, 'text', None) or ''} {getattr(msg, 'caption', None) or ''}".strip()
                if content:
                    texts.append(content)
            if texts:
                last_seen_reply = texts[0]
                tv = ctx.setdefault("trigger_vars", {})
                tv["last_reply"] = last_seen_reply
                if ctx.get("trigger_message") is None or not tv.get("text"):
                    tv["text"] = last_seen_reply

            joined_raw = "\n".join(texts)
            joined_lower = joined_raw.lower()

            # 1. Explicit failure keyword check
            for fkw in failure_kws:
                if fkw.lower() in joined_lower:
                    raise RuntimeError(
                        f"智能签到失败（命中「{fkw}」）：{last_seen_reply[:160]}"
                    )

            # 2. Mini App security verification gate MUST run BEFORE success keyword checks
            # so prompts like "为了让签到奖励公平发放，签到前请先完成一次网页验证" never falsely match "奖励"
            if auto_verify and await self._try_auto_pass_verify_gate_messages(
                client,
                chat_id,
                bot_msgs,
                tried_gate_ids,
                log_fn,
                ctx=ctx,
                reason_hint="智能签到前置安全验证",
                fail_on_gate_error=True,
            ):
                await asyncio.sleep(settle_sleep)
                continue

            # 3. Success check (exclude verification prompt messages so words like "奖励" / "积分"
            # inside a security-gate prompt never trigger a false-positive check-in success)
            non_verify_texts: List[str] = []
            if cb_toast:
                non_verify_texts.append(cb_toast)
            for msg in bot_msgs:
                if is_verification_message(msg):
                    continue
                content = f"{getattr(msg, 'text', None) or ''} {getattr(msg, 'caption', None) or ''}".strip()
                if content:
                    non_verify_texts.append(content)
            non_verify_raw = "\n".join(non_verify_texts)
            non_verify_lower = non_verify_raw.lower()
            active_success_kws = (
                custom_success_kws
                if custom_success_kws
                else (list(default_post_action_success) if did_checkin_action else list(default_strong_success))
            )
            matched_skw = next((kw for kw in active_success_kws if kw.lower() in non_verify_lower), None)
            if matched_skw:
                _extract_reward(non_verify_raw)
                log_fn(f"智能签到完成（命中「{matched_skw}」）: {(non_verify_texts[0] if non_verify_texts else last_seen_reply)[:120]} ✓")
                return

            # 4. Required channel / group join gate
            if auto_join:
                exclude_u = [bot_username] if bot_username else []
                pending_joins = []
                for msg in bot_msgs:
                    m_txt = f"{getattr(msg, 'text', None) or ''} {getattr(msg, 'caption', None) or ''}".lower()
                    if not any(c in m_txt for c in join_cue_words):
                        continue
                    for jt in extract_join_targets_from_message(msg, exclude_usernames=exclude_u):
                        if jt.dedupe_key not in joined_keys:
                            joined_keys.add(jt.dedupe_key)
                            pending_joins.append(jt)
                if pending_joins:
                    log_fn(
                        f"智能签到检测到需先加入 {len(pending_joins)} 个群组/频道："
                        + ", ".join(j.display for j in pending_joins[:5])
                    )
                    for jt in pending_joins[:6]:
                        try:
                            j_status, j_cid = await self._join_single_target(
                                client, jt.target, jt.display, log_fn
                            )
                            await self._post_join_verify_if_needed(
                                client,
                                j_status,
                                j_cid,
                                ctx,
                                auto_verify=auto_verify,
                                verify_timeout=10.0,
                                use_ai=True,
                                log_fn=log_fn,
                            )
                        except Exception as exc:
                            log_fn(f"智能签到加群 {jt.display} 跳过: {exc}")
                    # Try clicking a post-join confirm button or resend /start
                    refreshed = False
                    for msg in bot_msgs:
                        rm = getattr(msg, "reply_markup", None)
                        for row in (getattr(rm, "inline_keyboard", None) or []):
                            for btn in row or []:
                                lbl = str(getattr(btn, "text", "") or "").strip()
                                if lbl and getattr(btn, "callback_data", None) is not None and any(
                                    h in lbl.lower() for h in join_confirm_hints
                                ):
                                    await self._click_inline_callback(client, chat_id, msg, btn, log_fn, ctx=ctx)
                                    refreshed = True
                                    break
                            if refreshed:
                                break
                        if refreshed:
                            break
                    if not refreshed:
                        sent = await self._send_start_command(
                            client, chat_id, bot_username, ctx.get("current_start_param"), log_fn
                        )
                        if sent is not None:
                            ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                    await asyncio.sleep(settle_sleep)
                    continue

            # 5. In-chat verification challenge (math / AI image / direct verify button)
            if auto_verify:
                solved_challenge = False
                for msg in bot_msgs:
                    mid = int(getattr(msg, "id", 0) or 0)
                    if mid in tried_verify_ids:
                        continue
                    content = f"{getattr(msg, 'text', None) or ''}\n{getattr(msg, 'caption', None) or ''}".strip()
                    has_challenge = (
                        getattr(msg, "photo", None) is not None
                        or is_verification_message(msg)
                        or (content and solve_simple_math_expression(content) is not None)
                    )
                    if not has_challenge:
                        continue
                    tried_verify_ids.add(mid)
                    log_fn(f"智能签到检测到聊天验证题（第 {round_idx} 轮），自动处理中...")
                    if await self._solve_verification_message(
                        client,
                        chat_id,
                        msg,
                        extra_keywords=[],
                        use_ai=True,
                        ai_prompt="",
                        allow_pm_redirect=True,
                        log_fn=log_fn,
                    ):
                        solved_challenge = True
                        break
                if solved_challenge:
                    await asyncio.sleep(settle_sleep)
                    continue

            # 6. Click check-in button (custom hint first, then built-in check-in vocabulary)
            clicked_this_round = False
            search_hints = btn_hints_custom or list(default_btn_hints)
            for msg in bot_msgs:
                rm = getattr(msg, "reply_markup", None)
                if rm is None:
                    continue
                for row in (getattr(rm, "inline_keyboard", None) or []):
                    for btn in row or []:
                        lbl = str(getattr(btn, "text", "") or "").strip()
                        if not lbl:
                            continue
                        bl = lbl.lower()
                        if any(ex in bl for ex in confirm_exclude_hints):
                            continue
                        btn_key = f"inline:{getattr(msg, 'id', 0)}:{bl}"
                        if btn_key in clicked_btns:
                            continue
                        if not any(button_text_matches(h, lbl) for h in search_hints):
                            continue
                        cb_data = getattr(btn, "callback_data", None)
                        web_app = getattr(btn, "web_app", None)
                        web_url = getattr(web_app, "url", None) if web_app is not None else None
                        if cb_data is not None:
                            clicked_btns.add(btn_key)
                            log_fn(f"智能签到匹配到按钮「{lbl}」，自动点击...")
                            await self._click_inline_callback(client, chat_id, msg, btn, log_fn, ctx=ctx)
                            did_checkin_action = True
                            clicked_this_round = True
                            break
                        if web_url:
                            clicked_btns.add(btn_key)
                            ok_wa = await self._try_webapp_verification(
                                client,
                                chat_id,
                                msg,
                                lbl,
                                str(web_url),
                                log_fn,
                                ctx=ctx,
                                captcha_auto_solve=self._has_global_captcha_solver(),
                            )
                            if ok_wa:
                                await self._click_post_verify_confirm(client, chat_id, msg, [], log_fn, ctx=ctx)
                            did_checkin_action = True
                            clicked_this_round = True
                            break
                    if clicked_this_round:
                        break
                if clicked_this_round:
                    break

                for row in (getattr(rm, "keyboard", None) or []):
                    for btn in row or []:
                        lbl = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                        if not lbl:
                            continue
                        bl = lbl.lower()
                        if any(ex in bl for ex in confirm_exclude_hints):
                            continue
                        btn_key = f"reply:{bl}"
                        if btn_key in clicked_btns:
                            continue
                        if not any(button_text_matches(h, lbl) for h in search_hints):
                            continue
                        clicked_btns.add(btn_key)
                        log_fn(f"智能签到匹配到菜单按钮「{lbl}」，自动发送...")
                        sent = await self._call_tg_with_flood_retry(
                            lambda t=lbl: client.send_message(chat_id, t),
                            log_fn,
                            f"智能签到点击菜单 [{lbl}]",
                        )
                        if sent is not None:
                            ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                        did_checkin_action = True
                        clicked_this_round = True
                        break
                    if clicked_this_round:
                        break
                if clicked_this_round:
                    break

            if clicked_this_round:
                await asyncio.sleep(settle_sleep)
                continue

            # 7. Fallback command if no button matched yet
            if not did_checkin_action and not sent_command:
                fallback_cmd = action_hint or "/checkin"
                log_fn(f"智能签到未见签到按钮，尝试发送「{fallback_cmd}」...")
                sent = await self._call_tg_with_flood_retry(
                    lambda c=fallback_cmd: client.send_message(chat_id, c),
                    log_fn,
                    f"智能签到发送 {fallback_cmd}",
                )
                if sent is not None:
                    ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                sent_command = True
                did_checkin_action = True
                await asyncio.sleep(settle_sleep)
                continue

            if not settled_once:
                settled_once = True
                await asyncio.sleep(settle_sleep)
                continue
            break

        if did_checkin_action:
            verify_gate_cues = (
                "人机验证",
                "真人校验",
                "打开验证页",
                "安全验证",
                "请先完成验证",
                "请完成验证",
                "完成验证后",
                "点击下方按钮完成验证",
            )
            if last_seen_reply and any(cue in last_seen_reply for cue in verify_gate_cues):
                raise RuntimeError(
                    f"智能签到未通过：目标机器人仍停留在人机验证门禁（最新回复：{last_seen_reply[:140]}）"
                )
            _extract_reward(last_seen_reply)
            if custom_success_kws:
                raise RuntimeError(
                    f"智能签到已执行动作，但回复未命中成功关键词（最新回复：{last_seen_reply[:140] or '无'}）"
                )
            log_fn(
                f"智能签到动作已执行 ✓"
                + (f"（最新回复：{last_seen_reply[:120]}）" if last_seen_reply else "")
            )
            return

        raise RuntimeError(
            f"智能签到未能识别到签到按钮或有效回复（最新回复：{last_seen_reply[:140] or '无'}），可在「签到按钮/指令」中指定具体文字"
        )

    async def _execute_step(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
    ) -> None:
        (
            _ANTI_BOT_CAPTCHA_MARKERS,
            _render_wf_template,
            _split_lines_or_commas,
            _summarize_message,
            normalize_target_bots,
        ) = _wf_helpers()
        step_type = step["type"]

        if step_type == "smart_checkin":
            await self._execute_smart_checkin(client, step, ctx, log_fn)
            return

        if step_type == "wait":
            delay = parse_delay_seconds(step.get("seconds", "2"), default=2.0)
            if delay > 0:
                log_fn(f"等待 {delay:.1f} 秒...")
                await asyncio.sleep(delay)
            return

        if step_type == "switch_target":
            raw_target = str(step.get("target") or "").strip()
            if not raw_target:
                raise ValueError("「切换目标」节点未填写目标会话")
            if raw_target.lower() == "me":
                ctx["current_chat_id"] = "me"
                ctx["current_bot_username"] = None
                ctx["current_start_param"] = None
                ctx["last_sent_msg_id"] = 0
                ctx["last_callback_answer"] = ""
                tv = ctx.setdefault("trigger_vars", {})
                tv["target"] = "me"
                tv["chat_title"] = "收藏夹"
                log_fn("已切换后续目标为: 收藏夹 (me)")
                return
            parsed = parse_bot_url(raw_target)
            chat = await self._call_tg_with_flood_retry(
                lambda: client.get_chat(parsed.peer),
                log_fn,
                f"切换目标会话 {parsed.display}",
            )
            chat_id = getattr(chat, "id", parsed.peer)
            username = getattr(chat, "username", None) or parsed.username
            title = getattr(chat, "first_name", None) or getattr(chat, "title", None) or parsed.display
            ctx["current_chat_id"] = chat_id
            ctx["current_bot_username"] = username
            ctx["current_start_param"] = parsed.start_param
            ctx["last_sent_msg_id"] = 0
            ctx["last_callback_answer"] = ""
            tv = ctx.setdefault("trigger_vars", {})
            tv["target"] = parsed.display
            tv["chat_title"] = str(title or parsed.display)
            log_fn(f"已切换后续目标为: {title} ({parsed.display}, ID={chat_id})")
            if bool(step.get("auto_start", False)):
                sent = await self._send_start_command(
                    client, chat_id, username, parsed.start_param, log_fn
                )
                if sent is not None:
                    ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                wait_sec = max(0.0, min(float(step.get("wait_reply_seconds", 2) or 2), 30.0))
                if wait_sec > 0:
                    await asyncio.sleep(wait_sec)
            return

        if step_type == "condition":
            operator = str(step.get("operator") or "contains").strip().lower()
            tv = ctx.get("trigger_vars") or {}
            raw_kws = _render_wf_template(str(step.get("keywords") or "").strip(), tv)
            source_tpl = str(step.get("source_template") or "").strip()
            rendered_source = _render_wf_template(source_tpl, tv).strip() if source_tpl else ""
            on_match = str(step.get("on_match") or "stop_success").strip().lower()
            sample_parts: List[str] = []
            if rendered_source:
                sample_parts.append(rendered_source)
            for tv_key in ("last_reply", "text", "http_body"):
                val = tv.get(tv_key)
                if val and str(val) not in sample_parts:
                    sample_parts.append(str(val))
            if ctx.get("last_callback_answer"):
                sample_parts.append(str(ctx["last_callback_answer"]))
            if ctx.get("extracted_values"):
                sample_parts.extend(str(x) for x in ctx["extracted_values"])
            if not sample_parts:
                explicit_target = str(step.get("target") or "").strip()
                if explicit_target or ctx.get("current_chat_id") is not None:
                    chat_id, _ = await self._resolve_step_chat(client, explicit_target, ctx, log_fn)
                    recent = await self._fetch_recent_messages(client, chat_id, limit=4)
                    for m in recent:
                        if getattr(getattr(m, "from_user", None), "is_self", False):
                            continue
                        m_text = str(getattr(m, "text", None) or getattr(m, "caption", None) or "").strip()
                        if m_text:
                            sample_parts.append(m_text)
                            break
            haystack = rendered_source if rendered_source else "\n".join(sample_parts)
            haystack_lower = haystack.lower()
            matched = False
            if operator in ("gte", "lte", "gt", "lt", "eq_num"):
                lhs_src = rendered_source or (str(ctx["extracted_values"][-1]) if ctx.get("extracted_values") else haystack)
                lhs = _parse_numeric_value(lhs_src)
                rhs = _parse_numeric_value(raw_kws)
                if lhs is None or rhs is None:
                    matched = False
                    log_fn(f"数值条件无法解析数字（左值={lhs_src[:40]!r}, 阈值={raw_kws!r}），判定为 False")
                elif operator == "gte":
                    matched = lhs >= rhs
                elif operator == "lte":
                    matched = lhs <= rhs
                elif operator == "gt":
                    matched = lhs > rhs
                elif operator == "lt":
                    matched = lhs < rhs
                else:
                    matched = abs(lhs - rhs) < 1e-9
            elif operator == "regex":
                for pat in _split_lines_or_commas(raw_kws, split_commas=False):
                    try:
                        if re.search(pat, haystack, re.IGNORECASE):
                            matched = True
                            break
                    except re.error:
                        continue
            else:
                kw_list = _split_lines_or_commas(raw_kws, split_commas=True)
                has_any = any(kw.lower() in haystack_lower for kw in kw_list)
                matched = (not has_any) if operator == "not_contains" else has_any

            if has_explicit_branches(step):
                branch_target = resolve_condition_branch_target(step, matched)
                if branch_target:
                    ctx["next_step_id"] = branch_target
                    log_fn(f"条件{'命中 (True)' if matched else '未命中 (False)'}，已跳转至分支节点 {branch_target}")
                else:
                    ctx["stop_early"] = True
                    log_fn(f"条件{'命中 (True)' if matched else '未命中 (False)'}，该分支无后续节点，正常结束 ✓")
                return

            if on_match == "stop_success":
                if matched:
                    ctx["stop_early"] = True
                    log_fn("条件命中，已按策略提前结束后续步骤 ✓")
                else:
                    log_fn("条件未命中，继续执行后续步骤")
            else:
                if matched:
                    log_fn("条件满足，继续执行后续步骤")
                else:
                    ctx["stop_early"] = True
                    log_fn("条件不满足，已跳过后续步骤并结束 ✓")
            return

        if step_type == "set_var":
            var_name = sanitize_var_name(step.get("var_name"), default="")
            if not var_name:
                raise ValueError("「设置变量」节点变量名无效")
            tv = ctx.setdefault("trigger_vars", {})
            raw_tpl = str(step.get("value_template") if step.get("value_template") is not None else "{extracted}")
            rendered_val = _render_wf_template(raw_tpl, tv).strip()
            if bool(step.get("increment", False)):
                base_num = _parse_numeric_value(tv.get(f"var.{var_name}") or tv.get(var_name) or "0") or 0.0
                delta_num = _parse_numeric_value(rendered_val)
                if delta_num is None:
                    delta_num = 0.0
                final_val = _format_numeric_value(base_num + delta_num)
            else:
                final_val = rendered_val[:500]
            tv[var_name] = final_val
            tv[f"var.{var_name}"] = final_val
            if bool(step.get("persist_to_account", True)) and ctx.get("account_name"):
                update_account_var(str(ctx["account_name"]), var_name, final_val)
                log_fn(f"已持久化账号变量 {{var.{var_name}}} = {final_val[:80]} ✓")
            else:
                log_fn(f"已设置流程变量 {{{var_name}}} = {final_val[:80]} ✓")
            if _parse_numeric_value(final_val) is not None and not ctx.get("extracted_values"):
                ctx.setdefault("extracted_values", []).append(f"{var_name}={final_val}")
            return

        if step_type == "run_workflow":
            target_wf_id = str(step.get("target_workflow_id") or "").strip()
            if not target_wf_id:
                raise ValueError("「调用子工作流」节点缺少目标工作流 ID")
            call_stack = list(ctx.get("call_stack") or [])
            if target_wf_id in call_stack or len(call_stack) >= 3:
                raise RuntimeError("检测到工作流循环调用或嵌套层级超过 3 层，已中止")
            child_wf = self.get_workflow(target_wf_id) if hasattr(self, "get_workflow") else None
            if not child_wf:
                raise RuntimeError(f"目标子工作流 {target_wf_id} 不存在")

            pass_spec = str(step.get("pass_vars") if step.get("pass_vars") is not None else "*").strip()
            parent_vars = ctx.get("trigger_vars") or {}
            child_vars: Dict[str, str] = {}
            if not pass_spec or pass_spec == "*":
                for k, v in parent_vars.items():
                    if v is not None and str(v) != "":
                        child_vars[str(k)] = str(v)
            else:
                for key_raw in _split_lines_or_commas(pass_spec):
                    k = key_raw.strip()
                    if k in parent_vars:
                        child_vars[k] = str(parent_vars[k])

            acc_name = str(ctx.get("account_name") or "")
            if bool(step.get("wait_completion", True)):
                child_steps = self._order_steps_from_graph(child_wf)
                log_fn(f"正在同步执行子工作流「{child_wf.get('name') or target_wf_id}」...")
                ok_c, err_c, _cnt_c, ext_c = await self._execute_for_account(
                    account_name=acc_name,
                    workflow=child_wf,
                    steps=child_steps,
                    log_fn=lambda m, cname=(child_wf.get("name") or target_wf_id): log_fn(f"[子:{cname}] {m}"),
                    extra_vars=child_vars,
                    _call_stack=call_stack + [target_wf_id],
                    _reuse_client=client,
                )
                if ext_c:
                    ctx.setdefault("extracted_values", []).append(ext_c)
                    ctx.setdefault("trigger_vars", {})["extracted"] = ext_c
                if not ok_c:
                    raise RuntimeError(f"子工作流「{child_wf.get('name') or target_wf_id}」执行失败: {err_c}")
                log_fn(f"子工作流「{child_wf.get('name') or target_wf_id}」执行完成 ✓")
            else:
                if hasattr(self, "is_workflow_running") and self.is_workflow_running(target_wf_id):
                    log_fn(f"子工作流「{child_wf.get('name') or target_wf_id}」已在运行中，跳过异步重复触发")
                else:
                    await self.start_workflow_run(
                        target_wf_id,
                        account_names=[acc_name] if acc_name else None,
                        extra_vars=child_vars,
                    )
                    log_fn(f"已异步触发子工作流「{child_wf.get('name') or target_wf_id}」✓")
            return

        if step_type == "start_bot":
            parsed = parse_bot_url(step["bot_url"])
            chat = await self._call_tg_with_flood_retry(
                lambda: client.get_chat(parsed.peer),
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

            wait_reply = float(step.get("wait_reply_seconds", 3) or 0)
            if wait_reply > 0:
                await asyncio.sleep(wait_reply)
                try:
                    recent = await self._fetch_recent_messages(client, chat_id, limit=3)
                    for msg in recent:
                        from_user = getattr(msg, "from_user", None)
                        if not getattr(from_user, "is_self", False):
                            summary = _summarize_message(msg)
                            if summary:
                                log_fn(f"机器人回复: {summary}")
                            break
                except Exception:
                    pass
            return

        if step_type == "join_chat":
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
            return

        if step_type == "auto_join_required":
            chat_id, bot_username = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            exclude = [bot_username] if bot_username else []
            wait_timeout = float(step.get("wait_timeout", 10) or 10)
            deadline = time.perf_counter() + max(wait_timeout, 1.0)
            discovered = []

            while True:
                recent = await self._fetch_recent_messages(client, chat_id, limit=5)
                seen_keys: set[str] = set()
                for msg in recent:
                    from_user = getattr(msg, "from_user", None)
                    if getattr(from_user, "is_self", False):
                        continue
                    for item in extract_join_targets_from_message(msg, exclude_usernames=exclude):
                        if item.dedupe_key not in seen_keys:
                            seen_keys.add(item.dedupe_key)
                            discovered.append(item)
                if discovered or time.perf_counter() >= deadline:
                    break
                await asyncio.sleep(1.0)

            max_joins = int(step.get("max_joins", 10) or 10)
            discovered = discovered[:max_joins]
            if not discovered:
                log_fn("未在机器人最新回复中检测到需要加入的群组/频道链接，跳过加群")
            else:
                log_fn(
                    f"从机器人回复中识别到 {len(discovered)} 个群组/频道: "
                    + ", ".join(item.display for item in discovered)
                )
                ignore_errors = bool(step.get("ignore_errors", True))
                auto_verify = bool(step.get("auto_verify_group", True))
                verify_timeout = float(step.get("verify_timeout", 12) or 12)
                use_ai = bool(step.get("use_ai_verify", True))
                for idx, item in enumerate(discovered):
                    try:
                        join_status, joined_chat_id = await self._join_single_target(
                            client, item.target, item.display, log_fn
                        )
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
                                    chat_title=item.display,
                                    chat_username=str(getattr(item, "username", "") or ""),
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
                        log_fn(f"自动加入 {item.display} 失败: {exc}")
                        if not ignore_errors:
                            raise
                    if idx < len(discovered) - 1:
                        gap = parse_delay_seconds(step.get("join_interval", "1-3"), default=1.5)
                        if gap > 0:
                            await asyncio.sleep(gap)

                verify_btn = str(step.get("verify_button_text") or "").strip()
                verified_by_btn = False
                if verify_btn:
                    log_fn(f"加群完成，尝试点击验证按钮「{verify_btn}」...")
                    verified_by_btn = await self._click_button_in_chat(
                        client,
                        chat_id,
                        verify_btn,
                        wait_timeout=8.0,
                        log_fn=log_fn,
                    )
                    if not verified_by_btn:
                        log_fn(f"未找到验证按钮「{verify_btn}」")
                if not verified_by_btn and step.get("resend_start_after_join"):
                    log_fn("加群完成，重新发送 /start 刷新机器人状态...")
                    sent = await self._send_start_command(
                        client,
                        chat_id,
                        bot_username,
                        ctx.get("current_start_param"),
                        log_fn,
                    )
                    if sent is not None:
                        ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                    await asyncio.sleep(2.0)
            return

        if step_type == "verify_group":
            # Prefer current bot chat if user is in a bot flow; fall back to last joined group
            prefer_joined = ctx.get("current_chat_id") is None
            chat_id, _ = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn, prefer_joined=prefer_joined
            )
            raw_kw = str(step.get("verify_keywords") or "")
            extra_kw = [k.strip() for k in raw_kw.replace("，", ",").split(",") if k.strip()]
            wait_timeout = float(step.get("wait_timeout", 12) or 12)
            use_ai = bool(step.get("use_ai", True))
            ai_prompt = str(step.get("ai_prompt") or "").strip()
            optional = bool(step.get("optional", True))

            solved = await self._verify_group_challenge(
                client,
                chat_id,
                ctx,
                wait_timeout=wait_timeout,
                extra_keywords=extra_kw,
                use_ai=use_ai,
                ai_prompt=ai_prompt,
                log_fn=log_fn,
            )
            if not solved:
                if optional:
                    log_fn("未检测到需要处理的验证消息，跳过")
                else:
                    raise RuntimeError(f"在 {wait_timeout:g} 秒内未能完成智能验证")
            return

        if step_type == "check_result":
            chat_id, _ = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            def _split_kw(raw_str: Any) -> List[str]:
                parts = str(raw_str or "").replace("，", ",").replace("\n", ",").split(",")
                return [p.strip() for p in parts if p.strip()]

            success_kws = _split_kw(step.get("success_keywords"))
            failure_kws = _split_kw(step.get("failure_keywords"))
            if not success_kws and not failure_kws:
                success_kws = [
                    "签到成功",
                    "已签到",
                    "已经签到",
                    "已签过",
                    "今日已签",
                    "今天已经签",
                    "明天再来",
                    "打卡成功",
                    "领取成功",
                    "获得",
                    "积分",
                    "金币",
                    "成功",
                    "验证成功",
                ]
                failure_kws = ["失败", "错误", "封禁", "黑名单", "上限"]
            wait_timeout = float(step.get("wait_timeout", 8) or 8)
            deadline = time.perf_counter() + max(wait_timeout, 1.0)
            min_msg_id = int(ctx.get("last_sent_msg_id") or 0)
            last_seen_reply = ""
            tried_gate_ids: set[int] = set()

            while True:
                texts_to_check: List[str] = []
                cb_toast = str(ctx.get("last_callback_answer") or "").strip()
                if cb_toast:
                    texts_to_check.append(cb_toast)
                fresh_msgs: List[Any] = []
                try:
                    recent = await self._fetch_recent_messages(client, chat_id, limit=6)
                    fresh = [m for m in recent if (getattr(m, "id", 0) or 0) >= min_msg_id]
                    fresh_msgs = fresh or recent
                    for msg in fresh_msgs:
                        if getattr(getattr(msg, "from_user", None), "is_self", False):
                            continue
                        content = f"{getattr(msg, 'text', None) or ''} {getattr(msg, 'caption', None) or ''}".strip()
                        if content:
                            texts_to_check.append(content)
                except Exception:
                    pass

                if await self._try_auto_pass_verify_gate_messages(
                    client,
                    chat_id,
                    fresh_msgs,
                    tried_gate_ids,
                    log_fn,
                    ctx=ctx,
                    reason_hint="完成后再校验结果",
                ):
                    deadline = max(deadline, time.perf_counter() + 6.0)
                    continue

                if texts_to_check:
                    last_seen_reply = texts_to_check[0]

                joined_raw = "\n".join(texts_to_check)
                joined_text = joined_raw.lower()
                extract_pattern = str(step.get("extract_regex") or "").strip()

                def _try_extract(raw_text: str) -> None:
                    if not extract_pattern or not raw_text:
                        return
                    try:
                        m = re.search(extract_pattern, raw_text)
                        if m:
                            val = (m.group(1) if m.groups() else m.group(0)).strip()
                            if val:
                                ctx.setdefault("extracted_values", []).append(val)
                                tv = ctx.setdefault("trigger_vars", {})
                                tv["extracted"] = ", ".join(ctx["extracted_values"])
                                save_var = sanitize_var_name(step.get("save_as"), default="")
                                if save_var:
                                    tv[save_var] = val
                                    log_fn(f"提取结果: {val} (已存入变量 {{{save_var}}})")
                                else:
                                    log_fn(f"提取结果: {val}")
                                if bool(step.get("save_to_vault", False)):
                                    from backend.services.loot_vault import record_loot_from_workflow

                                    record_loot_from_workflow(
                                        value=val,
                                        category=str(step.get("vault_category") or "voucher"),
                                        workflow_id=str(ctx.get("workflow_id") or ""),
                                        workflow_name=str(ctx.get("workflow_name") or ""),
                                        account_name=str(ctx.get("account_name") or ""),
                                        source_target=str(tv.get("target") or ""),
                                        note=raw_text[:200],
                                        expire_days=int(step.get("vault_expire_days") or 0),
                                    )
                                    log_fn("已存入战利品库 ✓")
                    except re.error:
                        pass

                if last_seen_reply:
                    tv = ctx.setdefault("trigger_vars", {})
                    tv["last_reply"] = last_seen_reply
                    if ctx.get("trigger_message") is None or not tv.get("text"):
                        tv["text"] = last_seen_reply

                for fkw in failure_kws:
                    if fkw.lower() in joined_text:
                        raise RuntimeError(f"结果验证失败，命中失败关键词「{fkw}」: {last_seen_reply[:120]}")

                if success_kws:
                    for skw in success_kws:
                        if skw.lower() in joined_text:
                            _try_extract(joined_raw)
                            ctx["last_callback_answer"] = ""
                            log_fn(f"结果验证通过，命中成功关键词「{skw}」✓")
                            return
                else:
                    if last_seen_reply or time.perf_counter() >= deadline:
                        _try_extract(joined_raw)
                        ctx["last_callback_answer"] = ""
                        log_fn(f"结果验证完成，最新回复: {last_seen_reply[:120] or '无'}")
                        return

                if time.perf_counter() >= deadline:
                    raise RuntimeError(
                        f"结果验证失败，在 {wait_timeout:g} 秒内未收到包含「{', '.join(success_kws)}」的回复"
                        + (f"（最后回复: {last_seen_reply[:80]}）" if last_seen_reply else "")
                    )
                await asyncio.sleep(1.0)

        if step_type == "send_message":
            raw_target = str(step.get("target") or "").strip()
            if raw_target.lower() == "me":
                chat_id = "me"
            else:
                chat_id, _ = await self._resolve_step_chat(
                    client, raw_target, ctx, log_fn
                )
            trigger_vars = ctx.get("trigger_vars") or {}
            text = _render_wf_template(str(step["text"]), trigger_vars)
            send_kwargs: Dict[str, Any] = {}
            trigger_msg = ctx.get("trigger_message")
            if bool(step.get("reply_to_trigger", False)) and trigger_msg is not None:
                trig_id = getattr(trigger_msg, "id", None)
                if trig_id:
                    send_kwargs["reply_to_message_id"] = int(trig_id)
            try:
                from backend.services.anti_ban import maybe_humanize_typing
                from backend.services.config import get_config_service

                await maybe_humanize_typing(
                    client,
                    chat_id,
                    enabled=bool(get_config_service().get_global_settings().get("humanize_typing", False)),
                )
            except Exception:
                pass
            if send_kwargs:
                try:
                    sent = await self._call_tg_with_flood_retry(
                        lambda: client.send_message(chat_id, text, **send_kwargs),
                        log_fn,
                        f"发送消息「{text[:30]}」",
                    )
                except TypeError:
                    sent = await self._call_tg_with_flood_retry(
                        lambda: client.send_message(chat_id, text),
                        log_fn,
                        f"发送消息「{text[:30]}」",
                    )
            else:
                sent = await self._call_tg_with_flood_retry(
                    lambda: client.send_message(chat_id, text),
                    log_fn,
                    f"发送消息「{text[:30]}」",
                )
            if sent is not None:
                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                ctx["last_sent_chat_id"] = chat_id
            log_fn(f"已发送消息: {text}")
            wait_reply = float(step.get("wait_reply_seconds", 2) or 0)
            if wait_reply > 0 and chat_id != "me":
                await asyncio.sleep(wait_reply)
                try:
                    recent = await self._fetch_recent_messages(client, chat_id, limit=4)
                    min_id = int(ctx.get("last_sent_msg_id") or 0)
                    fresh_recent = [m for m in recent if (getattr(m, "id", 0) or 0) > min_id] if min_id > 0 else recent
                    if await self._try_auto_pass_verify_gate_messages(
                        client,
                        chat_id,
                        fresh_recent,
                        set(),
                        log_fn,
                        ctx=ctx,
                        reason_hint="发送消息后自动过验证",
                    ):
                        recent = await self._fetch_recent_messages(client, chat_id, limit=4)
                        fresh_recent = [m for m in recent if (getattr(m, "id", 0) or 0) > min_id] if min_id > 0 else recent
                    for msg in fresh_recent:
                        from_user = getattr(msg, "from_user", None)
                        if not getattr(from_user, "is_self", False):
                            summary = _summarize_message(msg)
                            if summary:
                                tv = ctx.setdefault("trigger_vars", {})
                                tv["last_reply"] = summary
                                if ctx.get("trigger_message") is None or not tv.get("text"):
                                    tv["text"] = summary
                                log_fn(f"收到回复: {summary}")
                            break
                except Exception:
                    pass
            return

        if step_type == "forward_message":
            target_chat_raw = str(step.get("target_chat") or "").strip()
            target_peer = await self._resolve_peer_or_me(client, target_chat_raw, log_fn)
            trigger_msg = ctx.get("trigger_message")
            trigger_vars = ctx.get("trigger_vars") or {}
            fwd_mode = str(step.get("mode") or "forward").strip().lower()
            prefix = _render_wf_template(str(step.get("copy_prefix") or "").strip(), trigger_vars)

            if trigger_msg is not None:
                from_chat = getattr(getattr(trigger_msg, "chat", None), "id", None) or ctx.get("current_chat_id")
                msg_id = int(getattr(trigger_msg, "id", 0) or 0)
                if fwd_mode == "copy":
                    raw_body = trigger_vars.get("text") or str(
                        getattr(trigger_msg, "text", None) or getattr(trigger_msg, "caption", None) or ""
                    )
                    if prefix or not hasattr(client, "copy_message"):
                        body = f"{prefix}\n{raw_body}".strip() if prefix else raw_body
                        if not body:
                            body = "[媒体消息]"
                        await self._call_tg_with_flood_retry(
                            lambda: client.send_message(target_peer, body[:4096]),
                            log_fn,
                            f"复制发送到 {target_chat_raw}",
                        )
                    else:
                        await self._call_tg_with_flood_retry(
                            lambda: client.copy_message(target_peer, from_chat, msg_id),
                            log_fn,
                            f"复制消息到 {target_chat_raw}",
                        )
                else:
                    await self._call_tg_with_flood_retry(
                        lambda: client.forward_messages(target_peer, from_chat, msg_id),
                        log_fn,
                        f"转发消息到 {target_chat_raw}",
                    )
                log_fn(f"已{'复制' if fwd_mode == 'copy' else '转发'}触发消息到 {target_chat_raw} ✓")
                return

            # Fallback when used in scheduled/manual workflow: forward latest non-self message from current chat
            src_chat = ctx.get("current_chat_id")
            if src_chat is None:
                raise RuntimeError("「转发消息」缺少可转发的来源会话")
            recent = await self._fetch_recent_messages(client, src_chat, limit=3)
            target_msg = next(
                (m for m in recent if not getattr(getattr(m, "from_user", None), "is_self", False)),
                recent[0] if recent else None,
            )
            if target_msg is None:
                raise RuntimeError("来源会话中没有可转发的消息")
            msg_id = int(getattr(target_msg, "id", 0) or 0)
            if fwd_mode == "copy":
                body_text = str(getattr(target_msg, "text", None) or getattr(target_msg, "caption", None) or "")
                composed = f"{prefix}\n{body_text}".strip() if prefix else body_text
                await self._call_tg_with_flood_retry(
                    lambda: client.send_message(target_peer, composed[:4096] or "[消息]"),
                    log_fn,
                    f"复制发送到 {target_chat_raw}",
                )
            else:
                await self._call_tg_with_flood_retry(
                    lambda: client.forward_messages(target_peer, src_chat, msg_id),
                    log_fn,
                    f"转发消息到 {target_chat_raw}",
                )
            log_fn(f"已转发消息 #{msg_id} 到 {target_chat_raw} ✓")
            return

        if step_type == "push_notify":
            from backend.services.config import get_config_service
            from backend.services.push_notifications import send_system_notification

            trigger_vars = dict(ctx.get("trigger_vars") or {})
            if ctx.get("extracted_values"):
                trigger_vars["extracted"] = " | ".join(ctx["extracted_values"])
            title = _render_wf_template(
                str(step.get("title") or "TG-SignPulse 通知"), trigger_vars
            )
            body = _render_wf_template(
                str(step.get("body") or "{text}"), trigger_vars
            )
            url = trigger_vars.get("url", "") if bool(step.get("include_url", True)) else ""
            ch = str(step.get("channel") or "default").strip().lower()
            ch_override = None if ch == "default" else ch
            global_settings = get_config_service().get_global_settings()
            try:
                await send_system_notification(
                    global_settings,
                    title=title,
                    body=body,
                    url=url,
                    channel_override=ch_override,
                )
                log_fn(f"已推送通知（渠道: {ch}）: {title} ✓")
            except (ValueError, RuntimeError) as exc:
                if ch == "default" and "未配置" in str(exc) and hasattr(client, "send_message"):
                    fallback_msg = f"🔔 {title}\n{body}" + (f"\n{url}" if url else "")
                    await self._call_tg_with_flood_retry(
                        lambda: client.send_message("me", fallback_msg[:4096]),
                        log_fn,
                        "降级推送到收藏夹 (me)",
                    )
                    log_fn(f"未配置外部推送渠道，已降级发送到 Telegram 收藏夹 (me): {title} ✓")
                else:
                    raise
            return

        if step_type == "reply_message":
            trigger_msg = ctx.get("trigger_message")
            chat_id = ctx.get("current_chat_id")
            if trigger_msg is not None and chat_id is None:
                chat_id = getattr(getattr(trigger_msg, "chat", None), "id", None)
            if chat_id is None:
                raise RuntimeError("「快捷回复」缺少目标会话")
            trigger_vars = ctx.get("trigger_vars") or {}
            text = _render_wf_template(str(step["text"]), trigger_vars).strip()
            if not text:
                raise RuntimeError("「快捷回复」渲染后内容为空")
            reply_id = (
                int(getattr(trigger_msg, "id", 0) or 0)
                if bool(step.get("quote_trigger", True)) and trigger_msg is not None
                else 0
            )
            try:
                from backend.services.anti_ban import maybe_humanize_typing
                from backend.services.config import get_config_service

                await maybe_humanize_typing(
                    client,
                    chat_id,
                    enabled=bool(get_config_service().get_global_settings().get("humanize_typing", False)),
                )
            except Exception:
                pass
            if reply_id:
                try:
                    sent = await self._call_tg_with_flood_retry(
                        lambda: client.send_message(chat_id, text, reply_to_message_id=reply_id),
                        log_fn,
                        f"快捷回复「{text[:30]}」",
                    )
                except TypeError:
                    sent = await self._call_tg_with_flood_retry(
                        lambda: client.send_message(chat_id, text),
                        log_fn,
                        f"快捷回复「{text[:30]}」",
                    )
            else:
                sent = await self._call_tg_with_flood_retry(
                    lambda: client.send_message(chat_id, text),
                    log_fn,
                    f"快捷回复「{text[:30]}」",
                )
            if sent is not None:
                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                ctx["last_sent_chat_id"] = chat_id
            log_fn(f"已快捷回复: {text[:80]} ✓")
            return

        if step_type == "ai_reply":
            ai_tools = self._get_ai_tools()
            if ai_tools is None:
                raise RuntimeError("「AI 处理」需要先在系统设置中配置 OpenAI 兼容 API Key")
            trigger_vars = ctx.get("trigger_vars") or {}
            raw_prompt = str(step.get("prompt") or "")
            prompt = _render_wf_template(raw_prompt, trigger_vars)
            prompt_has_interpolated_vars = raw_prompt != prompt
            source_text = str(
                trigger_vars.get("last_reply")
                or trigger_vars.get("text")
                or trigger_vars.get("http_body")
                or ""
            ).strip()
            cur_chat = ctx.get("current_chat_id")
            me_id = getattr(ctx.get("me"), "id", None)
            is_saved_messages = cur_chat == "me" or (me_id is not None and cur_chat == me_id)
            if not source_text and not prompt_has_interpolated_vars and cur_chat is not None and not is_saved_messages:
                recent = await self._fetch_recent_messages(client, cur_chat, limit=2)
                if recent:
                    source_text = str(
                        getattr(recent[0], "text", None) or getattr(recent[0], "caption", None) or ""
                    )
            if prompt_has_interpolated_vars:
                sys_instruction = "你是一个简洁准确的中文助手，严格按照用户指令生成输出内容。"
                user_content = prompt
                full_prompt = prompt
            else:
                sys_instruction = prompt or "请简洁处理以下内容"
                user_content = source_text or prompt
                full_prompt = f"{prompt}\n\n消息内容：\n{source_text}" if source_text else prompt
            ai_result = ""
            if hasattr(ai_tools, "get_reply"):
                import inspect

                sig = inspect.signature(ai_tools.get_reply)
                pos_params = [
                    p
                    for p in sig.parameters.values()
                    if p.name != "self"
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(pos_params) >= 2:
                    ai_result = str(
                        await ai_tools.get_reply(sys_instruction, user_content) or ""
                    ).strip()
                else:
                    ai_result = str(await ai_tools.get_reply(full_prompt) or "").strip()
            elif hasattr(ai_tools, "chat"):
                ai_result = str(await ai_tools.chat(full_prompt) or "").strip()
            else:
                raise RuntimeError("AI 工具实例不支持文本生成方法")
            if not ai_result:
                raise RuntimeError("AI 返回空内容")

            ctx.setdefault("extracted_values", []).append(ai_result[:120])
            action = str(step.get("action") or "push").strip().lower()
            if action == "reply":
                chat_id = ctx.get("current_chat_id")
                if chat_id is None:
                    raise RuntimeError("「AI 处理」回复缺少目标会话")
                trigger_msg = ctx.get("trigger_message")
                reply_id = (
                    int(getattr(trigger_msg, "id", 0) or 0)
                    if bool(step.get("quote_trigger", True)) and trigger_msg is not None
                    else 0
                )
                try:
                    from backend.services.anti_ban import maybe_humanize_typing
                    from backend.services.config import get_config_service

                    await maybe_humanize_typing(
                        client,
                        chat_id,
                        enabled=bool(get_config_service().get_global_settings().get("humanize_typing", False)),
                    )
                except Exception:
                    pass
                if reply_id:
                    try:
                        await self._call_tg_with_flood_retry(
                            lambda: client.send_message(chat_id, ai_result[:4096], reply_to_message_id=reply_id),
                            log_fn,
                            "AI 回复消息",
                        )
                    except TypeError:
                        await self._call_tg_with_flood_retry(
                            lambda: client.send_message(chat_id, ai_result[:4096]),
                            log_fn,
                            "AI 回复消息",
                        )
                else:
                    await self._call_tg_with_flood_retry(
                        lambda: client.send_message(chat_id, ai_result[:4096]),
                        log_fn,
                        "AI 回复消息",
                    )
                log_fn(f"AI 已生成并回复: {ai_result[:80]} ✓")
            elif action == "forward":
                target_chat_raw = str(step.get("target_chat") or "me").strip()
                target_peer = await self._resolve_peer_or_me(client, target_chat_raw, log_fn)
                await self._call_tg_with_flood_retry(
                    lambda: client.send_message(target_peer, ai_result[:4096]),
                    log_fn,
                    f"AI 发送结果到 {target_chat_raw}",
                )
                log_fn(f"AI 已发送处理结果到 {target_chat_raw} ✓")
            else:
                from backend.services.config import get_config_service
                from backend.services.push_notifications import send_system_notification

                await send_system_notification(
                    get_config_service().get_global_settings(),
                    title=f"AI 监控摘要 · {trigger_vars.get('chat_title') or 'TG-SignPulse'}",
                    body=ai_result,
                    url=trigger_vars.get("url", ""),
                )
                log_fn(f"AI 已生成并推送通知: {ai_result[:80]} ✓")
            return

        if step_type == "http_request":
            trigger_vars = ctx.setdefault("trigger_vars", {})
            method = str(step.get("method") or "POST").strip().upper()
            url = _render_wf_template(str(step.get("url") or "").strip(), trigger_vars)

            headers_raw = _render_wf_template(str(step.get("headers") or "").strip(), trigger_vars)
            req_headers: Dict[str, str] = {}
            if headers_raw:
                if headers_raw.startswith("{"):
                    try:
                        parsed_h = json.loads(headers_raw)
                        if isinstance(parsed_h, dict):
                            req_headers = {str(k): str(v) for k, v in parsed_h.items()}
                    except Exception:
                        pass
                else:
                    for line in headers_raw.splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            if k.strip():
                                req_headers[k.strip()] = v.strip()

            body_raw = _render_wf_template(str(step.get("body") or "").strip(), trigger_vars)
            timeout = max(1, min(int(step.get("timeout", 10) or 10), 30))
            req_json: Any = None
            req_content: Optional[bytes] = None
            if method != "GET" and body_raw:
                if body_raw.startswith("{") or body_raw.startswith("["):
                    try:
                        req_json = json.loads(body_raw)
                    except Exception:
                        req_content = body_raw.encode("utf-8")
                else:
                    req_content = body_raw.encode("utf-8")

            resp_headers: Dict[str, str] = {}
            raw_set_cookies: List[str] = []
            raw_step_tpl = f"{step.get('url') or ''} {step.get('headers') or ''} {step.get('body') or ''}"
            uses_webapp_clearance = any(
                marker in raw_step_tpl
                for marker in ("webapp.cookies", "webapp.cf_clearance", "_cookies}", "_cf_clearance}")
            )
            http_proxy = str(ctx.get("webapp_proxy") or "").strip() if uses_webapp_clearance else ""
            fetch_kwargs: Dict[str, Any] = {
                "headers": req_headers,
                "json_body": req_json,
                "content": req_content,
                "timeout": timeout,
                "max_bytes": 262144,
                "max_redirects": 0,
                "response_headers_out": resp_headers,
                "set_cookies_out": raw_set_cookies,
            }
            if http_proxy:
                fetch_kwargs["proxy"] = http_proxy
            status_code, full_resp_text, _ = await safe_fetch_bounded(
                method,
                url,
                **fetch_kwargs,
            )

            resp_text = (full_resp_text or "")[:4000]
            trigger_vars["http_status"] = str(status_code)
            trigger_vars["http_body"] = resp_text[:1000]
            cookie_map = parse_set_cookie_pairs(raw_set_cookies)
            save_var = sanitize_var_name(step.get("save_as"), default="http_value")
            if cookie_map:
                cookie_header = "; ".join(f"{ck}={cv}" for ck, cv in cookie_map.items())
                trigger_vars["http_cookies"] = cookie_header
                trigger_vars[f"{save_var}_cookies"] = cookie_header

            expect = str(step.get("expect_status") or "2xx").strip().lower()
            status_ok = False
            if expect == "any":
                status_ok = True
            elif expect == "2xx":
                status_ok = 200 <= status_code < 300
            else:
                allowed = {s.strip() for s in expect.replace("，", ",").split(",") if s.strip()}
                status_ok = str(status_code) in allowed
            if not status_ok:
                raise RuntimeError(f"外部接口返回非预期状态码 HTTP {status_code}: {resp_text[:160]}")

            extract_path = str(step.get("extract_path") or "").strip()
            extracted_val = ""
            if extract_path:
                ep_low = extract_path.lower()
                if ep_low.startswith("header:"):
                    hdr_name = extract_path.split(":", 1)[1].strip().lower()
                    extracted_val = resp_headers.get(hdr_name, "").strip()
                elif ep_low.startswith("cookie:"):
                    ck_name = extract_path.split(":", 1)[1].strip()
                    extracted_val = cookie_map.get(ck_name, "").strip()
                else:
                    is_json_resp = False
                    try:
                        parsed_json = json.loads(full_resp_text)
                        is_json_resp = True
                        extracted_val = extract_json_path(parsed_json, extract_path)
                    except Exception:
                        extracted_val = ""
                    if not extracted_val and not is_json_resp:
                        try:
                            from backend.utils.url_safety import validate_safe_regex

                            validate_safe_regex(extract_path)
                            m = re.search(extract_path, resp_text)
                            if m:
                                extracted_val = (m.group(1) if m.groups() else m.group(0)).strip()
                        except (re.error, ValueError):
                            pass
            if extracted_val:
                trigger_vars[save_var] = extracted_val
                ctx.setdefault("extracted_values", []).append(extracted_val)
                trigger_vars["extracted"] = ", ".join(ctx["extracted_values"])
                log_fn(f"HTTP {method} {status_code} ✓ 提取 {{{save_var}}} = {extracted_val[:80]}")
            else:
                log_fn(f"HTTP {method} {status_code} ✓ ({resp_text[:80]})")
            return

        if step_type == "open_webapp":
            chat_id, _ = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            trigger_vars = ctx.setdefault("trigger_vars", {})
            button_text = str(step.get("button_text") or "").strip()
            button_candidates = _split_lines_or_commas(button_text)
            confirm_btn_raw = str(step.get("confirm_button_text") or "").strip()
            confirm_candidates = _split_lines_or_commas(confirm_btn_raw)
            optional_webapp = bool(step.get("optional", False))
            direct_url = _render_wf_template(str(step.get("webapp_url") or "").strip(), trigger_vars)
            save_as = sanitize_var_name(step.get("save_as"), default="webapp")
            fetch_page = bool(step.get("fetch_page", True))
            wait_timeout = float(step.get("wait_timeout", 12) or 12)
            captcha_auto = bool(step.get("captcha_auto_solve", False))
            post_click_text = _render_wf_template(
                str(step.get("post_click_text") or "").strip(), trigger_vars
            )
            post_click_selector = str(step.get("post_click_selector") or "").strip()
            raw_actions = step.get("actions")
            rendered_actions: List[Dict[str, Any]] = []
            if isinstance(raw_actions, list):
                for raw_act in raw_actions[:10]:
                    if not isinstance(raw_act, dict):
                        continue
                    rendered_actions.append(
                        {
                            "type": str(raw_act.get("type") or "").strip().lower(),
                            "value": _render_wf_template(str(raw_act.get("value") or "").strip(), trigger_vars),
                            "json_path": str(raw_act.get("json_path") or "").strip(),
                            "save_as": str(raw_act.get("save_as") or "").strip(),
                            "optional": bool(raw_act.get("optional", True)),
                        }
                    )

            matched_msg = None
            matched_label = (button_candidates[0] if button_candidates else button_text) or "Mini App"
            matched_url = direct_url

            if not matched_url:
                deadline = time.perf_counter() + wait_timeout
                min_msg_id = int(ctx.get("last_sent_msg_id") or 0)
                while True:
                    messages = await self._fetch_recent_messages(client, chat_id, limit=8)
                    ordered = [m for m in messages if (getattr(m, "id", 0) or 0) >= min_msg_id] or messages
                    for msg in ordered:
                        btns = extract_webapp_buttons_from_message(msg)
                        for lbl, wurl in btns:
                            if not button_candidates or any(
                                button_text_matches(kw, lbl) for kw in button_candidates
                            ):
                                matched_msg = msg
                                matched_label = lbl
                                matched_url = wurl
                                break
                        if matched_url:
                            break
                    if matched_url or time.perf_counter() >= deadline:
                        break
                    await asyncio.sleep(1.0)

            if not matched_url:
                if optional_webapp:
                    log_fn(
                        f"未检测到小程序验证按钮{f'「{button_text}」' if button_text else ''}（可能已验证过），已自动跳过 ✓"
                    )
                    return
                raise RuntimeError(
                    f"未在最近消息中找到小程序按钮{f'「{button_text}」' if button_text else ''}"
                )

            ok_web = await self._try_webapp_verification(
                client,
                chat_id,
                matched_msg,
                matched_label,
                matched_url,
                log_fn,
                ctx=ctx,
                save_as=save_as,
                fetch_page=fetch_page,
                captcha_auto_solve=captcha_auto,
                post_click_text=post_click_text,
                post_click_selector=post_click_selector,
                actions=rendered_actions or None,
            )
            if not ok_web:
                raise RuntimeError(f"打开小程序「{matched_label}」验证未通过")

            if bool(step.get("save_to_vault", False)):
                vault_val = ""
                if ctx.get("extracted_values"):
                    vault_val = str(ctx["extracted_values"][-1]).strip()
                elif trigger_vars.get("webapp.page_text"):
                    vault_val = str(trigger_vars["webapp.page_text"]).strip()[:300]
                if vault_val:
                    from backend.services.loot_vault import record_loot_from_workflow

                    record_loot_from_workflow(
                        value=vault_val,
                        category=str(step.get("vault_category") or "voucher"),
                        workflow_id=str(ctx.get("workflow_id") or ""),
                        workflow_name=str(ctx.get("workflow_name") or ""),
                        account_name=str(ctx.get("account_name") or ""),
                        source_target=str(trigger_vars.get("target") or ""),
                        note=matched_label,
                        expire_days=int(step.get("vault_expire_days") or 0),
                    )
                    log_fn("已将小程序提取结果存入战利品库 ✓")

            # After Mini App verification succeeds, click the Bot's confirmation button
            # (auto-detecting common buttons like "✅ 已验证，继续" even when left blank).
            await self._click_post_verify_confirm(
                client,
                chat_id,
                matched_msg,
                confirm_candidates,
                log_fn,
                ctx=ctx,
            )
            return

        if step_type == "click_button":
            button_text = str(step["button_text"])
            candidates = _split_lines_or_commas(button_text) or [button_text]
            wait_timeout = float(step.get("wait_timeout", 15) or 15)
            optional = bool(step.get("optional", False))
            trigger_msg = ctx.get("trigger_message")

            clicked = False
            if bool(step.get("click_trigger_message", False)) and trigger_msg is not None:
                trig_chat = getattr(getattr(trigger_msg, "chat", None), "id", None) or ctx.get("current_chat_id")
                reply_markup = getattr(trigger_msg, "reply_markup", None)
                if reply_markup is not None:
                    for row in getattr(reply_markup, "inline_keyboard", None) or []:
                        for btn in row or []:
                            label = str(getattr(btn, "text", "") or "").strip()
                            if not label or not any(button_text_matches(kw, label) for kw in candidates):
                                continue
                            if getattr(btn, "callback_data", None) is not None:
                                clicked = await self._click_inline_callback(
                                    client, trig_chat, trigger_msg, btn, log_fn, ctx=ctx
                                )
                            elif getattr(getattr(btn, "web_app", None), "url", None):
                                clicked = await self._try_webapp_verification(
                                    client,
                                    trig_chat,
                                    trigger_msg,
                                    label,
                                    str(btn.web_app.url),
                                    log_fn,
                                    ctx=ctx,
                                    captcha_auto_solve=self._has_global_captcha_solver(),
                                )
                            elif getattr(btn, "url", None):
                                clicked = await self._follow_button_url(
                                    client,
                                    str(btn.url),
                                    label,
                                    log_fn,
                                    ctx=ctx,
                                    follow_url=bool(step.get("follow_url", True)),
                                )
                            elif callable(getattr(trigger_msg, "click", None)):
                                await trigger_msg.click(label)
                                clicked = True
                            if clicked:
                                log_fn(f"已直点触发消息按钮 [{label}] ✓")
                                break
                        if clicked:
                            break
                    if not clicked:
                        for row in getattr(reply_markup, "keyboard", None) or []:
                            for btn in row or []:
                                label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                                if label and any(button_text_matches(kw, label) for kw in candidates):
                                    await self._call_tg_with_flood_retry(
                                        lambda lbl=label, tc=trig_chat: client.send_message(tc, lbl),
                                        log_fn,
                                        f"点击触发消息菜单 [{label}]",
                                    )
                                    clicked = True
                                    break
                            if clicked:
                                break
                if clicked:
                    await asyncio.sleep(0.5)
                    return

            chat_id, _ = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            min_msg_id = int(ctx.get("last_sent_msg_id") or 0)
            ctx["_current_follow_url"] = bool(step.get("follow_url", True))
            for idx_c, cand in enumerate(candidates):
                cand_timeout = wait_timeout if idx_c == 0 else min(wait_timeout, 3.0)
                clicked = await self._click_button_in_chat(
                    client,
                    chat_id,
                    cand,
                    wait_timeout=cand_timeout,
                    min_message_id=min_msg_id,
                    log_fn=log_fn,
                    ctx=ctx,
                )
                if clicked:
                    break
            if not clicked:
                if optional:
                    log_fn(f"未找到可选按钮「{button_text}」，已自动跳过")
                else:
                    raise RuntimeError(f"在 {wait_timeout:g} 秒内未找到匹配「{button_text}」的按钮")
            else:
                await asyncio.sleep(1.0)
            return

        if step_type == "react_message":
            import random

            raw_emojis = _split_lines_or_commas(str(step.get("emojis") or "👍"))
            emoji_pool = raw_emojis or ["👍"]
            chosen_emoji = random.choice(emoji_pool)
            count = max(1, min(int(step.get("count", 1) or 1), 5))
            mark_read = bool(step.get("mark_read", True))
            optional = bool(step.get("optional", True))
            trigger_msg = ctx.get("trigger_message")
            reacted = 0
            try:
                if bool(step.get("react_trigger_message", False)) and trigger_msg is not None:
                    trig_chat = getattr(getattr(trigger_msg, "chat", None), "id", None) or ctx.get("current_chat_id")
                    trig_mid = getattr(trigger_msg, "id", None)
                    if trig_chat is not None and trig_mid is not None and hasattr(client, "send_reaction"):
                        await self._call_tg_with_flood_retry(
                            lambda tc=trig_chat, tm=trig_mid, em=chosen_emoji: client.send_reaction(tc, tm, em),
                            log_fn,
                            f"表情互动 {chosen_emoji}",
                        )
                        reacted += 1
                        log_fn(f"已对触发消息发送表情互动 [{chosen_emoji}] ✓")
                else:
                    chat_id, _ = await self._resolve_step_chat(
                        client, step.get("target", ""), ctx, log_fn
                    )
                    if mark_read and hasattr(client, "read_chat_history"):
                        try:
                            await client.read_chat_history(chat_id)
                        except Exception as rd_exc:
                            log_fn(f"标记已读跳过: {rd_exc}")
                    messages = await self._fetch_recent_messages(client, chat_id, limit=max(count, 3))
                    for msg in messages[:count]:
                        mid = getattr(msg, "id", None)
                        if mid is None or not hasattr(client, "send_reaction"):
                            continue
                        em = random.choice(emoji_pool)
                        try:
                            await self._call_tg_with_flood_retry(
                                lambda c=chat_id, m=mid, e=em: client.send_reaction(c, m, e),
                                log_fn,
                                f"表情互动 {em}",
                            )
                            reacted += 1
                        except Exception as rx_exc:
                            log_fn(f"消息 #{mid} 点赞跳过: {rx_exc}")
                    log_fn(f"表情互动完成：已对 {reacted} 条消息发送表情（示例 {chosen_emoji}）")
            except Exception as exc:
                if optional:
                    log_fn(f"表情互动失败（已按可选跳过）: {exc}")
                else:
                    raise
            return

        if step_type == "vote_poll":
            import random

            optional = bool(step.get("optional", True))
            strategy = str(step.get("strategy") or "match_or_first").strip().lower()
            raw_opt_text = str(step.get("option_text") or "").strip()
            keywords = [k.lower() for k in _split_lines_or_commas(raw_opt_text)] if raw_opt_text else []
            option_index = max(1, min(int(step.get("option_index", 1) or 1), 10))
            trigger_msg = ctx.get("trigger_message")

            try:
                poll_msg = None
                chat_id = None
                if bool(step.get("vote_trigger_message", False)) and trigger_msg is not None and getattr(trigger_msg, "poll", None) is not None:
                    poll_msg = trigger_msg
                    chat_id = getattr(getattr(trigger_msg, "chat", None), "id", None) or ctx.get("current_chat_id")
                else:
                    chat_id, _ = await self._resolve_step_chat(
                        client, step.get("target", ""), ctx, log_fn
                    )
                    messages = await self._fetch_recent_messages(client, chat_id, limit=10)
                    for msg in messages:
                        if getattr(msg, "poll", None) is not None:
                            poll_msg = msg
                            break

                if poll_msg is None or chat_id is None:
                    if optional:
                        log_fn("未找到可投票的 Poll 消息，已按可选跳过")
                        return
                    raise RuntimeError("未找到可投票的 Poll 消息")

                poll = getattr(poll_msg, "poll", None)
                if getattr(poll, "is_closed", False):
                    log_fn(f"投票 #{getattr(poll_msg, 'id', '')} 已结束，已跳过")
                    return

                options = list(getattr(poll, "options", None) or [])
                if not options:
                    if optional:
                        log_fn("投票无可用选项，已跳过")
                        return
                    raise RuntimeError("投票无可用选项")

                chosen_idx: Optional[int] = None
                if keywords:
                    for idx_opt, opt in enumerate(options):
                        opt_txt = str(getattr(opt, "text", "") or "").lower()
                        if any(kw in opt_txt for kw in keywords):
                            chosen_idx = idx_opt
                            break

                if chosen_idx is None:
                    if strategy == "match_only" and keywords:
                        if optional:
                            log_fn(f"未匹配到投票选项「{raw_opt_text}」，已跳过")
                            return
                        raise RuntimeError(f"未匹配到投票选项「{raw_opt_text}」")
                    if strategy == "random":
                        chosen_idx = random.randrange(len(options))
                    elif strategy == "most_voted":
                        chosen_idx = max(
                            range(len(options)),
                            key=lambda i: int(getattr(options[i], "voter_count", 0) or 0),
                        )
                    else:
                        chosen_idx = max(0, min(option_index - 1, len(options) - 1))

                chosen_label = str(getattr(options[chosen_idx], "text", "") or f"#{chosen_idx + 1}")
                try:
                    await self._call_tg_with_flood_retry(
                        lambda c=chat_id, mid=poll_msg.id, idx=chosen_idx: client.vote_poll(c, mid, [idx]),
                        log_fn,
                        "自动投票",
                    )
                    ctx["last_reply"] = chosen_label
                    ctx.setdefault("extracted_values", []).append(chosen_label[:60])
                    log_fn(f"自动投票完成：选择「{chosen_label}」 ✓")
                except Exception as v_exc:
                    msg_l = str(v_exc).lower()
                    if "already" in msg_l or "voted" in msg_l:
                        log_fn(f"该投票已参与过，自动跳过 ({chosen_label})")
                    else:
                        raise
            except Exception as exc:
                if optional:
                    log_fn(f"自动投票失败（已按可选跳过）: {exc}")
                else:
                    raise
            return

        if step_type == "comment_post":
            import random

            optional = bool(step.get("optional", True))
            use_ai = bool(step.get("use_ai", False))
            raw_text = str(step.get("text") or "").strip()
            ai_prompt = str(step.get("ai_prompt") or "").strip()
            trigger_msg = ctx.get("trigger_message")
            trigger_vars = ctx.get("trigger_vars") or {}

            try:
                post_msg = None
                chat_id = None
                if bool(step.get("comment_trigger_message", False)) and trigger_msg is not None:
                    post_msg = trigger_msg
                    chat_id = getattr(getattr(trigger_msg, "chat", None), "id", None) or ctx.get("current_chat_id")
                else:
                    chat_id, _ = await self._resolve_step_chat(
                        client, step.get("target", ""), ctx, log_fn
                    )
                    messages = await self._fetch_recent_messages(client, chat_id, limit=5)
                    if messages:
                        post_msg = messages[0]

                if post_msg is None or chat_id is None:
                    if optional:
                        log_fn("未找到可跟评的频道帖子，已跳过")
                        return
                    raise RuntimeError("未找到可跟评的频道帖子")

                if not hasattr(client, "get_discussion_message"):
                    raise RuntimeError("当前 Telegram 客户端不支持关联讨论组跟评")

                disc_msg = await self._call_tg_with_flood_retry(
                    lambda c=chat_id, mid=post_msg.id: client.get_discussion_message(c, mid),
                    log_fn,
                    "获取频道关联讨论帖",
                )
                disc_chat_id = getattr(getattr(disc_msg, "chat", None), "id", None)
                disc_msg_id = getattr(disc_msg, "id", None)
                if disc_chat_id is None or disc_msg_id is None:
                    raise RuntimeError("该帖子未绑定关联讨论组或评论已关闭")

                comment_text = ""
                if use_ai:
                    ai_tools = self._get_ai_tools()
                    if ai_tools is None:
                        raise RuntimeError("AI 评论需要先在系统设置配置 API Key")
                    post_content = str(getattr(post_msg, "text", None) or getattr(post_msg, "caption", None) or "").strip()
                    sys_prompt = ai_prompt or "请根据这条 Telegram 频道帖子写一句简短、自然、友好的中文评论（不超过 30 字）。"
                    if hasattr(ai_tools, "get_reply"):
                        import inspect

                        sig = inspect.signature(ai_tools.get_reply)
                        pos_params = [
                            p
                            for p in sig.parameters.values()
                            if p.name != "self"
                            and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                        ]
                        if len(pos_params) >= 2:
                            comment_text = str(await ai_tools.get_reply(sys_prompt, post_content or sys_prompt) or "").strip()
                        else:
                            full = f"{sys_prompt}\n\n帖子内容：\n{post_content}" if post_content else sys_prompt
                            comment_text = str(await ai_tools.get_reply(full) or "").strip()
                    elif hasattr(ai_tools, "chat"):
                        full = f"{sys_prompt}\n\n帖子内容：\n{post_content}" if post_content else sys_prompt
                        comment_text = str(await ai_tools.chat(full) or "").strip()
                else:
                    rendered = _render_wf_template(raw_text, trigger_vars)
                    variants = [p.strip() for p in rendered.split("|") if p.strip()]
                    comment_text = random.choice(variants) if variants else rendered.strip()

                if not comment_text:
                    raise RuntimeError("评论内容为空")

                await self._call_tg_with_flood_retry(
                    lambda dc=disc_chat_id, dm=disc_msg_id, txt=comment_text: client.send_message(
                        dc, txt, reply_to_message_id=dm
                    ),
                    log_fn,
                    "发送频道跟评",
                )
                ctx["last_reply"] = comment_text
                log_fn(f"频道跟评已发送: {comment_text[:60]} ✓")
            except Exception as exc:
                if optional:
                    log_fn(f"频道评论跟评失败（已按可选跳过）: {exc}")
                else:
                    raise
            return

        if step_type == "loop":
            sid = str(step.get("id") or "__loop__")
            max_iters = max(1, min(int(step.get("max_iterations", 3) or 3), 20))
            break_pat = str(step.get("break_pattern") or "").strip()
            break_mode = str(step.get("break_match_mode") or "contains").strip().lower()
            last_text = str(ctx.get("last_reply") or "")
            counts = ctx.setdefault("_loop_counts", {})
            done_iters = int(counts.get(sid, 0))

            should_break = False
            if break_pat and done_iters > 0:
                if break_mode == "regex":
                    try:
                        should_break = bool(re.search(break_pat, last_text, flags=re.I))
                    except re.error:
                        should_break = False
                else:
                    should_break = break_pat.lower() in last_text.lower()

            if should_break or done_iters >= max_iters:
                counts.pop(sid, None)
                reason = f"命中终止条件「{break_pat}」" if should_break else f"已达到上限 {max_iters} 次"
                log_fn(f"循环结束：{reason}")
                return

            next_iter = done_iters + 1
            counts[sid] = next_iter
            tv = ctx.setdefault("trigger_vars", {})
            tv["loop.index"] = str(next_iter)
            tv["loop.max"] = str(max_iters)
            iter_delay = parse_delay_seconds(step.get("iteration_delay"), default=1.0)
            if iter_delay > 0:
                await asyncio.sleep(iter_delay)
            target_sid = str(step.get("target_step_id") or "").strip()
            if not target_sid:
                # Default to step immediately preceding this loop node (or first step)
                wf_steps = list((ctx.get("workflow") or {}).get("steps") or [])
                prev_sid = ""
                for i_s, st_s in enumerate(wf_steps):
                    if str(st_s.get("id") or "") == sid and i_s > 0:
                        prev_sid = str(wf_steps[i_s - 1].get("id") or "")
                        break
                target_sid = prev_sid or (str(wf_steps[0].get("id") or "") if wf_steps else "")
            if target_sid and target_sid != sid:
                ctx["next_step_id"] = target_sid
                log_fn(f"循环第 {next_iter}/{max_iters} 次，跳转至节点 {target_sid}")
            return

        raise ValueError(f"未知节点类型: {step_type}")

    async def _follow_button_url(
        self,
        client: Any,
        raw_url: str,
        label: str,
        log_fn: Callable[[str], None],
        *,
        ctx: Optional[Dict[str, Any]] = None,
        follow_url: bool = True,
    ) -> bool:
        import html as _html
        import httpx
        from backend.utils.url_safety import is_safe_outbound_url_async

        clean_url = str(raw_url or "").strip()
        if ctx is not None:
            ctx.setdefault("trigger_vars", {})["button.url"] = clean_url
        if not clean_url or not follow_url:
            return True

        low = clean_url.lower()
        # Telegram deep link / invite / channel link
        if any(tok in low for tok in ("t.me/", "telegram.me/", "tg://")):
            try:
                parsed = parse_bot_url(clean_url)
                if parsed.username and parsed.start_param:
                    uname = parsed.username
                    sp = parsed.start_param
                    await self._call_tg_with_flood_retry(
                        lambda u=uname, p=sp: client.send_message(u, f"/start {p}"),
                        log_fn,
                        f"跟进按钮深链 /start {sp}",
                    )
                    log_fn(f"已跟进 Telegram 深链按钮 [{label}] -> @{uname} (/start {sp})")
                    return True
            except Exception as deep_exc:
                log_fn(f"解析深链按钮跳过: {deep_exc}")
            try:
                join_targets = parse_join_targets_text(clean_url)
                if join_targets and hasattr(client, "join_chat"):
                    jt = join_targets[0]
                    await self._call_tg_with_flood_retry(
                        lambda tj=jt.target: client.join_chat(tj),
                        log_fn,
                        f"跟进按钮加群 {jt.display}",
                    )
                    log_fn(f"已跟进 Telegram 群链接按钮 [{label}] -> {jt.display}")
                    return True
            except Exception as exc:
                log_fn(f"跟进 Telegram 链接按钮失败（已忽略继续）: {exc}")
            return True

        # External HTTP(S) link with SSRF check
        if low.startswith(("http://", "https://")):
            try:
                if not await is_safe_outbound_url_async(clean_url):
                    log_fn(f"链接按钮 [{label}] 指向受限/内网地址，已安全拦截")
                    return True
                proxy_url = None
                if ctx is not None and ctx.get("account_name"):
                    try:
                        from backend.utils.tg_session import get_account_proxy

                        proxy_url = get_account_proxy(str(ctx["account_name"])) or None
                    except Exception:
                        proxy_url = None
                headers = {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                    )
                }
                client_kwargs: Dict[str, Any] = {"timeout": 15.0, "follow_redirects": True}
                if proxy_url:
                    client_kwargs["proxy"] = proxy_url
                async with httpx.AsyncClient(**client_kwargs) as hc:
                    resp = await hc.get(clean_url, headers=headers)
                    raw_body = resp.text[:65536]
                text_clean = re.sub(r"<[^>]+>", " ", _html.unescape(raw_body))
                text_clean = re.sub(r"\s+", " ", text_clean).strip()[:400]
                if ctx is not None:
                    ctx.setdefault("trigger_vars", {})["button.response"] = text_clean
                    if text_clean:
                        ctx["last_reply"] = text_clean
                log_fn(f"已访问外链按钮 [{label}] -> HTTP {resp.status_code}")
            except Exception as exc:
                log_fn(f"访问外链按钮 [{label}] 失败（已忽略）: {exc}")
        return True

