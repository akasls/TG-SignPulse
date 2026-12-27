"""
Telegram 自动化工作流服务层
支持可视化节点连线编排、保存、复制与批量执行工作流：
- 通过机器人 URL 启动/添加机器人 (start_bot)
- 自动识别并加入机器人要求的群组/频道 (auto_join_required)
- 加入指定群组/频道 (join_chat)
- 入群机器人验证：自动点验证按钮 / 跳转私聊验证机器人 / 算术题 / AI 识图验证 (verify_group + 加群自动触发)
- 发送消息/命令 (send_message)
- 点击内联按钮或回复键盘菜单 (click_button)
- 等待延迟 (wait)
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Dict, Iterable, List, Optional

from backend.core.config import get_settings
from backend.utils.account_locks import get_account_lock
from backend.utils.memory import trim_memory
from backend.utils.names import validate_storage_name
from backend.utils.proxy import build_proxy_dict
from backend.utils.telegram_links import (
    button_text_matches,  # noqa: F401
    extract_bot_start_links_from_message,  # noqa: F401
    extract_join_targets_from_message,
    extract_webapp_buttons_from_message,
    find_direct_verify_button,  # noqa: F401
    is_verification_message,
    message_mentions_user,  # noqa: F401
    parse_bot_url,
    parse_delay_seconds,
    parse_join_targets_text,
    solve_simple_math_expression,  # noqa: F401
)
from backend.utils.tg_session import (
    get_account_session_string,
    get_account_vars,  # noqa: F401
    get_accounts_by_tag,
    get_global_semaphore,
    get_session_mode,
    list_account_names,
    load_session_string_file,
    set_account_status,  # noqa: F401
)
from backend.services.workflow_modules.diagnostics import (
    diagnose_workflow_failures_data,
    validate_workflow_health_data,
)
from backend.services.workflow_modules.dry_run import run_workflow_dry_run
from backend.services.workflow_modules.history_index import (
    clear_all_indexed_workflow_history,
    delete_indexed_workflow_history,
    delete_indexed_workflow_history_entry,
    index_workflow_run_entry,
    prune_indexed_workflow_history,
    query_indexed_workflow_history,
    rebuild_workflow_history_index,
)
from backend.services.workflow_modules.history_cache import BoundedLRUCache
from backend.services.workflow_modules.run_events import WorkflowRunNotifier
from backend.services.workflow_modules.resilience import (
    detect_workflow_cycle,
    extract_flood_wait_seconds,  # noqa: F401
    has_explicit_branches,  # noqa: F401
    is_fatal_auth_error,  # noqa: F401
    resolve_condition_branch_target,  # noqa: F401
    resolve_next_cursor,  # noqa: F401
)
from backend.services.workflow_modules.templates import get_builtin_templates  # noqa: F401
from backend.services.workflow_modules.triggers import (
    compute_next_run_display,
    generate_webhook_secret,
    normalize_daily_times,
    normalize_interval_minutes,
)
from backend.utils.time import utc_now_iso
from backend.utils.url_safety import (
    extract_json_path,  # noqa: F401
    is_safe_outbound_url,
    safe_fetch_bounded,  # noqa: F401
    sanitize_var_name,
    validate_safe_regex,
)
from tg_signer.async_utils import create_logged_task
from tg_signer.core import get_client
from tg_signer.utils import atomic_write_json

logger = logging.getLogger("backend.workflows")

SUPPORTED_STEP_TYPES = {
    "smart_checkin",
    "start_bot",
    "auto_join_required",
    "join_chat",
    "leave_chat",
    "manage_chat",
    "cleanup_dialogs",
    "verify_group",
    "send_message",
    "click_button",
    "open_webapp",
    "check_result",
    "condition",
    "switch_target",
    "wait",
    "forward_message",
    "push_notify",
    "reply_message",
    "ai_reply",
    "http_request",
    "set_var",
    "run_workflow",
    "react_message",
    "vote_poll",
    "comment_post",
    "loop",
}

SUPPORTED_CATEGORIES = {"scheduled", "monitor", "workflow"}
_WF_TEMPLATE_RE = re.compile(
    r"\{([a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_.\u4e00-\u9fff]{0,63})(?:\|(url|json))?\}"
)
_ZH_VAR_ALIASES: Dict[str, str] = {
    "账号": "account",
    "任务名": "workflow",
    "工作流": "workflow",
    "目标": "target",
    "日期": "date",
    "时间": "time",
    "最新回复": "last_reply",
    "消息内容": "text",
    "原文": "text",
    "提取值": "extracted",
    "关键词": "keyword",
    "正则提取": "group1",
    "口令": "group1",
    "群名": "chat_title",
    "会话名": "chat_title",
    "发送者": "sender",
    "链接": "url",
    "原消息链接": "url",
    "助力码": "referral_code",
    "助力来源": "referral_source",
    "接口状态码": "http_status",
    "接口响应": "http_body",
    "接口Cookie": "http_cookies",
    "小程序链接": "webapp.url",
    "小程序凭证": "webapp.init_data",
    "小程序正文": "webapp.page_text",
    "小程序Cookie": "webapp.cookies",
    "CF通行证": "webapp.cf_clearance",
    "浏览器标识": "webapp.user_agent",
    "人机令牌": "webapp.turnstile_token",
}
_WEEKDAY_CRON_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def normalize_workflow_tags(raw: Any) -> List[str]:
    """Normalize workflow #tags (accepts list or comma/whitespace-separated string)."""
    if raw is None:
        return []
    parts: List[str] = []
    if isinstance(raw, str):
        parts = [p for p in re.split(r"[,，\s]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple, set)):
        for item in raw:
            if item is None:
                continue
            parts.extend([p for p in re.split(r"[,，\s]+", str(item)) if p.strip()])
    out: List[str] = []
    seen: set[str] = set()
    for p in parts:
        clean = p.strip().lstrip("#")[:24]
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if len(out) >= 10:
            break
    return out


def normalize_target_bots(
    target_bots: Optional[Iterable[Any]] = None,
    target_bot: Optional[str] = None,
    *,
    validate: bool = False,
) -> List[str]:
    """Normalize multi-target bot/chat list while staying 100% compatible with legacy single target_bot."""
    raw_items: List[str] = []
    if target_bots is not None:
        if isinstance(target_bots, str):
            raw_items.extend(_split_lines_or_commas(target_bots, split_commas=True))
        else:
            for item in target_bots:
                if item is None:
                    continue
                raw_items.extend(_split_lines_or_commas(str(item), split_commas=True))
    if not raw_items and target_bot:
        raw_items.extend(_split_lines_or_commas(str(target_bot), split_commas=True))

    cleaned: List[str] = []
    seen: set[str] = set()
    for item in raw_items:
        val = str(item or "").strip()
        if not val:
            continue
        key = val.lower()
        if key in seen:
            continue
        if validate and key != "me":
            parse_bot_url(val)
        seen.add(key)
        cleaned.append(val)
    return cleaned


def normalize_schedule_days(days: Optional[Iterable[Any]]) -> List[int]:
    """Normalize weekday list: 0=Mon .. 6=Sun; empty list means every day."""
    if not days:
        return []
    cleaned: set[int] = set()
    for raw in days:
        try:
            v = int(raw)
            if 0 <= v <= 6:
                cleaned.add(v)
        except (TypeError, ValueError):
            continue
    if len(cleaned) >= 7:
        return []
    return sorted(cleaned)


def schedule_days_to_cron_dow(days: Optional[Iterable[Any]]) -> str:
    norm = normalize_schedule_days(days)
    if not norm:
        return "*"
    return ",".join(_WEEKDAY_CRON_NAMES[d] for d in norm)


def compute_next_run_text(
    *,
    trigger_mode: str,
    schedule_time: str,
    range_start: str,
    daily_times: Optional[List[str]] = None,
    interval_minutes: int = 60,
    quiet_hours: str = "",
    schedule_days: Optional[List[int]] = None,
    enabled: bool = True,
) -> Optional[str]:
    """Compute next scheduled run display string in local server time."""
    return compute_next_run_display(
        trigger_mode=trigger_mode,
        schedule_time=schedule_time,
        daily_times=daily_times,
        range_start=range_start,
        interval_minutes=interval_minutes,
        quiet_hours=quiet_hours,
        schedule_days=schedule_days,
        enabled=enabled,
    )


def _resolve_wf_var_key(key: str, variables: Dict[str, str]) -> Optional[str]:
    if key in variables:
        return key
    if key.startswith("账号变量."):
        mapped = f"var.{key[5:]}"
        if mapped in variables:
            return mapped
    if key.startswith("全局变量."):
        mapped = f"global.{key[5:]}"
        if mapped in variables:
            return mapped
    if key in _ZH_VAR_ALIASES:
        mapped = _ZH_VAR_ALIASES[key]
        if mapped in variables:
            return mapped
    return None


def _render_wf_template(text: str, variables: Optional[Dict[str, str]]) -> str:
    if not text or not variables:
        return text
    from urllib.parse import quote

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        filt = match.group(2)
        resolved_key = _resolve_wf_var_key(key, variables)
        if resolved_key is not None:
            val = str(variables.get(resolved_key) or "")
            if filt == "url":
                return quote(val, safe="")
            if filt == "json":
                return json.dumps(val, ensure_ascii=False)[1:-1]
            return val
        return match.group(0)

    return _WF_TEMPLATE_RE.sub(_replace, text)


def _split_lines_or_commas(raw: Any, *, split_commas: bool = True) -> List[str]:
    if isinstance(raw, list):
        items = raw
    elif split_commas:
        items = re.split(r"[\n,，]+", str(raw or ""))
    else:
        items = str(raw or "").splitlines()
    return [str(item).strip() for item in items if str(item).strip()]


def infer_workflow_category(category: Optional[str], trigger_mode: str) -> str:
    cleaned = str(category or "").strip().lower()
    if cleaned in SUPPORTED_CATEGORIES:
        return cleaned
    mode = str(trigger_mode or "manual").strip().lower()
    if mode == "monitor":
        return "monitor"
    if mode in ("daily", "range", "interval"):
        return "scheduled"
    return "workflow"


def normalize_monitor_config(
    raw: Optional[Dict[str, Any]],
    *,
    require_keywords: bool = False,
) -> Dict[str, Any]:
    cfg = raw if isinstance(raw, dict) else {}
    match_mode = str(cfg.get("match_mode") or "contains").strip().lower()
    if match_mode not in ("contains", "exact", "regex"):
        match_mode = "contains"
    keywords = str(cfg.get("keywords") or "").strip()
    exclude_keywords = str(cfg.get("exclude_keywords") or "").strip()
    listen_chats = str(cfg.get("listen_chats") or "").strip()

    if require_keywords and not keywords:
        raise ValueError("监控任务需要至少填写一个触发关键词或正则")
    if match_mode == "regex" and keywords:
        for pattern in _split_lines_or_commas(keywords, split_commas=False):
            try:
                validate_safe_regex(pattern)
            except ValueError as exc:
                raise ValueError(f"监控关键词正则无效「{pattern}」: {exc}") from exc

    try:
        cooldown = max(0, min(int(cfg.get("cooldown_seconds", 3) or 0), 3600))
    except (TypeError, ValueError):
        cooldown = 3

    try:
        dedup_window_minutes = max(0, min(int(cfg.get("dedup_window_minutes", 0) or 0), 10080))
    except (TypeError, ValueError):
        dedup_window_minutes = 0

    dedup_regex = str(cfg.get("dedup_regex") or "").strip()[:200]
    if dedup_regex:
        try:
            validate_safe_regex(dedup_regex)
        except ValueError as exc:
            raise ValueError(f"监控跨群去重正则无效「{dedup_regex}」: {exc}") from exc

    quiet_hours = str(cfg.get("quiet_hours") or "").strip()
    if quiet_hours and not re.match(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$", quiet_hours):
        raise ValueError("免打扰时段格式无效，请使用 HH:MM-HH:MM（如 00:00-07:00）")

    dispatch_mode = str(cfg.get("dispatch_mode") or "all").strip().lower()
    if dispatch_mode not in ("all", "race", "round_robin"):
        dispatch_mode = "all"
    try:
        race_max_accounts = max(1, min(int(cfg.get("race_max_accounts", 3) or 3), 10))
    except (TypeError, ValueError):
        race_max_accounts = 3

    return {
        "listen_chats": listen_chats,
        "keywords": keywords,
        "exclude_keywords": exclude_keywords,
        "match_mode": match_mode,
        "case_sensitive": bool(cfg.get("case_sensitive", False)),
        "ignore_self": bool(cfg.get("ignore_self", True)),
        "ignore_bots": bool(cfg.get("ignore_bots", False)),
        "cooldown_seconds": cooldown,
        "dedup_window_minutes": dedup_window_minutes,
        "dedup_regex": dedup_regex,
        "quiet_hours": quiet_hours,
        "dispatch_mode": dispatch_mode,
        "race_max_accounts": race_max_accounts,
        "rr_once_per_day": bool(cfg.get("rr_once_per_day", False)),
    }


def is_in_quiet_hours(quiet_hours: str, now: Optional[datetime] = None) -> bool:
    """Check if local time falls inside quiet_hours ('HH:MM-HH:MM', supports overnight like '23:00-07:00')."""
    text = str(quiet_hours or "").strip()
    if not text or "-" not in text:
        return False
    m = re.match(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$", text)
    if not m:
        return False
    sh, sm, eh, em = (int(g) for g in m.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return False
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return False
    cur = now or datetime.now()
    cur_min = cur.hour * 60 + cur.minute
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


def match_monitor_message(
    monitor_config: Dict[str, Any],
    text: str,
    *,
    is_self: bool = False,
    is_bot: bool = False,
) -> Optional[Dict[str, str]]:
    """Evaluate a message text against a workflow's monitor_config."""
    cfg = normalize_monitor_config(monitor_config, require_keywords=False)
    if cfg["ignore_self"] and is_self:
        return None
    if cfg["ignore_bots"] and is_bot:
        return None
    body = str(text or "").strip()
    if not body:
        return None

    case_sensitive = cfg["case_sensitive"]
    body_cmp = body if case_sensitive else body.lower()

    # Check exclude keywords first
    for ex in _split_lines_or_commas(cfg["exclude_keywords"], split_commas=True):
        ex_cmp = ex if case_sensitive else ex.lower()
        if ex_cmp and ex_cmp in body_cmp:
            return None

    mode = cfg["match_mode"]
    kws = _split_lines_or_commas(cfg["keywords"], split_commas=(mode != "regex"))
    if not kws:
        return None

    for kw in kws:
        if mode == "regex":
            flags = 0 if case_sensitive else re.IGNORECASE
            try:
                m = re.search(kw, body, flags=flags)
            except re.error:
                continue
            if m:
                group1 = str(m.group(1)).strip() if m.groups() and m.group(1) is not None else m.group(0).strip()
                return {
                    "keyword": kw,
                    "match": m.group(0).strip(),
                    "group1": group1,
                }
        elif mode == "exact":
            kw_cmp = kw if case_sensitive else kw.lower()
            if body_cmp == kw_cmp:
                return {"keyword": kw, "match": body, "group1": body}
        else:
            kw_cmp = kw if case_sensitive else kw.lower()
            if kw_cmp in body_cmp:
                return {"keyword": kw, "match": kw, "group1": kw}
    return None

_ANTI_BOT_CAPTCHA_MARKERS = (
    "cf-turnstile",
    "challenges.cloudflare.com/turnstile",
    "challenges.cloudflare.com",
    "cdn-cgi/challenge-platform",
    "cf-chl",
    "hcaptcha.com/1/api.js",
    "recaptcha/api.js",
    "g-recaptcha",
    "arkoselabs",
    "geetest",
)

_WORKFLOW_STORE_LOCK = Lock()


def normalize_edges(
    edges: Optional[List[Dict[str, Any]]],
    steps: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Normalize visual canvas edges, defaulting to a clean linear chain from trigger."""
    valid_ids = {"trigger"} | {str(s["id"]) for s in steps}
    cleaned: List[Dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if isinstance(edges, list):
        for raw in edges:
            if not isinstance(raw, dict):
                continue
            src = str(raw.get("source") or "").strip()
            tgt = str(raw.get("target") or "").strip()
            if not src or not tgt or src == tgt:
                continue
            if src not in valid_ids or tgt not in valid_ids:
                continue
            if (src, tgt) in seen:
                continue
            seen.add((src, tgt))
            edge_obj: Dict[str, str] = {
                "id": str(raw.get("id") or f"e_{src}_{tgt}"),
                "source": src,
                "target": tgt,
            }
            branch = str(raw.get("branch") or "").strip().lower()
            if branch in ("true", "false"):
                edge_obj["branch"] = branch
            cleaned.append(edge_obj)
    if cleaned:
        return cleaned

    # Default linear chain: trigger -> step0 -> step1 -> ...
    default_edges: List[Dict[str, str]] = []
    prev = "trigger"
    for step in steps:
        sid = str(step["id"])
        default_edges.append({"id": f"e_{prev}_{sid}", "source": prev, "target": sid})
        prev = sid
    return default_edges


def normalize_step(step: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a single workflow step dict."""
    if not isinstance(step, dict):
        raise ValueError("工作流步骤格式无效")
    step_type = str(step.get("type") or "").strip()
    if step_type not in SUPPORTED_STEP_TYPES:
        raise ValueError(f"不支持的步骤类型: {step_type}")

    step_id = str(step.get("id") or "").strip() or uuid.uuid4().hex[:10]
    enabled = bool(step.get("enabled", True))
    try:
        retry_count = max(0, min(int(step.get("retry_count", 0) or 0), 3))
    except (TypeError, ValueError):
        retry_count = 0
    raw_on_error = str(step.get("on_error") or "stop").strip().lower()
    on_error = "continue" if raw_on_error == "continue" else "stop"
    base: Dict[str, Any] = {
        "id": step_id,
        "type": step_type,
        "enabled": enabled,
        "delay_after": str(step.get("delay_after") or "").strip(),
        "retry_count": retry_count,
        "on_error": on_error,
    }
    if step.get("x") is not None:
        try:
            base["x"] = round(float(step["x"]), 1)
        except (TypeError, ValueError):
            pass
    if step.get("y") is not None:
        try:
            base["y"] = round(float(step["y"]), 1)
        except (TypeError, ValueError):
            pass
    try:
        base["retry_delay"] = max(0.0, min(float(step.get("retry_delay", 0) or 0), 60.0))
    except (TypeError, ValueError):
        base["retry_delay"] = 0.0

    if step_type == "smart_checkin":
        target = str(step.get("target") or "").strip()
        if target:
            parse_bot_url(target)
        extract_regex = str(step.get("extract_regex") or "").strip()
        if extract_regex:
            try:
                validate_safe_regex(extract_regex)
            except ValueError as exc:
                raise ValueError(f"「智能签到」提取正则无效: {exc}") from exc
        try:
            max_rounds = max(2, min(int(step.get("max_rounds", 5) or 5), 8))
        except (TypeError, ValueError):
            max_rounds = 5
        vault_cat = str(step.get("vault_category") or "voucher").strip().lower()
        if vault_cat not in ("voucher", "code", "link", "reward", "other"):
            vault_cat = "voucher"
        try:
            vault_expire_days = max(0, min(int(step.get("vault_expire_days", 0) or 0), 3650))
        except (TypeError, ValueError):
            vault_expire_days = 0
        base.update(
            {
                "target": target,
                "action_hint": str(step.get("action_hint") or "").strip(),
                "auto_join": bool(step.get("auto_join", True)),
                "auto_verify": bool(step.get("auto_verify", True)),
                "success_keywords": str(step.get("success_keywords") or "").strip(),
                "failure_keywords": str(step.get("failure_keywords") or "").strip(),
                "extract_regex": extract_regex,
                "save_as": sanitize_var_name(step.get("save_as"), default=""),
                "save_to_vault": bool(step.get("save_to_vault", False)),
                "vault_category": vault_cat,
                "vault_expire_days": vault_expire_days,
                "max_rounds": max_rounds,
                "wait_timeout": max(2.0, min(float(step.get("wait_timeout", 8) or 8), 30.0)),
            }
        )
    elif step_type == "start_bot":
        raw_targets = str(step.get("targets") or "").strip()
        legacy_url = str(step.get("bot_url") or "").strip()
        merged_raw = raw_targets or legacy_url
        parsed_items = _split_lines_or_commas(merged_raw, split_commas=True)
        if enabled and not parsed_items:
            raise ValueError("「批量启动 Bot」节点需要填写至少一个机器人链接或 @用户名")
        for item in parsed_items:
            parse_bot_url(item)
        norm_targets = "\n".join(parsed_items)
        first_url = parsed_items[0] if parsed_items else ""
        wait_reply = max(0.0, min(float(step.get("wait_reply_seconds", 2) or 0), 60.0))
        base.update(
            {
                "targets": norm_targets,
                "bot_url": first_url,
                "wait_reply_seconds": wait_reply,
                "join_interval": str(step.get("join_interval") or "1-3").strip() or "1-3",
                "auto_mute": bool(step.get("auto_mute", False)),
                "auto_archive": bool(step.get("auto_archive", False)),
                "ignore_errors": bool(step.get("ignore_errors", True)),
                "shuffle_targets": bool(step.get("shuffle_targets", False)),
                "max_per_run": max(0, min(200, int(step.get("max_per_run", 0) or 0))),
            }
        )
    elif step_type == "leave_chat":
        raw_targets = str(step.get("targets") or "").strip()
        parsed_items = _split_lines_or_commas(raw_targets, split_commas=True) if raw_targets else []
        base.update(
            {
                "targets": "\n".join(parsed_items),
                "delete_history": bool(step.get("delete_history", False)),
                "interval": str(step.get("interval") or "1-3").strip() or "1-3",
                "ignore_errors": bool(step.get("ignore_errors", True)),
                "shuffle_targets": bool(step.get("shuffle_targets", False)),
                "max_per_run": max(0, min(200, int(step.get("max_per_run", 0) or 0))),
            }
        )
    elif step_type == "manage_chat":
        raw_targets = str(step.get("targets") or "").strip()
        parsed_items = _split_lines_or_commas(raw_targets, split_commas=True) if raw_targets else []
        action = str(step.get("action") or "delete_and_block").strip().lower()
        allowed_actions = {
            "delete_and_block",
            "block_only",
            "unblock",
            "delete_history",
            "mute_archive",
            "unarchive",
        }
        if action not in allowed_actions:
            action = "delete_and_block"
        base.update(
            {
                "targets": "\n".join(parsed_items),
                "action": action,
                "revoke": bool(step.get("revoke", False)),
                "interval": str(step.get("interval") or "1-3").strip() or "1-3",
                "ignore_errors": bool(step.get("ignore_errors", True)),
                "shuffle_targets": bool(step.get("shuffle_targets", False)),
                "max_per_run": max(0, min(200, int(step.get("max_per_run", 0) or 0))),
            }
        )
    elif step_type == "cleanup_dialogs":
        allowed_chat_types = {"group", "channel", "bot", "deleted", "private"}
        raw_ct = step.get("chat_types")
        if isinstance(raw_ct, str):
            raw_ct = [p.strip() for p in re.split(r"[,，\s]+", raw_ct) if p.strip()]
        chat_types = [
            str(x).strip().lower()
            for x in (raw_ct if isinstance(raw_ct, (list, tuple, set)) else ["group", "channel"])
            if str(x).strip().lower() in allowed_chat_types
        ]
        if not chat_types:
            chat_types = ["group", "channel"]
        action = str(step.get("action") or "leave").strip().lower()
        if action not in ("leave", "delete_and_block", "mute_archive"):
            action = "leave"
        base.update(
            {
                "chat_types": list(dict.fromkeys(chat_types)),
                "action": action,
                "include_keywords": str(step.get("include_keywords") or "").strip(),
                "exclude_keywords": str(step.get("exclude_keywords") or "").strip(),
                "inactive_days": max(0, min(3650, int(step.get("inactive_days", 0) or 0))),
                "only_archived": bool(step.get("only_archived", False)),
                "exclude_pinned": bool(step.get("exclude_pinned", True)),
                "max_count": max(1, min(200, int(step.get("max_count", 20) or 20))),
                "scan_limit": max(20, min(500, int(step.get("scan_limit", 200) or 200))),
                "dry_run": bool(step.get("dry_run", True)),
                "interval": str(step.get("interval") or "1-3").strip() or "1-3",
                "ignore_errors": bool(step.get("ignore_errors", True)),
            }
        )
    elif step_type == "auto_join_required":
        target = str(step.get("target") or "").strip()
        if target:
            parse_bot_url(target)
        base.update(
            {
                "target": target,
                "verify_button_text": str(step.get("verify_button_text") or "").strip(),
                "resend_start_after_join": bool(step.get("resend_start_after_join", True)),
                "auto_verify_group": bool(step.get("auto_verify_group", True)),
                "verify_timeout": max(2.0, min(float(step.get("verify_timeout", 12) or 12), 60.0)),
                "use_ai_verify": bool(step.get("use_ai_verify", True)),
                "join_interval": str(step.get("join_interval") or "1-3").strip() or "1-3",
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 10) or 10), 60.0)),
                "max_joins": max(1, min(int(step.get("max_joins", 10) or 10), 50)),
                "ignore_errors": bool(step.get("ignore_errors", True)),
                "ephemeral_keep_days": max(0, min(int(step.get("ephemeral_keep_days", 0) or 0), 365)),
                "auto_mute": bool(step.get("auto_mute", False)),
                "auto_archive": bool(step.get("auto_archive", False)),
            }
        )
    elif step_type == "join_chat":
        targets = str(step.get("targets") or "").strip()
        auto_extract = bool(step.get("auto_extract_from_reply", False))
        target_override = str(step.get("target") or "").strip()
        if target_override:
            parse_bot_url(target_override)
        if enabled and not auto_extract and not targets:
            raise ValueError("「加入群组/频道」节点需要填写群组/频道链接，或勾选自动从机器人回复提取")
        if enabled and targets and not parse_join_targets_text(targets):
            raise ValueError("「加入群组/频道」节点中未解析到有效的群组/频道链接或用户名")
        base.update(
            {
                "targets": targets,
                "auto_extract_from_reply": auto_extract,
                "target": target_override,
                "verify_button_text": str(step.get("verify_button_text") or "").strip(),
                "resend_start_after_join": bool(step.get("resend_start_after_join", False)),
                "join_interval": str(step.get("join_interval") or "1-3").strip() or "1-3",
                "auto_verify_group": bool(step.get("auto_verify_group", True)),
                "verify_timeout": max(2.0, min(float(step.get("verify_timeout", 12) or 12), 60.0)),
                "use_ai_verify": bool(step.get("use_ai_verify", True)),
                "ignore_errors": bool(step.get("ignore_errors", True)),
                "ephemeral_keep_days": max(0, min(int(step.get("ephemeral_keep_days", 0) or 0), 365)),
                "auto_mute": bool(step.get("auto_mute", False)),
                "auto_archive": bool(step.get("auto_archive", False)),
                "shuffle_targets": bool(step.get("shuffle_targets", False)),
                "max_per_run": max(0, min(200, int(step.get("max_per_run", 0) or 0))),
            }
        )
    elif step_type == "verify_group":
        target = str(step.get("target") or "").strip()
        if target:
            parse_bot_url(target)
        base.update(
            {
                "target": target,
                "verify_keywords": str(step.get("verify_keywords") or "").strip(),
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 12) or 12), 90.0)),
                "use_ai": bool(step.get("use_ai", True)),
                "ai_prompt": str(step.get("ai_prompt") or "").strip(),
                "optional": bool(step.get("optional", True)),
            }
        )
    elif step_type == "check_result":
        target = str(step.get("target") or "").strip()
        if target:
            parse_bot_url(target)
        extract_regex = str(step.get("extract_regex") or "").strip()
        if extract_regex:
            try:
                validate_safe_regex(extract_regex)
            except ValueError as exc:
                raise ValueError(f"「验证结果」提取正则无效: {exc}") from exc
        vault_cat = str(step.get("vault_category") or "voucher").strip().lower()
        if vault_cat not in ("voucher", "code", "link", "reward", "other"):
            vault_cat = "voucher"
        try:
            vault_expire_days = max(0, min(int(step.get("vault_expire_days", 0) or 0), 3650))
        except (TypeError, ValueError):
            vault_expire_days = 0
        base.update(
            {
                "target": target,
                "success_keywords": str(step.get("success_keywords") or "").strip(),
                "failure_keywords": str(step.get("failure_keywords") or "").strip(),
                "extract_regex": extract_regex,
                "save_as": sanitize_var_name(step.get("save_as"), default=""),
                "save_to_vault": bool(step.get("save_to_vault", False)),
                "vault_category": vault_cat,
                "vault_expire_days": vault_expire_days,
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 8) or 8), 60.0)),
            }
        )
    elif step_type == "send_message":
        text = str(step.get("text") or "").strip()
        target = str(step.get("target") or "").strip()
        if enabled and not text:
            raise ValueError("「发送消息」节点的消息内容不能为空")
        if target and target.lower() != "me":
            parse_bot_url(target)
        wait_reply = max(0.0, min(float(step.get("wait_reply_seconds", 2) or 0), 60.0))
        base.update(
            {
                "text": text,
                "target": target,
                "wait_reply_seconds": wait_reply,
                "reply_to_trigger": bool(step.get("reply_to_trigger", False)),
            }
        )
    elif step_type == "forward_message":
        target_chat = str(step.get("target_chat") or "").strip()
        if enabled and not target_chat:
            raise ValueError("「转发消息」节点需要填写目标会话（支持 me 收藏夹、@用户名、链接或 Chat ID）")
        if target_chat and target_chat.lower() != "me":
            parse_bot_url(target_chat)
        fwd_mode = str(step.get("mode") or "forward").strip().lower()
        if fwd_mode not in ("forward", "copy"):
            fwd_mode = "forward"
        base.update(
            {
                "target_chat": target_chat,
                "mode": fwd_mode,
                "copy_prefix": str(step.get("copy_prefix") or "").strip(),
            }
        )
    elif step_type == "push_notify":
        channel = str(step.get("channel") or "default").strip().lower()
        if channel not in ("default", "telegram", "bark", "webhook"):
            channel = "default"
        base.update(
            {
                "channel": channel,
                "title": str(step.get("title") or "TG-SignPulse 监控命中").strip(),
                "body": str(step.get("body") or "命中关键词「{keyword}」\n来源：{chat_title} / {sender}\n内容：{text}").strip(),
                "include_url": bool(step.get("include_url", True)),
            }
        )
    elif step_type == "http_request":
        method = str(step.get("method") or "POST").strip().upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            method = "POST"
        url = str(step.get("url") or "").strip()
        if enabled and not url:
            raise ValueError("「外部接口 / Webhook」节点需要填写请求 URL")
        if url and "{" not in url and not is_safe_outbound_url(url):
            raise ValueError("「外部接口 / Webhook」URL 必须为合法 http(s) 地址，且禁止访问云元数据地址")
        base.update(
            {
                "method": method,
                "url": url,
                "headers": str(step.get("headers") or "").strip(),
                "body": str(step.get("body") or "").strip(),
                "timeout": max(1, min(int(step.get("timeout", 10) or 10), 30)),
                "extract_path": str(step.get("extract_path") or "").strip(),
                "save_as": sanitize_var_name(step.get("save_as"), default="http_value"),
                "expect_status": str(step.get("expect_status") or "2xx").strip() or "2xx",
            }
        )
    elif step_type == "reply_message":
        text = str(step.get("text") or "").strip()
        if enabled and not text:
            raise ValueError("「快捷回复」节点的回复内容不能为空")
        base.update(
            {
                "text": text,
                "quote_trigger": bool(step.get("quote_trigger", True)),
            }
        )
    elif step_type == "ai_reply":
        prompt = str(step.get("prompt") or "").strip()
        if enabled and not prompt:
            raise ValueError("「AI 处理」节点需要填写提示词")
        action = str(step.get("action") or "push").strip().lower()
        if action not in ("reply", "forward", "push"):
            action = "push"
        target_chat = str(step.get("target_chat") or "").strip()
        if enabled and action == "forward" and not target_chat:
            raise ValueError("「AI 处理」选择转发结果时需要填写目标会话（如 me 或 @用户名）")
        if target_chat and target_chat.lower() != "me":
            parse_bot_url(target_chat)
        base.update(
            {
                "prompt": prompt,
                "action": action,
                "target_chat": target_chat,
                "quote_trigger": bool(step.get("quote_trigger", True)),
            }
        )
    elif step_type == "open_webapp":
        button_text = str(step.get("button_text") or "").strip()
        webapp_url = str(step.get("webapp_url") or "").strip()
        target = str(step.get("target") or "").strip()
        if webapp_url and "{" not in webapp_url and not is_safe_outbound_url(webapp_url):
            raise ValueError("「打开小程序」链接必须为合法 http(s) 地址，且禁止访问内网/元数据地址")
        if target:
            parse_bot_url(target)
        vault_cat = str(step.get("vault_category") or "voucher").strip().lower()
        if vault_cat not in ("voucher", "code", "link", "reward", "other"):
            vault_cat = "voucher"
        try:
            vault_expire_days = max(0, min(int(step.get("vault_expire_days", 0) or 0), 3650))
        except (TypeError, ValueError):
            vault_expire_days = 0
        raw_actions = step.get("actions")
        norm_actions: List[Dict[str, Any]] = []
        if isinstance(raw_actions, list):
            allowed_action_types = ("wait", "click_text", "click_selector", "extract_text", "extract_api_json")
            for raw_act in raw_actions[:10]:
                if not isinstance(raw_act, dict):
                    continue
                act_type = str(raw_act.get("type") or "").strip().lower()
                if act_type not in allowed_action_types:
                    continue
                norm_actions.append(
                    {
                        "type": act_type,
                        "value": str(raw_act.get("value") or "").strip()[:200],
                        "json_path": str(raw_act.get("json_path") or "").strip()[:120],
                        "save_as": sanitize_var_name(raw_act.get("save_as"), default=""),
                        "optional": bool(raw_act.get("optional", True)),
                    }
                )
        base.update(
            {
                "button_text": button_text,
                "webapp_url": webapp_url,
                "target": target,
                "save_as": sanitize_var_name(step.get("save_as"), default="webapp"),
                "fetch_page": bool(step.get("fetch_page", True)),
                "captcha_auto_solve": bool(step.get("captcha_auto_solve", False)),
                "confirm_button_text": str(step.get("confirm_button_text") or "").strip()[:160],
                "optional": bool(step.get("optional", False)),
                "post_click_text": str(step.get("post_click_text") or "").strip()[:120],
                "post_click_selector": str(step.get("post_click_selector") or "").strip()[:200],
                "actions": norm_actions,
                "save_to_vault": bool(step.get("save_to_vault", False)),
                "vault_category": vault_cat,
                "vault_expire_days": vault_expire_days,
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 12) or 12), 60.0)),
            }
        )
    elif step_type == "click_button":
        button_text = str(step.get("button_text") or "").strip()
        target = str(step.get("target") or "").strip()
        if enabled and not button_text:
            raise ValueError("「点击按钮」节点的按钮文本不能为空")
        if target:
            parse_bot_url(target)
        base.update(
            {
                "button_text": button_text,
                "target": target,
                "click_trigger_message": bool(step.get("click_trigger_message", False)),
                "follow_url": bool(step.get("follow_url", True)),
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 15) or 15), 120.0)),
                "optional": bool(step.get("optional", False)),
            }
        )
    elif step_type == "condition":
        keywords = str(step.get("keywords") or "").strip()
        operator = str(step.get("operator") or "contains").strip().lower()
        numeric_ops = ("gte", "lte", "gt", "lt", "eq_num")
        if operator not in ("contains", "not_contains", "regex", *numeric_ops):
            operator = "contains"
        if enabled and not keywords:
            raise ValueError(
                "「条件判断」节点需要填写比较阈值"
                if operator in numeric_ops
                else "「条件判断」节点需要填写至少一个判断关键词或正则"
            )
        if operator == "regex" and keywords:
            for pat in _split_lines_or_commas(keywords, split_commas=False):
                try:
                    validate_safe_regex(pat)
                except ValueError as exc:
                    raise ValueError(f"「条件判断」正则无效「{pat}」: {exc}") from exc
        if enabled and operator in numeric_ops and keywords and "{" not in keywords:
            try:
                float(keywords.replace(",", "").strip())
            except ValueError as exc:
                raise ValueError(f"「条件判断」数值比较阈值无效: {keywords}") from exc
        on_match = str(step.get("on_match") or "stop_success").strip().lower()
        if on_match not in ("continue", "stop_success"):
            on_match = "stop_success"
        base.update(
            {
                "operator": operator,
                "keywords": keywords,
                "source_template": str(step.get("source_template") or "").strip()[:200],
                "on_match": on_match,
                "target": str(step.get("target") or "").strip(),
                "true_step_id": str(step.get("true_step_id") or "").strip()[:40],
                "false_step_id": str(step.get("false_step_id") or "").strip()[:40],
            }
        )
    elif step_type == "set_var":
        var_name = sanitize_var_name(step.get("var_name"), default="")
        if enabled and not var_name:
            raise ValueError("「设置变量」节点需要填写合法的变量名（字母、数字、下划线）")
        raw_tpl = step.get("value_template")
        value_template = (str(raw_tpl) if raw_tpl is not None else "{extracted}").strip()[:500]
        base.update(
            {
                "var_name": var_name,
                "value_template": value_template,
                "persist_to_account": bool(step.get("persist_to_account", True)),
                "increment": bool(step.get("increment", False)),
            }
        )
    elif step_type == "run_workflow":
        target_workflow_id = str(step.get("target_workflow_id") or "").strip()[:64]
        if enabled and not target_workflow_id:
            raise ValueError("「调用子工作流」节点需要选择目标工作流")
        base.update(
            {
                "target_workflow_id": target_workflow_id,
                "pass_vars": str(step.get("pass_vars") if step.get("pass_vars") is not None else "*").strip()[:200] or "*",
                "wait_completion": bool(step.get("wait_completion", True)),
            }
        )
    elif step_type == "switch_target":
        target = str(step.get("target") or "").strip()
        if enabled and not target:
            raise ValueError("「切换目标」节点需要填写目标机器人或群组地址")
        if target and target.lower() != "me":
            parse_bot_url(target)
        base.update(
            {
                "target": target,
                "auto_start": bool(step.get("auto_start", False)),
                "wait_reply_seconds": max(0.0, min(float(step.get("wait_reply_seconds", 2) or 2), 30.0)),
            }
        )
    elif step_type == "react_message":
        target = str(step.get("target") or "").strip()
        if target and target.lower() != "me":
            parse_bot_url(target)
        emojis = str(step.get("emojis") or "👍,🔥,🎉").strip() or "👍"
        try:
            count = max(1, min(int(step.get("count", 1) or 1), 5))
        except (TypeError, ValueError):
            count = 1
        base.update(
            {
                "target": target,
                "emojis": emojis[:120],
                "count": count,
                "mark_read": bool(step.get("mark_read", True)),
                "react_trigger_message": bool(step.get("react_trigger_message", False)),
                "optional": bool(step.get("optional", True)),
            }
        )
    elif step_type == "vote_poll":
        target = str(step.get("target") or "").strip()
        if target and target.lower() != "me":
            parse_bot_url(target)
        try:
            option_index = max(1, min(int(step.get("option_index", 1) or 1), 10))
        except (TypeError, ValueError):
            option_index = 1
        strategy = str(step.get("strategy") or "match_or_first").strip().lower()
        if strategy not in ("match_or_first", "match_only", "first", "random", "most_voted"):
            strategy = "match_or_first"
        base.update(
            {
                "target": target,
                "option_text": str(step.get("option_text") or "").strip()[:200],
                "option_index": option_index,
                "strategy": strategy,
                "vote_trigger_message": bool(step.get("vote_trigger_message", False)),
                "optional": bool(step.get("optional", True)),
            }
        )
    elif step_type == "comment_post":
        target = str(step.get("target") or "").strip()
        if target and target.lower() != "me":
            parse_bot_url(target)
        use_ai = bool(step.get("use_ai", False))
        comment_text = str(step.get("text") or "").strip()[:1000]
        ai_prompt = str(step.get("ai_prompt") or "").strip()[:500]
        if enabled and not use_ai and not comment_text:
            raise ValueError("「频道评论跟评」节点需要填写评论内容或开启 AI 拟人评论")
        base.update(
            {
                "target": target,
                "text": comment_text,
                "use_ai": use_ai,
                "ai_prompt": ai_prompt,
                "comment_trigger_message": bool(step.get("comment_trigger_message", False)),
                "optional": bool(step.get("optional", True)),
            }
        )
    elif step_type == "loop":
        try:
            max_iterations = max(1, min(int(step.get("max_iterations", 3) or 3), 20))
        except (TypeError, ValueError):
            max_iterations = 3
        break_mode = str(step.get("break_match_mode") or "contains").strip().lower()
        if break_mode not in ("contains", "regex"):
            break_mode = "contains"
        break_pattern = str(step.get("break_pattern") or "").strip()[:200]
        if break_pattern and break_mode == "regex":
            try:
                validate_safe_regex(break_pattern)
            except ValueError as exc:
                raise ValueError(f"「循环」节点终止正则无效: {exc}") from exc
        base.update(
            {
                "max_iterations": max_iterations,
                "target_step_id": str(step.get("target_step_id") or "").strip()[:64],
                "break_pattern": break_pattern,
                "break_match_mode": break_mode,
                "iteration_delay": str(step.get("iteration_delay") or "1").strip() or "1",
            }
        )
    elif step_type == "wait":
        seconds = str(step.get("seconds") or "2").strip() or "2"
        base.update({"seconds": seconds})

    return base


def _summarize_message(message: Any) -> str:
    if message is None:
        return ""
    text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    text = " / ".join(line.strip() for line in text.splitlines() if line.strip())
    if len(text) > 160:
        text = text[:157] + "..."

    buttons: List[str] = []
    reply_markup = getattr(message, "reply_markup", None)
    if reply_markup is not None:
        inline_kb = getattr(reply_markup, "inline_keyboard", None) or []
        reply_kb = getattr(reply_markup, "keyboard", None) or []
        for row in inline_kb:
            for btn in row or []:
                label = str(getattr(btn, "text", "") or "").strip()
                if label:
                    buttons.append(label)
        for row in reply_kb:
            for btn in row or []:
                label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                if label:
                    buttons.append(label)

    parts = []
    if text:
        parts.append(text)
    if buttons:
        preview = " | ".join(buttons[:6])
        if len(buttons) > 6:
            preview += " | ..."
        parts.append(f"[按钮: {preview}]")
    return " ".join(parts)


from backend.services.workflow_modules.ai_generator import WorkflowAIGeneratorMixin
from backend.services.workflow_modules.executor import WorkflowExecutorMixin


def _cancel_task_safely(task: Optional[asyncio.Task]) -> None:
    """Cancel an asyncio.Task safely from either its owning event loop or a worker thread."""
    if task is None or task.done():
        return
    try:
        task_loop = task.get_loop()
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is task_loop:
            task.cancel()
        elif not task_loop.is_closed():
            task_loop.call_soon_threadsafe(task.cancel)
    except Exception:
        try:
            task.cancel()
        except Exception:
            pass


class WorkflowService(WorkflowAIGeneratorMixin, WorkflowExecutorMixin):
    """Manages workflow persistence, templates, and multi-account execution."""

    def __init__(
        self,
        client_factory: Optional[Callable[..., Any]] = None,
        ai_tools_factory: Optional[Callable[[], Any]] = None,
    ):
        self._client_factory = client_factory
        self._ai_tools_factory = ai_tools_factory
        self._active_runs: Dict[str, Dict[str, Any]] = {}
        self._active_tasks: Dict[str, asyncio.Task] = {}
        self._pending_retry_tasks: Dict[str, asyncio.Task] = {}
        self._run_queue_order: List[str] = []
        self._run_scheduler_sem: Optional[asyncio.Semaphore] = None
        self._run_scheduler_loop: Optional[asyncio.AbstractEventLoop] = None
        self._run_scheduler_limit: int = 0
        self._max_finished_active_runs: int = 16
        self._history_max_entries = 30
        self._max_latest_history_cache: int = 256
        self._max_history_entries_cache: int = 64
        # Lightweight mtime+size LRU caches to eliminate redundant JSON disk I/O on list/poll hot paths
        self._store_cache_sig: Optional[tuple[str, int, int]] = None
        self._store_cache_data: Optional[Dict[str, Any]] = None
        self._latest_history_cache: BoundedLRUCache[str, tuple[str, int, int, Optional[Dict[str, Any]]]] = BoundedLRUCache(
            self._max_latest_history_cache
        )
        self._history_entries_cache: BoundedLRUCache[str, tuple[str, int, int, List[Dict[str, Any]]]] = BoundedLRUCache(
            self._max_history_entries_cache
        )
        self._ensured_dirs: set[str] = set()
        self._fast_cancelled_run_ids: set[str] = set()
        self._history_lock = Lock()
        self._cached_ai_sig: Optional[tuple] = None
        self._cached_ai_tools: Optional[Any] = None
        self._run_notifier = WorkflowRunNotifier()

    def subscribe_run_updates(self, workflow_id: str) -> asyncio.Event:
        return self._run_notifier.subscribe(workflow_id)

    def unsubscribe_run_updates(self, workflow_id: str, event: asyncio.Event) -> None:
        self._run_notifier.unsubscribe(workflow_id, event)

    def notify_run_update(self, workflow_id: str) -> None:
        self._run_notifier.notify(workflow_id)

    def _ensure_dir_once(self, path: Path) -> Path:
        key = str(path)
        if key not in self._ensured_dirs:
            path.mkdir(parents=True, exist_ok=True)
            if len(self._ensured_dirs) >= 32:
                self._ensured_dirs.clear()
            self._ensured_dirs.add(key)
        return path

    def _workflows_dir(self) -> Path:
        settings = get_settings()
        return self._ensure_dir_once(settings.resolve_workdir() / "workflows")

    def _store_path(self) -> Path:
        return self._workflows_dir() / "workflows.json"

    def _history_dir(self, *, ensure: bool = True) -> Path:
        path = self._workflows_dir() / "history"
        if ensure:
            return self._ensure_dir_once(path)
        return path

    def _history_file(self, workflow_id: str, *, ensure_dir: bool = True) -> Path:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        return self._history_dir(ensure=ensure_dir) / f"{safe_id}.json"

    def _load_store_unlocked(self, *, readonly: bool = False) -> Dict[str, Any]:
        path = self._store_path()
        try:
            st = path.stat()
        except OSError:
            self._store_cache_sig = None
            self._store_cache_data = None
            return {"workflows": []}
        try:
            sig = (str(path), st.st_mtime_ns, st.st_size)
            if self._store_cache_sig == sig and self._store_cache_data is not None:
                return self._store_cache_data if readonly else copy.deepcopy(self._store_cache_data)
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {"workflows": []}
        if not isinstance(data, dict) or not isinstance(data.get("workflows"), list):
            return {"workflows": []}
        self._store_cache_sig = sig
        self._store_cache_data = copy.deepcopy(data)
        return self._store_cache_data if readonly else data

    def _save_store_unlocked(self, data: Dict[str, Any]) -> None:
        path = self._store_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, data, indent=2)
        try:
            st = path.stat()
            self._store_cache_sig = (str(path), st.st_mtime_ns, st.st_size)
            self._store_cache_data = copy.deepcopy(data)
        except OSError:
            self._store_cache_sig = None
            self._store_cache_data = None

    @staticmethod
    def _extract_run_error_summary(entry: Optional[Dict[str, Any]]) -> Optional[str]:
        if not isinstance(entry, dict):
            return None
        if entry.get("success") is not False:
            return None
        from backend.core.logging_utils import redact_sensitive_text

        for r in entry.get("account_results") or []:
            if not isinstance(r, dict):
                continue
            if r.get("status") == "failed" and str(r.get("error") or "").strip():
                acc = str(r.get("account_name") or "").strip()
                err = redact_sensitive_text(str(r.get("error") or "").strip())
                msg = f"{acc}: {err}" if acc else err
                return msg[:160]
        logs = entry.get("logs") or []
        for line in reversed(logs[-30:]):
            text = str(line or "").strip()
            if any(k in text for k in ("ERROR", "FAILED", "失败", "超时", "异常", "报错")):
                cleaned = re.sub(r"^\[\d{2}:\d{2}:\d{2}\]\s*", "", text)
                return redact_sensitive_text(cleaned)[:160]
        return None

    @staticmethod
    def _build_history_summary(latest: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(latest, dict):
            return None
        return {
            "run_id": latest.get("run_id"),
            "state": latest.get("state", "finished"),
            "success": latest.get("success"),
            "total_accounts": latest.get("total_accounts", 0),
            "success_count": latest.get("success_count", 0),
            "failed_count": latest.get("failed_count", 0),
            "started_at": latest.get("started_at"),
            "finished_at": latest.get("finished_at"),
            "duration_ms": latest.get("duration_ms"),
            "error_summary": WorkflowService._extract_run_error_summary(latest),
        }

    def _put_latest_history_cache_unlocked(
        self,
        workflow_id: str,
        path_str: str,
        mtime_ns: int,
        size: int,
        summary: Optional[Dict[str, Any]],
    ) -> None:
        max_cap = max(1, int(getattr(self, "_max_latest_history_cache", 256)))
        self._latest_history_cache.put(
            workflow_id, (path_str, mtime_ns, size, summary), max_size=max_cap
        )

    def _put_history_entries_cache_unlocked(
        self,
        workflow_id: str,
        path_str: str,
        mtime_ns: int,
        size: int,
        entries: List[Dict[str, Any]],
    ) -> None:
        max_cap = max(1, int(getattr(self, "_max_history_entries_cache", 64)))
        self._history_entries_cache.put(
            workflow_id, (path_str, mtime_ns, size, entries), max_size=max_cap
        )

    def _scan_history_stats(self) -> Dict[str, tuple[str, int, int]]:
        """Single-pass directory scan of history/*.json to avoid N per-workflow stat/mkdir bursts."""
        hist_dir = self._history_dir(ensure=False)
        stats: Dict[str, tuple[str, int, int]] = {}
        try:
            with os.scandir(hist_dir) as it:
                for entry in it:
                    name = entry.name
                    if not name.endswith(".json"):
                        continue
                    try:
                        st = entry.stat()
                        stats[name[:-5]] = (entry.path, st.st_mtime_ns, st.st_size)
                    except OSError:
                        continue
        except OSError:
            return stats
        return stats

    def _get_latest_history_summary(
        self,
        workflow_id: str,
        *,
        stat_hint: Optional[tuple[str, int, int]] = None,
        has_hint: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Read latest run summary using file mtime+size LRU cache to avoid N+1 disk JSON parses."""
        if has_hint:
            if stat_hint is None:
                with self._history_lock:
                    self._latest_history_cache.pop(workflow_id, None)
                return None
            path_str, mtime_ns, size = stat_hint
            path = Path(path_str)
        else:
            path = self._history_file(workflow_id, ensure_dir=False)
            try:
                st = path.stat()
            except OSError:
                with self._history_lock:
                    self._latest_history_cache.pop(workflow_id, None)
                return None
            path_str, mtime_ns, size = str(path), st.st_mtime_ns, st.st_size

        with self._history_lock:
            cached = self._latest_history_cache.get(workflow_id)
            if cached and cached[0] == path_str and cached[1] == mtime_ns and cached[2] == size:
                self._latest_history_cache.move_to_end(workflow_id)
                return dict(cached[3]) if cached[3] else None

        try:
            items = json.loads(path.read_text(encoding="utf-8"))
            latest = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
            summary = self._build_history_summary(latest)
            with self._history_lock:
                self._put_latest_history_cache_unlocked(workflow_id, path_str, mtime_ns, size, summary)
            return dict(summary) if summary else None
        except Exception:
            return None

    @staticmethod
    def _get_next_cooldown_at_safe(workflow_id: str) -> Optional[str]:
        if not workflow_id:
            return None
        try:
            from backend.services.workflow_modules.cooldown import get_pending_cooldown_for_workflow

            return get_pending_cooldown_for_workflow(workflow_id)
        except Exception:
            return None

    def _normalize_account_names(self, account_names: Optional[Iterable[str]]) -> List[str]:
        ordered: List[str] = []
        if not account_names:
            return ["*"]
        for raw in account_names:
            if not isinstance(raw, str):
                continue
            cleaned = raw.strip()
            if not cleaned:
                continue
            if cleaned == "*":
                return ["*"]
            if cleaned.lower().startswith("@tag:"):
                tag_name = cleaned[5:].strip().lstrip("#@")[:24]
                if not tag_name or "/" in tag_name or "\\" in tag_name:
                    raise ValueError("无效的账号分组标签格式")
                token = f"@tag:{tag_name}"
                if token not in ordered:
                    ordered.append(token)
                continue
            validated = validate_storage_name(cleaned, field_name="account_name")
            if validated not in ordered:
                ordered.append(validated)
        return ordered or ["*"]

    def _enrich_workflow(
        self,
        wf: Dict[str, Any],
        *,
        history_stats: Optional[Dict[str, tuple[str, int, int]]] = None,
        monitor_svc: Any = None,
        pending_cooldowns: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        wf_id = str(wf.get("id") or "")
        steps = list(wf.get("steps") or [])
        edges = normalize_edges(wf.get("edges"), steps)
        active = self._active_runs.get(wf_id)
        active_state = str(active.get("state") or "") if active else ""
        is_running = active_state in ("running", "queued")
        queue_position = int(active.get("queue_position") or 0) if active and active_state == "queued" else 0
        last_run = None
        if active:
            last_run = {
                "run_id": active.get("run_id"),
                "state": active.get("state"),
                "queue_position": queue_position,
                "success": active.get("success"),
                "total_accounts": active.get("total_accounts", 0),
                "success_count": active.get("success_count", 0),
                "failed_count": active.get("failed_count", 0),
                "started_at": active.get("started_at"),
                "finished_at": active.get("finished_at"),
                "duration_ms": active.get("duration_ms"),
                "error_summary": self._extract_run_error_summary(active),
            }
        elif history_stats is not None:
            last_run = self._get_latest_history_summary(
                wf_id, stat_hint=history_stats.get(wf_id), has_hint=True
            )
        else:
            last_run = self._get_latest_history_summary(wf_id)
        trigger_mode = str(wf.get("trigger_mode") or "manual")
        category = infer_workflow_category(wf.get("category"), trigger_mode)
        schedule_time = str(wf.get("schedule_time") or "08:00")
        daily_times = normalize_daily_times(wf.get("daily_times"), schedule_time, strict=False)
        range_start = str(wf.get("range_start") or "08:00")
        range_end = str(wf.get("range_end") or "09:00")
        interval_minutes = normalize_interval_minutes(wf.get("interval_minutes"), 60)
        quiet_hours = str(wf.get("quiet_hours") or "").strip()
        schedule_days = normalize_schedule_days(wf.get("schedule_days"))
        enabled_flag = bool(wf.get("enabled", True))
        webhook_enabled = bool(wf.get("webhook_enabled", False))
        webhook_secret = str(wf.get("webhook_secret") or "").strip()
        max_consecutive_failures = max(0, min(int(wf.get("max_consecutive_failures", 0) or 0), 20))
        consecutive_failures = max(0, int(wf.get("consecutive_failures", 0) or 0))
        monitor_config = normalize_monitor_config(wf.get("monitor_config"), require_keywords=False)
        monitor_active = False
        if trigger_mode == "monitor" and enabled_flag:
            try:
                svc = monitor_svc
                if svc is None:
                    from backend.services.keyword_monitor import get_keyword_monitor_service

                    svc = get_keyword_monitor_service()
                monitor_active = svc.is_workflow_monitoring_active(wf_id)
            except Exception:
                monitor_active = False
        next_run_at = compute_next_run_text(
            trigger_mode=trigger_mode,
            schedule_time=schedule_time,
            daily_times=daily_times,
            range_start=range_start,
            interval_minutes=interval_minutes,
            quiet_hours=quiet_hours,
            schedule_days=schedule_days,
            enabled=enabled_flag,
        )
        normalized_targets = normalize_target_bots(
            wf.get("target_bots"), wf.get("target_bot"), validate=False
        )
        primary_target = normalized_targets[0] if normalized_targets else str(wf.get("target_bot") or "")
        return {
            **wf,
            "category": category,
            "tags": normalize_workflow_tags(wf.get("tags")),
            "target_bot": primary_target,
            "target_bots": normalized_targets,
            "target_interval": str(wf.get("target_interval") or "2-5").strip() or "2-5",
            "continue_on_target_error": bool(wf.get("continue_on_target_error", True)),
            "auto_start_target": bool(wf.get("auto_start_target", False)),
            "shuffle_accounts": bool(wf.get("shuffle_accounts", False)),
            "max_accounts_per_run": max(0, min(500, int(wf.get("max_accounts_per_run") or 0))),
            "referral_mode": str(wf.get("referral_mode") or "off").strip().lower()
            if str(wf.get("referral_mode") or "off").strip().lower() in ("off", "star", "ring")
            else "off",
            "referral_var": sanitize_var_name(wf.get("referral_var"), default="ref_link"),
            "auto_reschedule_cooldown": bool(wf.get("auto_reschedule_cooldown", False)),
            "snipe_enabled": bool(wf.get("snipe_enabled", False)),
            "snipe_time": str(wf.get("snipe_time") or "").strip()[:12],
            "enabled": enabled_flag,
            "trigger_mode": trigger_mode,
            "schedule_time": daily_times[0] if daily_times else schedule_time,
            "daily_times": daily_times,
            "range_start": range_start,
            "range_end": range_end,
            "interval_minutes": interval_minutes,
            "quiet_hours": quiet_hours,
            "schedule_days": schedule_days,
            "retry_failed_after_minutes": max(0, min(int(wf.get("retry_failed_after_minutes", 0) or 0), 120)),
            "max_consecutive_failures": max_consecutive_failures,
            "consecutive_failures": consecutive_failures,
            "next_cooldown_at": (
                pending_cooldowns.get(wf_id)
                if pending_cooldowns is not None
                else self._get_next_cooldown_at_safe(wf_id)
            ),
            "webhook_enabled": webhook_enabled,
            "webhook_secret": webhook_secret if webhook_enabled else "",
            "next_run_at": next_run_at,
            "monitor_config": monitor_config,
            "monitor_active": monitor_active,
            "edges": edges,
            "is_running": is_running,
            "queue_position": queue_position,
            "last_run": last_run,
        }

    def list_workflows_raw(self) -> List[Dict[str, Any]]:
        """Lightweight read-only workflow list without history/cooldown/monitor enrichment."""
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked(readonly=True)
            return [dict(wf) for wf in data.get("workflows", []) if isinstance(wf, dict)]

    def list_workflows(self) -> List[Dict[str, Any]]:
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked(readonly=True)
            workflows = list(data.get("workflows", []))
        workflows.sort(key=lambda w: 0 if w.get("pinned") else 1)
        history_stats = self._scan_history_stats() if workflows else {}
        monitor_svc = None
        if any(
            str(w.get("trigger_mode") or "") == "monitor" and bool(w.get("enabled", True))
            for w in workflows
        ):
            try:
                from backend.services.keyword_monitor import get_keyword_monitor_service

                monitor_svc = get_keyword_monitor_service()
            except Exception:
                monitor_svc = None
        pending_cooldowns: Optional[Dict[str, str]] = None
        if workflows:
            try:
                from backend.services.workflow_modules.cooldown import get_all_pending_cooldowns

                pending_cooldowns = get_all_pending_cooldowns()
            except Exception:
                pending_cooldowns = {}
        return [
            self._enrich_workflow(
                wf,
                history_stats=history_stats,
                monitor_svc=monitor_svc,
                pending_cooldowns=pending_cooldowns,
            )
            for wf in workflows
        ]

    def get_workflow(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        target: Optional[Dict[str, Any]] = None
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked(readonly=True)
            for wf in data.get("workflows", []):
                if wf.get("id") == safe_id:
                    target = wf
                    break
        if target is None:
            return None
        return self._enrich_workflow(target)

    def _lookup_workflow_name(self, workflow_id: str) -> str:
        """Fast store-cache name lookup without enriching runtime/history fields."""
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked(readonly=True)
            for wf in data.get("workflows", []):
                if wf.get("id") == workflow_id:
                    return str(wf.get("name") or workflow_id)
        return workflow_id

    @staticmethod
    def _normalize_trigger(
        trigger_mode: Optional[str],
        schedule_time: Optional[str],
        range_start: Optional[str],
        range_end: Optional[str],
    ) -> tuple[str, str, str, str]:
        mode = str(trigger_mode or "manual").strip().lower()
        if mode not in {"manual", "daily", "range", "interval", "monitor"}:
            raise ValueError(f"不支持的触发方式: {mode}")

        def _valid_hhmm(val: Optional[str], default: str) -> str:
            cleaned = str(val or default).strip()
            parts = cleaned.split(":")
            if len(parts) not in (2, 3):
                raise ValueError(f"时间格式无效，请使用 HH:MM，例如 08:00（当前: {cleaned}）")
            try:
                h, m = int(parts[0]), int(parts[1])
                if not (0 <= h <= 23 and 0 <= m <= 59):
                    raise ValueError
            except ValueError:
                raise ValueError(f"时间格式无效，请使用 HH:MM，例如 08:00（当前: {cleaned}）")
            return f"{h:02d}:{m:02d}"

        t_sched = _valid_hhmm(schedule_time, "08:00")
        t_start = _valid_hhmm(range_start, "08:00")
        t_end = _valid_hhmm(range_end, "09:00")
        return mode, t_sched, t_start, t_end

    def create_workflow(
        self,
        *,
        name: str,
        description: str = "",
        category: Optional[str] = None,
        account_names: Optional[List[str]] = None,
        account_interval: str = "2-5",
        shuffle_accounts: bool = False,
        max_accounts_per_run: int = 0,
        referral_mode: str = "off",
        referral_var: str = "ref_link",
        auto_reschedule_cooldown: bool = False,
        snipe_enabled: bool = False,
        snipe_time: str = "",
        target_bot: str = "",
        target_bots: Optional[List[str]] = None,
        target_interval: str = "2-5",
        continue_on_target_error: bool = True,
        auto_start_target: bool = False,
        steps: List[Dict[str, Any]],
        edges: Optional[List[Dict[str, Any]]] = None,
        trigger_mode: str = "manual",
        schedule_time: str = "08:00",
        daily_times: Optional[List[str]] = None,
        range_start: str = "08:00",
        range_end: str = "09:00",
        interval_minutes: int = 60,
        quiet_hours: str = "",
        schedule_days: Optional[List[int]] = None,
        retry_failed_after_minutes: int = 0,
        max_consecutive_failures: int = 0,
        webhook_enabled: bool = False,
        monitor_config: Optional[Dict[str, Any]] = None,
        enabled: bool = True,
        pinned: bool = False,
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("任务名称不能为空")
        if len(clean_name) > 100:
            raise ValueError("任务名称不能超过 100 个字符")
        if not steps:
            raise ValueError("请至少添加一个任务节点")

        normalized_targets = normalize_target_bots(target_bots, target_bot, validate=True)
        clean_target_bot = normalized_targets[0] if normalized_targets else ""

        normalized_steps = [normalize_step(step) for step in steps]
        if not any(step.get("enabled", True) for step in normalized_steps):
            raise ValueError("请至少启用一个任务节点")

        mode, t_sched, t_start, t_end = self._normalize_trigger(
            trigger_mode, schedule_time, range_start, range_end
        )
        norm_daily_times = normalize_daily_times(daily_times, t_sched, strict=True)
        t_sched = norm_daily_times[0] if norm_daily_times else t_sched
        norm_interval = normalize_interval_minutes(interval_minutes, 60)
        clean_quiet = str(quiet_hours or "").strip()[:15]
        resolved_category = infer_workflow_category(category, mode)
        if resolved_category == "monitor":
            mode = "monitor"
        normalized_monitor = normalize_monitor_config(
            monitor_config,
            require_keywords=(mode == "monitor"),
        )
        normalized_edges = normalize_edges(edges, normalized_steps)
        cycle = detect_workflow_cycle(normalized_steps, normalized_edges)
        if cycle:
            raise ValueError(f"工作流连线存在循环回路（{' → '.join(cycle)}），请断开闭环后再保存")
        now = utc_now_iso()
        wh_enabled = bool(webhook_enabled)
        wf = {
            "id": f"wf_{uuid.uuid4().hex[:12]}",
            "name": clean_name,
            "description": str(description or "").strip()[:300],
            "category": resolved_category,
            "tags": normalize_workflow_tags(tags),
            "account_names": self._normalize_account_names(account_names),
            "account_interval": str(account_interval or "2-5").strip() or "2-5",
            "shuffle_accounts": bool(shuffle_accounts),
            "max_accounts_per_run": max(0, min(500, int(max_accounts_per_run or 0))),
            "referral_mode": str(referral_mode or "off").strip().lower()
            if str(referral_mode or "off").strip().lower() in ("off", "star", "ring")
            else "off",
            "referral_var": sanitize_var_name(referral_var, default="ref_link"),
            "auto_reschedule_cooldown": bool(auto_reschedule_cooldown),
            "snipe_enabled": bool(snipe_enabled),
            "snipe_time": str(snipe_time or "").strip()[:12],
            "target_bot": clean_target_bot,
            "target_bots": normalized_targets,
            "target_interval": str(target_interval or "2-5").strip() or "2-5",
            "continue_on_target_error": bool(continue_on_target_error),
            "auto_start_target": bool(auto_start_target),
            "trigger_mode": mode,
            "schedule_time": t_sched,
            "daily_times": norm_daily_times,
            "range_start": t_start,
            "range_end": t_end,
            "interval_minutes": norm_interval,
            "quiet_hours": clean_quiet,
            "schedule_days": normalize_schedule_days(schedule_days),
            "retry_failed_after_minutes": max(0, min(int(retry_failed_after_minutes or 0), 120)),
            "max_consecutive_failures": max(0, min(int(max_consecutive_failures or 0), 20)),
            "consecutive_failures": 0,
            "webhook_enabled": wh_enabled,
            "webhook_secret": generate_webhook_secret() if wh_enabled else "",
            "monitor_config": normalized_monitor,
            "enabled": bool(enabled),
            "pinned": bool(pinned),
            "steps": normalized_steps,
            "edges": normalized_edges,
            "created_at": now,
            "updated_at": now,
        }

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            data["workflows"].insert(0, wf)
            self._save_store_unlocked(data)

        return self._enrich_workflow(wf)

    def update_workflow(
        self,
        workflow_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        category: Optional[str] = None,
        account_names: Optional[List[str]] = None,
        account_interval: Optional[str] = None,
        shuffle_accounts: Optional[bool] = None,
        max_accounts_per_run: Optional[int] = None,
        referral_mode: Optional[str] = None,
        referral_var: Optional[str] = None,
        auto_reschedule_cooldown: Optional[bool] = None,
        snipe_enabled: Optional[bool] = None,
        snipe_time: Optional[str] = None,
        target_bot: Optional[str] = None,
        target_bots: Optional[List[str]] = None,
        target_interval: Optional[str] = None,
        continue_on_target_error: Optional[bool] = None,
        auto_start_target: Optional[bool] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        edges: Optional[List[Dict[str, Any]]] = None,
        trigger_mode: Optional[str] = None,
        schedule_time: Optional[str] = None,
        daily_times: Optional[List[str]] = None,
        range_start: Optional[str] = None,
        range_end: Optional[str] = None,
        interval_minutes: Optional[int] = None,
        quiet_hours: Optional[str] = None,
        schedule_days: Optional[List[int]] = None,
        retry_failed_after_minutes: Optional[int] = None,
        max_consecutive_failures: Optional[int] = None,
        webhook_enabled: Optional[bool] = None,
        monitor_config: Optional[Dict[str, Any]] = None,
        enabled: Optional[bool] = None,
        pinned: Optional[bool] = None,
        tags: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = data.get("workflows", [])
            target = next((w for w in workflows if w.get("id") == safe_id), None)
            if target is None:
                return None

            prev_snapshot = copy.deepcopy(target)
            if name is not None:
                clean_name = str(name).strip()
                if not clean_name:
                    raise ValueError("任务名称不能为空")
                if len(clean_name) > 100:
                    raise ValueError("任务名称不能超过 100 个字符")
                target["name"] = clean_name
            if description is not None:
                target["description"] = str(description).strip()[:300]
            if tags is not None:
                target["tags"] = normalize_workflow_tags(tags)
            if account_names is not None:
                target["account_names"] = self._normalize_account_names(account_names)
            if account_interval is not None:
                target["account_interval"] = str(account_interval).strip() or "2-5"
            if shuffle_accounts is not None:
                target["shuffle_accounts"] = bool(shuffle_accounts)
            if max_accounts_per_run is not None:
                target["max_accounts_per_run"] = max(0, min(500, int(max_accounts_per_run or 0)))
            if referral_mode is not None:
                rm = str(referral_mode or "off").strip().lower()
                target["referral_mode"] = rm if rm in ("off", "star", "ring") else "off"
            if referral_var is not None:
                target["referral_var"] = sanitize_var_name(referral_var, default="ref_link")
            if auto_reschedule_cooldown is not None:
                target["auto_reschedule_cooldown"] = bool(auto_reschedule_cooldown)
            if snipe_enabled is not None:
                target["snipe_enabled"] = bool(snipe_enabled)
            if snipe_time is not None:
                target["snipe_time"] = str(snipe_time or "").strip()[:12]
            if target_bots is not None:
                norm_targets = normalize_target_bots(target_bots, validate=True)
                target["target_bots"] = norm_targets
                target["target_bot"] = norm_targets[0] if norm_targets else ""
            elif target_bot is not None:
                norm_targets = normalize_target_bots(None, target_bot, validate=True)
                target["target_bots"] = norm_targets
                target["target_bot"] = norm_targets[0] if norm_targets else ""
            if target_interval is not None:
                target["target_interval"] = str(target_interval).strip() or "2-5"
            if continue_on_target_error is not None:
                target["continue_on_target_error"] = bool(continue_on_target_error)
            if auto_start_target is not None:
                target["auto_start_target"] = bool(auto_start_target)
            if any(v is not None for v in (trigger_mode, schedule_time, range_start, range_end)):
                mode, t_sched, t_start, t_end = self._normalize_trigger(
                    trigger_mode if trigger_mode is not None else target.get("trigger_mode", "manual"),
                    schedule_time if schedule_time is not None else target.get("schedule_time", "08:00"),
                    range_start if range_start is not None else target.get("range_start", "08:00"),
                    range_end if range_end is not None else target.get("range_end", "09:00"),
                )
                target["trigger_mode"] = mode
                target["schedule_time"] = t_sched
                target["range_start"] = t_start
                target["range_end"] = t_end
                if daily_times is None and schedule_time is not None:
                    target["daily_times"] = [t_sched]
            if daily_times is not None:
                norm_dt = normalize_daily_times(daily_times, target.get("schedule_time", "08:00"), strict=True)
                target["daily_times"] = norm_dt
                target["schedule_time"] = norm_dt[0]
            if interval_minutes is not None:
                target["interval_minutes"] = normalize_interval_minutes(interval_minutes, 60)
            if quiet_hours is not None:
                target["quiet_hours"] = str(quiet_hours or "").strip()[:15]
            if schedule_days is not None:
                target["schedule_days"] = normalize_schedule_days(schedule_days)
            if retry_failed_after_minutes is not None:
                target["retry_failed_after_minutes"] = max(
                    0, min(int(retry_failed_after_minutes or 0), 120)
                )
            if max_consecutive_failures is not None:
                target["max_consecutive_failures"] = max(
                    0, min(int(max_consecutive_failures or 0), 20)
                )
            if webhook_enabled is not None:
                wh_on = bool(webhook_enabled)
                target["webhook_enabled"] = wh_on
                if wh_on and not str(target.get("webhook_secret") or "").strip():
                    target["webhook_secret"] = generate_webhook_secret()
            if category is not None:
                target["category"] = infer_workflow_category(category, target.get("trigger_mode", "manual"))
            elif "category" not in target:
                target["category"] = infer_workflow_category(None, target.get("trigger_mode", "manual"))
            if monitor_config is not None or target.get("trigger_mode") == "monitor":
                merged_mon = monitor_config if monitor_config is not None else target.get("monitor_config")
                target["monitor_config"] = normalize_monitor_config(
                    merged_mon,
                    require_keywords=(target.get("trigger_mode") == "monitor"),
                )
            if enabled is not None:
                target["enabled"] = bool(enabled)
                if enabled:
                    target["consecutive_failures"] = 0
            if pinned is not None:
                target["pinned"] = bool(pinned)
            if steps is not None:
                if not steps:
                    raise ValueError("请至少添加一个任务节点")
                normalized_steps = [normalize_step(step) for step in steps]
                if not any(step.get("enabled", True) for step in normalized_steps):
                    raise ValueError("请至少启用一个任务节点")
                target["steps"] = normalized_steps
                next_edges = normalize_edges(edges, normalized_steps)
                cycle = detect_workflow_cycle(normalized_steps, next_edges)
                if cycle:
                    raise ValueError(f"工作流连线存在循环回路（{' → '.join(cycle)}），请断开闭环后再保存")
                target["edges"] = next_edges
            elif edges is not None:
                next_edges = normalize_edges(edges, target.get("steps", []))
                cycle = detect_workflow_cycle(target.get("steps", []), next_edges)
                if cycle:
                    raise ValueError(f"工作流连线存在循环回路（{' → '.join(cycle)}），请断开闭环后再保存")
                target["edges"] = next_edges

            target["updated_at"] = utc_now_iso()
            self._save_store_unlocked(data)
            updated = dict(target)

        # Record lightweight snapshot for rollback when substantive config changes
        try:
            from backend.services.workflow_modules.versions import (
                record_workflow_version,
                summarize_workflow_diff,
            )

            meaningful_change = any(
                k is not None
                for k in (
                    name,
                    description,
                    account_names,
                    account_interval,
                    shuffle_accounts,
                    max_accounts_per_run,
                    referral_mode,
                    referral_var,
                    auto_reschedule_cooldown,
                    snipe_enabled,
                    snipe_time,
                    target_bot,
                    target_bots,
                    target_interval,
                    continue_on_target_error,
                    auto_start_target,
                    steps,
                    edges,
                    trigger_mode,
                    schedule_time,
                    daily_times,
                    range_start,
                    range_end,
                    interval_minutes,
                    quiet_hours,
                    schedule_days,
                    retry_failed_after_minutes,
                    max_consecutive_failures,
                    webhook_enabled,
                    monitor_config,
                    category,
                )
            )
            if meaningful_change:
                record_workflow_version(
                    prev_snapshot,
                    reason="update",
                    summary=summarize_workflow_diff(prev_snapshot, updated),
                )
        except Exception:
            pass

        if enabled is False:
            try:
                from backend.services.workflow_modules.cooldown import remove_cooldown_entries_for_workflow

                remove_cooldown_entries_for_workflow(safe_id)
            except Exception:
                pass
        return self._enrich_workflow(updated)

    def rotate_webhook_secret(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            target = next((w for w in data.get("workflows", []) if w.get("id") == safe_id), None)
            if target is None:
                return None
            target["webhook_enabled"] = True
            target["webhook_secret"] = generate_webhook_secret()
            target["updated_at"] = utc_now_iso()
            self._save_store_unlocked(data)
            updated = dict(target)
        return self._enrich_workflow(updated)

    def verify_webhook_secret(self, workflow_id: str, provided_secret: str) -> Optional[Dict[str, Any]]:
        import hmac

        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        wf = self.get_workflow(safe_id)
        if not wf or not wf.get("webhook_enabled"):
            return None
        expected = str(wf.get("webhook_secret") or "").strip()
        provided = str(provided_secret or "").strip()
        if not expected or not provided or not hmac.compare_digest(expected, provided):
            return None
        return wf

    def _record_circuit_breaker_outcome(self, workflow_id: str, *, succeeded: bool) -> tuple[int, bool]:
        """Update consecutive failure counter; returns (count, auto_paused)."""
        auto_paused = False
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            target = next((w for w in data.get("workflows", []) if w.get("id") == workflow_id), None)
            if target is None:
                return 0, False
            if succeeded:
                changed = False
                if int(target.get("consecutive_failures") or 0) != 0:
                    target["consecutive_failures"] = 0
                    changed = True
                if "last_failure_snapshot" in target:
                    target.pop("last_failure_snapshot", None)
                    changed = True
                if changed:
                    self._save_store_unlocked(data)
                return 0, False
            nxt = int(target.get("consecutive_failures") or 0) + 1
            target["consecutive_failures"] = nxt
            limit = max(0, min(int(target.get("max_consecutive_failures") or 0), 20))
            if limit > 0 and nxt >= limit and target.get("enabled", True):
                target["enabled"] = False
                auto_paused = True
            self._save_store_unlocked(data)
            return nxt, auto_paused

    def save_failure_snapshot(self, workflow_id: str, snapshot: Optional[Dict[str, Any]]) -> None:
        """Persist or clear the latest Bot failure snapshot for self-healing diagnostics."""
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            target = next((w for w in data.get("workflows", []) if w.get("id") == workflow_id), None)
            if target is None:
                return
            if snapshot is None:
                target.pop("last_failure_snapshot", None)
            else:
                target["last_failure_snapshot"] = snapshot
            self._save_store_unlocked(data)

    def reset_consecutive_failures(self, workflow_id: str) -> None:
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            target = next((w for w in data.get("workflows", []) if w.get("id") == workflow_id), None)
            if target is None:
                return
            target["consecutive_failures"] = 0
            self._save_store_unlocked(data)

    def delete_workflow(self, workflow_id: str) -> bool:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        active_task = self._active_tasks.get(safe_id)
        _cancel_task_safely(active_task)
        retry_task = self._pending_retry_tasks.pop(safe_id, None)
        _cancel_task_safely(retry_task)

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = data.get("workflows", [])
            next_list = [w for w in workflows if w.get("id") != safe_id]
            if len(next_list) == len(workflows):
                return False
            data["workflows"] = next_list
            self._save_store_unlocked(data)

        if safe_id in self._run_queue_order:
            self._run_queue_order.remove(safe_id)
            self._recompute_queue_positions()
        self._active_runs.pop(safe_id, None)
        self._active_tasks.pop(safe_id, None)
        with self._history_lock:
            self._latest_history_cache.pop(safe_id, None)
            self._history_entries_cache.pop(safe_id, None)
            try:
                hist = self._history_file(safe_id, ensure_dir=False)
                if hist.exists():
                    hist.unlink()
            except Exception:
                pass
        delete_indexed_workflow_history(safe_id)
        try:
            from backend.services.workflow_modules.cooldown import remove_cooldown_entries_for_workflow

            remove_cooldown_entries_for_workflow(safe_id)
        except Exception:
            pass
        try:
            from backend.services.workflow_modules.versions import delete_workflow_versions

            delete_workflow_versions(safe_id)
        except Exception:
            pass
        return True

    def list_workflow_versions(self, workflow_id: str) -> List[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        from backend.services.workflow_modules.versions import list_workflow_versions as _list_vers

        return _list_vers(safe_id)

    def rollback_workflow_version(self, workflow_id: str, version_id: str) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        from backend.services.workflow_modules.versions import (
            SNAPSHOT_FIELDS,
            get_workflow_version,
            record_workflow_version,
        )

        ver = get_workflow_version(safe_id, version_id)
        if ver is None or not isinstance(ver.get("snapshot"), dict):
            return None
        snap = ver["snapshot"]
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = data.get("workflows", [])
            target = next((w for w in workflows if w.get("id") == safe_id), None)
            if target is None:
                return None
            record_workflow_version(
                copy.deepcopy(target),
                reason="before_rollback",
                summary=f"回滚至 {str(ver.get('created_at') or '')[:19]} 前快照",
            )
            for field in SNAPSHOT_FIELDS:
                if field in snap:
                    target[field] = copy.deepcopy(snap[field])
            # Re-validate steps/edges safely
            if target.get("steps"):
                target["steps"] = [normalize_step(s) for s in target["steps"]]
                target["edges"] = normalize_edges(target.get("edges"), target["steps"])
            target["updated_at"] = utc_now_iso()
            self._save_store_unlocked(data)
            restored = dict(target)
        return self._enrich_workflow(restored)

    def duplicate_workflow(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        existing = self.get_workflow(workflow_id)
        if not existing:
            return None
        id_map: Dict[str, str] = {"trigger": "trigger"}
        raw_steps = list(existing.get("steps", []))
        for step in raw_steps:
            id_map[str(step.get("id"))] = uuid.uuid4().hex[:10]
        cloned_steps: List[Dict[str, Any]] = []
        for step in raw_steps:
            old_id = str(step.get("id"))
            cloned_step = {**step, "id": id_map[old_id]}
            # Remap dual-branch condition targets to the newly minted step IDs
            if cloned_step.get("type") == "condition":
                t_ref = str(cloned_step.get("true_step_id") or "").strip()
                f_ref = str(cloned_step.get("false_step_id") or "").strip()
                if t_ref:
                    cloned_step["true_step_id"] = id_map.get(t_ref, "")
                if f_ref:
                    cloned_step["false_step_id"] = id_map.get(f_ref, "")
            cloned_steps.append(cloned_step)
        cloned_edges = [
            {
                "id": f"e_{id_map.get(e['source'], e['source'])}_{id_map.get(e['target'], e['target'])}",
                "source": id_map.get(e["source"], e["source"]),
                "target": id_map.get(e["target"], e["target"]),
                **(
                    {"branch": str(e["branch"]).strip().lower()}
                    if str(e.get("branch") or "").strip().lower() in ("true", "false")
                    else {}
                ),
            }
            for e in existing.get("edges", [])
            if e.get("source") in id_map and e.get("target") in id_map
        ]
        return self.create_workflow(
            name=f"{existing['name']} (副本)",
            description=existing.get("description", ""),
            category=existing.get("category"),
            account_names=existing.get("account_names", ["*"]),
            account_interval=existing.get("account_interval", "2-5"),
            shuffle_accounts=bool(existing.get("shuffle_accounts", False)),
            max_accounts_per_run=max(0, min(500, int(existing.get("max_accounts_per_run") or 0))),
            referral_mode=str(existing.get("referral_mode") or "off"),
            referral_var=str(existing.get("referral_var") or "ref_link"),
            auto_reschedule_cooldown=bool(existing.get("auto_reschedule_cooldown", False)),
            snipe_enabled=bool(existing.get("snipe_enabled", False)),
            snipe_time=str(existing.get("snipe_time") or ""),
            target_bot=existing.get("target_bot", ""),
            target_bots=existing.get("target_bots"),
            tags=list(existing.get("tags") or []),
            target_interval=existing.get("target_interval", "2-5"),
            continue_on_target_error=bool(existing.get("continue_on_target_error", True)),
            auto_start_target=bool(existing.get("auto_start_target", False)),
            steps=cloned_steps,
            edges=cloned_edges or None,
            trigger_mode=existing.get("trigger_mode", "manual"),
            schedule_time=existing.get("schedule_time", "08:00"),
            daily_times=existing.get("daily_times"),
            range_start=existing.get("range_start", "08:00"),
            range_end=existing.get("range_end", "09:00"),
            interval_minutes=int(existing.get("interval_minutes", 60) or 60),
            quiet_hours=existing.get("quiet_hours", ""),
            schedule_days=existing.get("schedule_days"),
            retry_failed_after_minutes=int(existing.get("retry_failed_after_minutes", 0) or 0),
            max_consecutive_failures=int(existing.get("max_consecutive_failures", 0) or 0),
            webhook_enabled=False,
            monitor_config=existing.get("monitor_config"),
            enabled=existing.get("enabled", True),
        )

    def get_history(self, workflow_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        path = self._history_file(workflow_id, ensure_dir=False)
        entries = self._read_history_entries_cached(path)
        if not entries:
            return []
        return [dict(item) for item in entries[: max(1, limit)] if isinstance(item, dict)]

    def _save_history_entry(
        self,
        workflow_id: str,
        entry: Dict[str, Any],
        *,
        workflow_name: Optional[str] = None,
    ) -> None:
        path = self._history_file(workflow_id)
        with self._history_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = list(self._read_history_entries_unlocked(path))[: self._history_max_entries]
            existing.insert(0, entry)
            existing = existing[: self._history_max_entries]
            try:
                atomic_write_json(path, existing, indent=2)
                try:
                    st = path.stat()
                    path_str = str(path)
                    summary = self._build_history_summary(existing[0] if existing else None)
                    self._put_latest_history_cache_unlocked(
                        workflow_id, path_str, st.st_mtime_ns, st.st_size, summary
                    )
                    self._put_history_entries_cache_unlocked(
                        workflow_id, path_str, st.st_mtime_ns, st.st_size, existing
                    )
                except OSError:
                    self._latest_history_cache.pop(workflow_id, None)
                    self._history_entries_cache.pop(workflow_id, None)
            except Exception as exc:
                logger.warning("Failed to save workflow history for %s: %s", workflow_id, exc)
        try:
            wf_name = str(workflow_name or "").strip() or self._lookup_workflow_name(workflow_id)
            index_workflow_run_entry(workflow_id, wf_name, entry)
        except Exception:
            pass

    async def _save_history_entry_async(
        self,
        workflow_id: str,
        entry: Dict[str, Any],
        *,
        workflow_name: Optional[str] = None,
    ) -> None:
        """Persist workflow run history in a worker thread to avoid blocking the asyncio event loop."""
        await asyncio.to_thread(
            self._save_history_entry,
            workflow_id,
            entry,
            workflow_name=workflow_name,
        )

    def export_workflows(self) -> List[Dict[str, Any]]:
        """Export clean workflow definitions for full-config backup."""
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = list(data.get("workflows", []))
        exported: List[Dict[str, Any]] = []
        for wf in workflows:
            if not isinstance(wf, dict):
                continue
            item = dict(wf)
            item.pop("is_running", None)
            item.pop("last_run", None)
            item.pop("monitor_active", None)
            item.pop("next_run_at", None)
            item.pop("webhook_secret", None)
            exported.append(item)
        return exported

    def export_single_workflow(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Export a single sanitized workflow for sharing (strips account bindings & runtime fields)."""
        wf = self.get_workflow(workflow_id)
        if not wf:
            return None
        return {
            "schema_version": 1,
            "name": wf.get("name", ""),
            "description": wf.get("description", ""),
            "category": wf.get("category", "workflow"),
            "tags": normalize_workflow_tags(wf.get("tags")),
            "target_bot": wf.get("target_bot", ""),
            "target_bots": wf.get("target_bots", []),
            "target_interval": wf.get("target_interval", "2-5"),
            "continue_on_target_error": bool(wf.get("continue_on_target_error", True)),
            "auto_start_target": bool(wf.get("auto_start_target", False)),
            "account_names": ["*"],
            "account_interval": wf.get("account_interval", "2-5"),
            "shuffle_accounts": bool(wf.get("shuffle_accounts", False)),
            "max_accounts_per_run": max(0, min(500, int(wf.get("max_accounts_per_run") or 0))),
            "referral_mode": str(wf.get("referral_mode") or "off").strip().lower()
            if str(wf.get("referral_mode") or "off").strip().lower() in ("off", "star", "ring")
            else "off",
            "referral_var": sanitize_var_name(wf.get("referral_var"), default="ref_link"),
            "auto_reschedule_cooldown": bool(wf.get("auto_reschedule_cooldown", False)),
            "snipe_enabled": bool(wf.get("snipe_enabled", False)),
            "snipe_time": str(wf.get("snipe_time") or "").strip()[:12],
            "trigger_mode": wf.get("trigger_mode", "manual"),
            "schedule_time": wf.get("schedule_time", "08:00"),
            "daily_times": wf.get("daily_times", []),
            "range_start": wf.get("range_start", "08:00"),
            "range_end": wf.get("range_end", "09:00"),
            "interval_minutes": int(wf.get("interval_minutes", 60) or 60),
            "quiet_hours": wf.get("quiet_hours", ""),
            "schedule_days": wf.get("schedule_days", []),
            "retry_failed_after_minutes": int(wf.get("retry_failed_after_minutes", 0) or 0),
            "max_consecutive_failures": int(wf.get("max_consecutive_failures", 0) or 0),
            "monitor_config": wf.get("monitor_config", {}),
            "enabled": True,
            "steps": wf.get("steps", []),
            "edges": wf.get("edges", []),
        }

    def batch_action(
        self,
        workflow_ids: List[str],
        action: str,
    ) -> Dict[str, Any]:
        """Atomically enable, disable, delete, or export multiple workflows in a single store lock."""
        clean_action = str(action or "").strip().lower()
        if clean_action not in ("enable", "disable", "delete", "export"):
            raise ValueError("不支持的批量操作类型，仅支持 enable / disable / delete / export")

        unique_ids: List[str] = []
        seen: set[str] = set()
        for raw_id in workflow_ids or []:
            sid = validate_storage_name(str(raw_id or "").strip(), field_name="workflow_id")
            if sid not in seen:
                seen.add(sid)
                unique_ids.append(sid)

        if not unique_ids:
            raise ValueError("请至少选择一条任务")
        if len(unique_ids) > 200:
            raise ValueError("单次批量操作最多支持 200 条任务")

        if clean_action == "export":
            exported: List[Dict[str, Any]] = []
            missing: List[str] = []
            for wid in unique_ids:
                item = self.export_single_workflow(wid)
                if item is not None:
                    exported.append(item)
                else:
                    missing.append(wid)
            return {
                "action": clean_action,
                "affected": len(exported),
                "missing": missing,
                "items": exported,
            }

        target_set = set(unique_ids)
        now = utc_now_iso()
        affected_ids: List[str] = []

        if clean_action == "delete":
            for wid in unique_ids:
                _cancel_task_safely(self._active_tasks.get(wid))
                _cancel_task_safely(self._pending_retry_tasks.pop(wid, None))

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = list(data.get("workflows", []))
            if clean_action == "delete":
                next_list: List[Dict[str, Any]] = []
                for w in workflows:
                    wid = str(w.get("id") or "")
                    if wid in target_set:
                        affected_ids.append(wid)
                    else:
                        next_list.append(w)
                if affected_ids:
                    data["workflows"] = next_list
                    self._save_store_unlocked(data)
            else:
                new_enabled = clean_action == "enable"
                changed = False
                for w in workflows:
                    wid = str(w.get("id") or "")
                    if wid in target_set:
                        w["enabled"] = new_enabled
                        if new_enabled:
                            w["consecutive_failures"] = 0
                        w["updated_at"] = now
                        affected_ids.append(wid)
                        changed = True
                if changed:
                    data["workflows"] = workflows
                    self._save_store_unlocked(data)

        if clean_action == "delete":
            queue_changed = False
            for wid in affected_ids:
                if wid in self._run_queue_order:
                    self._run_queue_order.remove(wid)
                    queue_changed = True
                self._active_runs.pop(wid, None)
                self._active_tasks.pop(wid, None)
                with self._history_lock:
                    self._latest_history_cache.pop(wid, None)
                    self._history_entries_cache.pop(wid, None)
                    try:
                        hist = self._history_file(wid, ensure_dir=False)
                        if hist.exists():
                            hist.unlink()
                    except Exception:
                        pass
                delete_indexed_workflow_history(wid)
            if queue_changed:
                self._recompute_queue_positions()
        if clean_action in ("delete", "disable"):
            try:
                from backend.services.workflow_modules.cooldown import remove_cooldown_entries_for_workflow

                for wid in affected_ids:
                    remove_cooldown_entries_for_workflow(wid)
            except Exception:
                pass

        affected_set = set(affected_ids)
        missing = [wid for wid in unique_ids if wid not in affected_set]
        return {
            "action": clean_action,
            "affected": len(affected_ids),
            "missing": missing,
            "items": [],
        }

    @staticmethod
    def _hhmm_to_minutes(hhmm: str) -> int:
        raw = str(hhmm or "08:00").strip()
        parts = raw.split(":")
        try:
            h = max(0, min(23, int(parts[0])))
            m = max(0, min(59, int(parts[1]))) if len(parts) > 1 else 0
            return h * 60 + m
        except Exception:
            return 8 * 60

    @staticmethod
    def _minutes_to_hhmm(total_minutes: int) -> str:
        norm = int(total_minutes) % (24 * 60)
        return f"{norm // 60:02d}:{norm % 60:02d}"

    def get_schedule_overview(self) -> Dict[str, Any]:
        """Return 24-hour firing distribution, cooldown slots, quiet hours, and burst-conflict analysis."""
        workflows = self.list_workflows()
        hours: List[Dict[str, Any]] = [
            {"hour": h, "label": f"{h:02d}:00", "count": 0, "workflow_ids": []}
            for h in range(24)
        ]
        items: List[Dict[str, Any]] = []
        interval_count = 0

        global_quiet_hours = ""
        try:
            from backend.services.config import get_config_service

            global_quiet_hours = str(
                (get_config_service().get_global_settings() or {}).get("notify_quiet_hours") or ""
            ).strip()
        except Exception:
            pass

        cooldown_slots: List[Dict[str, str]] = []
        try:
            from backend.services.workflow_modules.cooldown import get_all_pending_cooldowns

            wf_name_map = {str(w.get("id") or ""): str(w.get("name") or "") for w in workflows}
            for wf_id, run_at in sorted(get_all_pending_cooldowns().items(), key=lambda kv: kv[1]):
                cooldown_slots.append(
                    {
                        "workflow_id": wf_id,
                        "workflow_name": wf_name_map.get(wf_id, wf_id),
                        "run_at": str(run_at),
                    }
                )
        except Exception:
            pass

        for wf in workflows:
            if wf.get("enabled") is False:
                continue
            mode = str(wf.get("trigger_mode") or "manual")
            if mode == "interval":
                interval_count += 1
                continue
            if mode not in ("daily", "range"):
                continue

            targets = list(wf.get("target_bots") or [])
            if not targets and wf.get("target_bot"):
                targets = [wf["target_bot"]]

            if mode == "daily":
                slots = normalize_daily_times(
                    wf.get("daily_times"),
                    str(wf.get("schedule_time") or "08:00"),
                    strict=False,
                )
                for slot_time in slots:
                    start_min = self._hhmm_to_minutes(slot_time)
                    start_hour = start_min // 60
                    hours[start_hour]["count"] += 1
                    if wf["id"] not in hours[start_hour]["workflow_ids"]:
                        hours[start_hour]["workflow_ids"].append(wf["id"])
                    items.append(
                        {
                            "id": wf["id"],
                            "name": wf.get("name", ""),
                            "trigger_mode": mode,
                            "schedule_time": slot_time,
                            "range_start": wf.get("range_start", "08:00"),
                            "range_end": wf.get("range_end", "09:00"),
                            "schedule_days": list(wf.get("schedule_days") or []),
                            "next_run_at": wf.get("next_run_at"),
                            "start_minute": start_min,
                            "end_minute": start_min,
                            "hour": start_hour,
                            "accounts_count": len(wf.get("account_names") or []),
                            "targets_count": len(targets),
                        }
                    )
            else:
                start_str = str(wf.get("range_start") or "08:00")
                end_str = str(wf.get("range_end") or start_str)
                start_min = self._hhmm_to_minutes(start_str)
                end_min = self._hhmm_to_minutes(end_str)
                start_hour = start_min // 60
                hours[start_hour]["count"] += 1
                if wf["id"] not in hours[start_hour]["workflow_ids"]:
                    hours[start_hour]["workflow_ids"].append(wf["id"])
                items.append(
                    {
                        "id": wf["id"],
                        "name": wf.get("name", ""),
                        "trigger_mode": mode,
                        "schedule_time": wf.get("schedule_time", "08:00"),
                        "range_start": start_str,
                        "range_end": end_str,
                        "schedule_days": list(wf.get("schedule_days") or []),
                        "next_run_at": wf.get("next_run_at"),
                        "start_minute": start_min,
                        "end_minute": end_min,
                        "hour": start_hour,
                        "accounts_count": len(wf.get("account_names") or []),
                        "targets_count": len(targets),
                    }
                )

        items.sort(key=lambda x: (x["start_minute"], x["name"]))

        # Detect burst clusters: >= 2 daily workflows within a 5-minute window
        daily_items = [it for it in items if it["trigger_mode"] == "daily"]
        conflicts: List[Dict[str, Any]] = []
        idx = 0
        while idx < len(daily_items):
            cluster = [daily_items[idx]]
            anchor = daily_items[idx]["start_minute"]
            j = idx + 1
            while j < len(daily_items) and (daily_items[j]["start_minute"] - anchor) < 5:
                cluster.append(daily_items[j])
                j += 1
            if len(cluster) >= 2:
                conflicts.append(
                    {
                        "window": f"{self._minutes_to_hhmm(cluster[0]['start_minute'])}–{self._minutes_to_hhmm(cluster[-1]['start_minute'])}",
                        "count": len(cluster),
                        "workflow_ids": [c["id"] for c in cluster],
                        "workflow_names": [c["name"] for c in cluster],
                    }
                )
            idx = j

        peak_hour = max(hours, key=lambda h: h["count"]) if hours else {"hour": 0, "count": 0}
        return {
            "total_scheduled": len(items),
            "daily_count": len(daily_items),
            "range_count": len(items) - len(daily_items),
            "interval_count": interval_count,
            "global_quiet_hours": global_quiet_hours,
            "cooldown_slots": cooldown_slots,
            "peak_hour": peak_hour["hour"] if peak_hour["count"] > 0 else None,
            "peak_count": peak_hour["count"],
            "hours": hours,
            "conflicts": conflicts,
            "items": items,
        }

    def stagger_schedules(self, gap_minutes: int = 5, *, dry_run: bool = False) -> Dict[str, Any]:
        """Spread colliding enabled daily workflows apart by at least gap_minutes to prevent FloodWait/RAM spikes."""
        safe_gap = max(2, min(int(gap_minutes or 5), 60))
        changes: List[Dict[str, Any]] = []
        now = utc_now_iso()

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = list(data.get("workflows", []))
            daily_entries = [
                (idx, self._hhmm_to_minutes(str(w.get("schedule_time") or "08:00")))
                for idx, w in enumerate(workflows)
                if w.get("enabled") is not False and str(w.get("trigger_mode") or "") == "daily"
            ]
            daily_entries.sort(key=lambda pair: (pair[1], str(workflows[pair[0]].get("name") or "")))

            last_assigned: Optional[int] = None
            for idx, cur_min in daily_entries:
                wf = workflows[idx]
                target_min = cur_min
                if last_assigned is not None and (target_min - last_assigned) < safe_gap:
                    target_min = last_assigned + safe_gap
                last_assigned = target_min

                new_hhmm = self._minutes_to_hhmm(target_min)
                old_hhmm = str(wf.get("schedule_time") or "08:00")
                if new_hhmm != old_hhmm:
                    if not dry_run:
                        wf["schedule_time"] = new_hhmm
                        existing_dts = normalize_daily_times(wf.get("daily_times"), old_hhmm, strict=False)
                        if existing_dts:
                            existing_dts[0] = new_hhmm
                            wf["daily_times"] = sorted(dict.fromkeys(existing_dts))
                        else:
                            wf["daily_times"] = [new_hhmm]
                        wf["updated_at"] = now
                    changes.append(
                        {
                            "id": wf.get("id", ""),
                            "name": wf.get("name", ""),
                            "before": old_hhmm,
                            "after": new_hhmm,
                        }
                    )

            if changes and not dry_run:
                data["workflows"] = workflows
                self._save_store_unlocked(data)

        return {
            "gap_minutes": safe_gap,
            "dry_run": bool(dry_run),
            "updated_count": len(changes),
            "changes": changes,
        }

    # ============ 可复用动作宏 / 节点组插件 (Action Macros) ============

    @staticmethod
    def _builtin_macros() -> List[Dict[str, Any]]:
        return [
            {
                "id": "builtin_checkin_points",
                "name": "标准签到 + 积分提取",
                "description": "点击签到按钮并校验回复关键词，自动正则提取积分记入账本",
                "category": "scheduled",
                "builtin": True,
                "steps": [
                    {"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False},
                    {
                        "type": "check_result",
                        "success_keywords": "签到成功, 已签到, 获得",
                        "failure_keywords": "失败, 错误",
                        "extract_regex": r"(\d+(?:\.\d+)?)\s*(?:积分|分|币|GB|MB)",
                        "save_as": "pts",
                        "wait_timeout": 8,
                    },
                ],
            },
            {
                "id": "builtin_join_verify_checkin",
                "name": "自动加群过验证 + 回归签到",
                "description": "自动识别机器人要求加入的频道/群组，完成验证后点击签到",
                "category": "workflow",
                "builtin": True,
                "steps": [
                    {"type": "auto_join_required", "auto_verify_group": True, "resend_start_after_join": True, "use_ai_verify": True},
                    {"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False},
                    {"type": "check_result", "success_keywords": "成功, 已签到", "failure_keywords": "失败", "wait_timeout": 8},
                ],
            },
            {
                "id": "builtin_monitor_forward_notify",
                "name": "监控命中转发 + 推送通知",
                "description": "将监控命中的消息转发至收藏夹 (me) 并立即推送系统告警",
                "category": "monitor",
                "builtin": True,
                "steps": [
                    {"type": "forward_message", "target_chat": "me", "mode": "forward"},
                    {
                        "type": "push_notify",
                        "channel": "default",
                        "title": "TG-SignPulse 关键词命中",
                        "body": "关键词「{keyword}」\n来源：{chat_title}\n内容：{text}",
                        "include_url": True,
                    },
                ],
            },
            {
                "id": "builtin_webhook_report",
                "name": "提取结果 + Webhook 上报",
                "description": "从回复中提取关键数值并通过安全 HTTP POST 上报到外部接口",
                "category": "workflow",
                "builtin": True,
                "steps": [
                    {
                        "type": "check_result",
                        "success_keywords": "成功, 积分, 余额",
                        "extract_regex": r"(\d+(?:\.\d+)?)",
                        "save_as": "metric",
                        "wait_timeout": 8,
                    },
                    {
                        "type": "http_request",
                        "method": "POST",
                        "url": "https://example.com/webhook",
                        "body": '{"account": "{account}", "metric": "{metric}"}',
                        "timeout": 10,
                        "expect_status": "2xx",
                    },
                ],
            },
        ]

    def _macros_file(self) -> Path:
        return self._workflows_dir() / "macros.json"

    def _load_custom_macros_unlocked(self) -> List[Dict[str, Any]]:
        path = self._macros_file()
        if not path.exists():
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
            if isinstance(raw, dict) and isinstance(raw.get("macros"), list):
                return [item for item in raw["macros"] if isinstance(item, dict)]
        except Exception:
            pass
        return []

    def list_macros(self) -> List[Dict[str, Any]]:
        with _WORKFLOW_STORE_LOCK:
            custom = self._load_custom_macros_unlocked()
        return [*custom, *self._builtin_macros()]

    def create_macro(
        self,
        *,
        name: str,
        description: str = "",
        category: str = "workflow",
        steps: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        clean_name = str(name or "").strip()[:60]
        if not clean_name:
            raise ValueError("动作宏名称不能为空")
        if not isinstance(steps, list) or not steps:
            raise ValueError("动作宏至少需要包含 1 个步骤节点")
        if len(steps) > 20:
            raise ValueError("单个动作宏最多包含 20 个节点")

        normalized_steps: List[Dict[str, Any]] = []
        for step in steps:
            ns = normalize_step(step)
            ns.pop("id", None)
            ns.pop("x", None)
            ns.pop("y", None)
            normalized_steps.append(ns)

        cat = str(category or "workflow").strip().lower()
        if cat not in ("scheduled", "monitor", "workflow"):
            cat = "workflow"

        macro = {
            "id": f"macro_{uuid.uuid4().hex[:10]}",
            "name": clean_name,
            "description": str(description or "").strip()[:200],
            "category": cat,
            "builtin": False,
            "steps": normalized_steps,
            "created_at": utc_now_iso(),
        }

        with _WORKFLOW_STORE_LOCK:
            custom = self._load_custom_macros_unlocked()
            if len(custom) >= 50:
                raise ValueError("自定义动作宏已达上限 (50)，请先清理不用的宏")
            custom.insert(0, macro)
            self._workflows_dir().mkdir(parents=True, exist_ok=True)
            atomic_write_json(self._macros_file(), {"macros": custom}, indent=2)

        return macro

    def delete_macro(self, macro_id: str) -> bool:
        sid = validate_storage_name(macro_id, field_name="macro_id")
        if sid.startswith("builtin_"):
            raise ValueError("内置动作宏不可删除")
        with _WORKFLOW_STORE_LOCK:
            custom = self._load_custom_macros_unlocked()
            next_list = [m for m in custom if str(m.get("id") or "") != sid]
            if len(next_list) == len(custom):
                return False
            atomic_write_json(self._macros_file(), {"macros": next_list}, indent=2)
        return True

    # ============ 智能失败归因诊断与一键修复 (Smart Failure Triage) ============

    def diagnose_workflow_failures(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Analyze recent workflow execution history and emit actionable root-cause findings & 1-click fixes."""
        wf = self.get_workflow(workflow_id)
        if not wf:
            return None
        history = self.get_history(workflow_id, limit=15)
        return diagnose_workflow_failures_data(wf, history)

    def apply_workflow_auto_fix(self, workflow_id: str, patch_id: str) -> Optional[Dict[str, Any]]:
        """Apply a deterministic, safe 1-click auto-fix patch to a workflow."""
        wf = self.get_workflow(workflow_id)
        if not wf:
            return None

        pid = str(patch_id or "").strip().lower()
        steps = [dict(s) for s in (wf.get("steps") or [])]

        if pid == "increase_intervals":
            for s in steps:
                if not str(s.get("delay_after") or "").strip():
                    s["delay_after"] = "2-4"
            update_kwargs: Dict[str, Any] = {
                "account_interval": "5-10",
                "target_interval": "4-8",
                "steps": steps,
            }
            if wf.get("trigger_mode") == "daily":
                start_m = self._hhmm_to_minutes(str(wf.get("schedule_time") or "08:00"))
                update_kwargs["trigger_mode"] = "range"
                update_kwargs["range_start"] = self._minutes_to_hhmm(start_m)
                update_kwargs["range_end"] = self._minutes_to_hhmm(start_m + 30)
            updated = self.update_workflow(workflow_id, **update_kwargs)
            return {"ok": True, "patch_id": pid, "summary": "已拉大账号/目标间隔并启用随机等待防风控", "workflow": updated}

        if pid == "enable_auto_start_and_timeout":
            for s in steps:
                if s.get("type") == "click_button":
                    s["wait_timeout"] = max(25, int(s.get("wait_timeout") or 15))
            updated = self.update_workflow(workflow_id, auto_start_target=True, steps=steps)
            return {"ok": True, "patch_id": pid, "summary": "已开启自动发送 /start 并将按钮等待延长至 25 秒", "workflow": updated}

        if pid == "insert_auto_join_verify":
            has_auto_join = any(s.get("type") == "auto_join_required" for s in steps)
            if not has_auto_join:
                new_step = normalize_step(
                    {
                        "type": "auto_join_required",
                        "auto_verify_group": True,
                        "resend_start_after_join": True,
                        "use_ai_verify": True,
                    }
                )
                steps.insert(0, new_step)
                # Rebuild linear edges so new node runs first cleanly
                new_edges = []
                prev = "trigger"
                for idx, st in enumerate(steps):
                    st["x"] = 40 + (idx + 1) * 256
                    st["y"] = 140
                    sid = str(st.get("id") or f"n_{idx}")
                    st["id"] = sid
                    new_edges.append({"id": f"e_{prev}_{sid}", "source": prev, "target": sid})
                    prev = sid
                updated = self.update_workflow(workflow_id, steps=steps, edges=new_edges)
            else:
                updated = wf
            return {"ok": True, "patch_id": pid, "summary": "已在流程最前面插入「自动加群并过验证」节点", "workflow": updated}

        if pid == "enable_auto_retry":
            updated = self.update_workflow(workflow_id, retry_failed_after_minutes=15)
            return {"ok": True, "patch_id": pid, "summary": "已开启失败后 15 分钟自动重跑失败账号", "workflow": updated}

        raise ValueError(f"不支持的自动修复方案: {patch_id}")

    def import_workflows_batch(
        self,
        items: List[Dict[str, Any]],
        *,
        conflict_mode: str = "rename",
    ) -> Dict[str, Any]:
        """Import one or many workflows with explicit conflict handling (rename | skip | overwrite)."""
        mode = str(conflict_mode or "rename").strip().lower()
        if mode not in ("rename", "skip", "overwrite"):
            raise ValueError("不支持的冲突策略，仅支持 rename / skip / overwrite")
        if not isinstance(items, list) or not items:
            raise ValueError("导入列表为空")
        if len(items) > 100:
            raise ValueError("单次最多导入 100 条任务")

        existing = self.list_workflows()
        by_name: Dict[str, Dict[str, Any]] = {str(w.get("name") or "").strip(): w for w in existing}
        used_names: set[str] = set(by_name.keys())

        imported = 0
        skipped = 0
        renamed = 0
        created_ids: List[str] = []
        errors: List[str] = []

        for idx, raw in enumerate(items):
            if not isinstance(raw, dict):
                errors.append(f"第 {idx + 1} 项不是有效的任务对象")
                continue
            raw_name = str(raw.get("name") or f"导入的任务 {idx + 1}").strip()[:100]
            steps = raw.get("steps")
            if not isinstance(steps, list) or not steps:
                errors.append(f"「{raw_name}」缺少有效步骤 (steps)")
                continue

            conflict = by_name.get(raw_name)
            try:
                common_kwargs: Dict[str, Any] = {
                    "description": str(raw.get("description") or "").strip(),
                    "category": raw.get("category"),
                    "tags": normalize_workflow_tags(raw.get("tags")) if raw.get("tags") is not None else [],
                    "account_names": raw.get("account_names") if isinstance(raw.get("account_names"), list) and raw.get("account_names") else ["*"],
                    "account_interval": str(raw.get("account_interval") or "2-5"),
                    "shuffle_accounts": bool(raw.get("shuffle_accounts", False)),
                    "max_accounts_per_run": max(0, min(500, int(raw.get("max_accounts_per_run") or 0))),
                    "referral_mode": str(raw.get("referral_mode") or "off"),
                    "referral_var": str(raw.get("referral_var") or "ref_link"),
                    "target_bot": str(raw.get("target_bot") or ""),
                    "target_bots": raw.get("target_bots") if isinstance(raw.get("target_bots"), list) else None,
                    "target_interval": str(raw.get("target_interval") or "2-5"),
                    "continue_on_target_error": bool(raw.get("continue_on_target_error", True)),
                    "auto_start_target": bool(raw.get("auto_start_target", False)),
                    "steps": steps,
                    "edges": raw.get("edges") if isinstance(raw.get("edges"), list) else [],
                    "trigger_mode": str(raw.get("trigger_mode") or "manual"),
                    "schedule_time": str(raw.get("schedule_time") or "08:00"),
                    "daily_times": raw.get("daily_times") if isinstance(raw.get("daily_times"), list) else None,
                    "range_start": str(raw.get("range_start") or "08:00"),
                    "range_end": str(raw.get("range_end") or "09:30"),
                    "interval_minutes": int(raw.get("interval_minutes") or 60),
                    "quiet_hours": str(raw.get("quiet_hours") or ""),
                    "schedule_days": raw.get("schedule_days") if isinstance(raw.get("schedule_days"), list) else [],
                    "retry_failed_after_minutes": int(raw.get("retry_failed_after_minutes") or 0),
                    "max_consecutive_failures": int(raw.get("max_consecutive_failures") or 0),
                    "monitor_config": raw.get("monitor_config") if isinstance(raw.get("monitor_config"), dict) else None,
                    "enabled": raw.get("enabled", True) is not False,
                    "pinned": bool(raw.get("pinned", False)),
                }

                if conflict is not None:
                    if mode == "skip":
                        skipped += 1
                        continue
                    if mode == "overwrite":
                        updated = self.update_workflow(conflict["id"], name=raw_name, **common_kwargs)
                        if updated:
                            imported += 1
                            created_ids.append(updated["id"])
                            by_name[raw_name] = updated
                        continue
                    # rename mode: generate unique name
                    suffix = 1
                    candidate = f"{raw_name} (导入)"
                    while candidate in used_names:
                        suffix += 1
                        candidate = f"{raw_name} (导入 {suffix})"
                    final_name = candidate[:100]
                    renamed += 1
                else:
                    final_name = raw_name

                created = self.create_workflow(name=final_name, **common_kwargs)
                imported += 1
                created_ids.append(created["id"])
                used_names.add(final_name)
                by_name[final_name] = created
            except Exception as exc:
                errors.append(f"「{raw_name}」导入失败: {str(exc)}")

        return {
            "imported": imported,
            "skipped": skipped,
            "renamed": renamed,
            "created_ids": created_ids,
            "errors": errors,
        }

    async def inspect_target_messages(
        self,
        *,
        account_name: str,
        target: str,
        limit: int = 3,
        send_start: bool = False,
    ) -> Dict[str, Any]:
        """On-demand single RPC to inspect a target bot/chat's recent messages & interactive buttons.

        When ``send_start=True``, sends ``/start`` first, waits briefly for the bot reply,
        and generates ready-to-run ``suggested_steps`` based on observed buttons/Mini Apps/join prompts.
        """
        safe_account = validate_storage_name(account_name, field_name="account_name")
        clean_target = str(target or "").strip()
        if not clean_target:
            raise ValueError("请先填写目标机器人或会话链接")
        parsed = parse_bot_url(clean_target)
        safe_limit = max(1, min(int(limit or 3), 8))
        client = self._build_client(safe_account)
        account_lock = get_account_lock(safe_account)

        async with account_lock:
            async with get_global_semaphore():
                async with client:
                    chat = await self._call_tg_with_flood_retry(
                        lambda: client.get_chat(parsed.peer),
                        lambda _msg: None,
                        f"读取目标会话 {parsed.display}",
                    )
                    chat_id = getattr(chat, "id", parsed.peer)
                    chat_title = str(
                        getattr(chat, "title", None)
                        or getattr(chat, "first_name", None)
                        or getattr(chat, "username", None)
                        or parsed.display
                    )
                    if send_start:
                        await self._send_start_command(
                            client,
                            chat_id,
                            parsed.username,
                            parsed.start_param,
                            lambda _msg: None,
                        )
                        await asyncio.sleep(2.5)
                    recent = await self._fetch_recent_messages(client, chat_id, limit=safe_limit + 4)

        items: List[Dict[str, Any]] = []
        all_buttons: List[str] = []
        seen_btns: set[str] = set()
        webapp_buttons: List[str] = []
        seen_wa_btns: set[str] = set()
        join_targets_found: List[str] = []
        has_verify_cue = False
        for msg in recent:
            if getattr(getattr(msg, "from_user", None), "is_self", False):
                continue
            text = str(getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
            msg_buttons: List[str] = []
            reply_markup = getattr(msg, "reply_markup", None)
            if reply_markup is not None:
                for row in (getattr(reply_markup, "inline_keyboard", None) or []):
                    for btn in row or []:
                        label = str(getattr(btn, "text", "") or "").strip()
                        if label:
                            msg_buttons.append(label)
                            if label not in seen_btns:
                                seen_btns.add(label)
                                all_buttons.append(label)
                for row in (getattr(reply_markup, "keyboard", None) or []):
                    for btn in row or []:
                        label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
                        if label:
                            msg_buttons.append(label)
                            if label not in seen_btns:
                                seen_btns.add(label)
                                all_buttons.append(label)
            for wa_label, _wa_url in extract_webapp_buttons_from_message(msg):
                clean_wa = str(wa_label or "").strip()
                if clean_wa and clean_wa not in seen_wa_btns:
                    seen_wa_btns.add(clean_wa)
                    webapp_buttons.append(clean_wa)
            for jt in extract_join_targets_from_message(msg):
                jt_key = getattr(jt, "dedupe_key", str(jt))
                if jt_key and jt_key not in join_targets_found:
                    join_targets_found.append(jt_key)
            if text and is_verification_message(text):
                has_verify_cue = True
            if text or msg_buttons:
                dt = getattr(msg, "date", None)
                items.append(
                    {
                        "id": int(getattr(msg, "id", 0) or 0),
                        "text": text[:600],
                        "buttons": msg_buttons,
                        "date": dt.isoformat() if hasattr(dt, "isoformat") else "",
                    }
                )
            if len(items) >= safe_limit:
                break

        suggested_steps: List[Dict[str, Any]] = []
        summary_parts: List[str] = []
        wa_lower = {b.lower() for b in webapp_buttons}
        confirm_hints = ("已验证", "我已验证", "验证完成", "verified", "继续", "主菜单", "返回")
        checkin_hints = (
            "签到",
            "打卡",
            "每日",
            "领取",
            "福利",
            "领积分",
            "check-in",
            "checkin",
            "sign in",
            "sign",
            "claim",
            "daily",
        )
        matched_checkin_btn = ""
        for btn in all_buttons:
            bl = btn.lower()
            if bl in wa_lower:
                continue
            if any(h in bl for h in confirm_hints):
                continue
            if any(h in bl for h in checkin_hints):
                matched_checkin_btn = btn
                break

        step_idx = 1

        def _next_id() -> str:
            nonlocal step_idx
            sid = f"probe_{step_idx}"
            step_idx += 1
            return sid

        if webapp_buttons:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "open_webapp",
                    "enabled": True,
                    "button_text": "",
                    "webapp_url": "",
                    "target": "",
                    "save_as": "webapp",
                    "fetch_page": True,
                    "captcha_auto_solve": True,
                    "confirm_button_text": "",
                    "optional": True,
                    "wait_timeout": 12,
                }
            )
            summary_parts.append(f"小程序验证按钮「{webapp_buttons[0]}」")

        if join_targets_found:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "auto_join_required",
                    "enabled": True,
                    "target": "",
                    "verify_button_text": "",
                    "resend_start_after_join": True,
                    "auto_verify_group": True,
                    "verify_timeout": 12,
                    "use_ai_verify": True,
                    "join_interval": "1-3",
                    "wait_timeout": 10,
                    "max_joins": 10,
                    "ignore_errors": True,
                }
            )
            summary_parts.append(f"要求加入 {len(join_targets_found)} 个频道/群组")

        if matched_checkin_btn:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "click_button",
                    "enabled": True,
                    "button_text": matched_checkin_btn,
                    "target": "",
                    "wait_timeout": 15,
                    "optional": False,
                }
            )
            summary_parts.append(f"签到按钮「{matched_checkin_btn}」")
        elif webapp_buttons:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "click_button",
                    "enabled": True,
                    "button_text": "签到",
                    "target": "",
                    "wait_timeout": 12,
                    "optional": True,
                }
            )
        elif not all_buttons:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "send_message",
                    "enabled": True,
                    "text": "/checkin",
                    "target": "",
                    "wait_reply_seconds": 3,
                }
            )
            summary_parts.append("未见按钮，默认发送 /checkin")
        else:
            first_non_wa = next((b for b in all_buttons if b.lower() not in wa_lower), all_buttons[0])
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "click_button",
                    "enabled": True,
                    "button_text": first_non_wa,
                    "target": "",
                    "wait_timeout": 15,
                    "optional": False,
                }
            )
            summary_parts.append(f"菜单按钮「{first_non_wa}」")

        if has_verify_cue and not webapp_buttons:
            suggested_steps.append(
                {
                    "id": _next_id(),
                    "type": "verify_group",
                    "enabled": True,
                    "target": "",
                    "verify_keywords": "",
                    "wait_timeout": 12,
                    "use_ai": True,
                    "ai_prompt": "",
                    "optional": True,
                }
            )
            summary_parts.append("检测到人机验证提示")

        suggested_steps.append(
            {
                "id": _next_id(),
                "type": "check_result",
                "enabled": True,
                "target": "",
                "success_keywords": "签到成功, 成功, 已签到, 获得, 积分, 验证成功",
                "failure_keywords": "失败, 错误, 上限, 验证失败",
                "extract_regex": r"(\d+(?:\.\d+)?)\s*(?:积分|金币|分|GB|MB|天)",
                "wait_timeout": 8,
            }
        )

        suggested_auto_start = bool(webapp_buttons or join_targets_found or matched_checkin_btn or all_buttons)
        suggested_summary = (
            "已识别：" + " + ".join(summary_parts) + f"，自动生成 {len(suggested_steps)} 个步骤"
            if summary_parts
            else f"已根据最新消息生成 {len(suggested_steps)} 个基础步骤"
        )

        trim_memory()
        return {
            "chat_id": chat_id,
            "chat_title": chat_title,
            "username": getattr(chat, "username", None) or parsed.username or "",
            "messages": items,
            "buttons": all_buttons,
            "webapp_buttons": webapp_buttons,
            "suggested_steps": suggested_steps,
            "suggested_auto_start": suggested_auto_start,
            "suggested_summary": suggested_summary,
        }

    def migrate_legacy_sign_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a legacy SignTask config dict into a unified visual canvas Workflow."""
        if not isinstance(task, dict):
            raise ValueError("旧版任务配置无效")
        raw_name = str(task.get("name") or "迁移任务").strip()
        exec_mode = str(task.get("execution_mode") or "fixed").strip().lower()
        chats = task.get("chats") or []
        first_chat = chats[0] if chats and isinstance(chats[0], dict) else {}
        chat_id_raw = first_chat.get("chat_id")
        target_chat_str = str(chat_id_raw) if chat_id_raw is not None else ""

        acc_names = task.get("account_names") or []
        if not acc_names and task.get("account_name"):
            acc_names = [str(task["account_name"])]
        if not acc_names:
            acc_names = ["*"]

        def _convert_actions(raw_actions: List[Dict[str, Any]], chat_target: str = "") -> List[Dict[str, Any]]:
            out_steps: List[Dict[str, Any]] = []
            for act in raw_actions or []:
                if not isinstance(act, dict):
                    continue
                try:
                    code = int(act.get("action", 0))
                except (TypeError, ValueError):
                    continue
                delay_str = str(act.get("delay") or "").strip()
                if code == 1:
                    txt = str(act.get("text") or "").strip()
                    if txt:
                        out_steps.append(
                            {
                                "type": "send_message",
                                "text": txt,
                                "target": chat_target,
                                "wait_reply_seconds": 2,
                                "delay_after": delay_str,
                            }
                        )
                elif code == 2:
                    dice = str(act.get("dice") or "🎲").strip() or "🎲"
                    out_steps.append(
                        {
                            "type": "send_message",
                            "text": dice,
                            "target": chat_target,
                            "wait_reply_seconds": 2,
                            "delay_after": delay_str,
                        }
                    )
                elif code == 3:
                    btn = str(act.get("text") or "").strip()
                    if btn:
                        out_steps.append(
                            {
                                "type": "click_button",
                                "button_text": btn,
                                "target": chat_target,
                                "wait_timeout": 15,
                                "delay_after": delay_str,
                            }
                        )
                elif code in (4, 5, 6, 7):
                    out_steps.append(
                        {
                            "type": "verify_group",
                            "target": chat_target,
                            "use_ai": True,
                            "ai_prompt": str(act.get("ai_prompt") or "").strip(),
                            "wait_timeout": 15,
                            "optional": False,
                            "delay_after": delay_str,
                        }
                    )
            return out_steps

        if exec_mode == "listen":
            actions = first_chat.get("actions") or []
            kw_act = next(
                (a for a in actions if isinstance(a, dict) and int(a.get("action") or 0) == 8),
                {},
            )
            kws = kw_act.get("keywords") or []
            kw_text = (
                "\n".join(str(k).strip() for k in kws if str(k).strip())
                if isinstance(kws, list)
                else str(kws).strip()
            ) or "关键词"
            excl_raw = kw_act.get("exclude_keywords") or []
            excl_text = (
                "\n".join(str(k).strip() for k in excl_raw if str(k).strip())
                if isinstance(excl_raw, list)
                else str(excl_raw).strip()
            )
            match_mode = str(kw_act.get("match_mode") or "contains").strip().lower()
            case_sensitive = not bool(kw_act.get("ignore_case", True))
            push_channel = str(
                kw_act.get("push_channel") or kw_act.get("notify_channel") or ""
            ).strip().lower()
            fwd_target_raw = str(
                kw_act.get("forward_chat_id") or kw_act.get("forward_to_chat_id") or ""
            ).strip()
            steps: List[Dict[str, Any]] = []
            if push_channel == "forward" or fwd_target_raw:
                steps.append(
                    {
                        "type": "forward_message",
                        "target_chat": fwd_target_raw or "me",
                        "mode": "forward",
                    }
                )
            if push_channel not in ("", "forward", "continue") or (
                not fwd_target_raw and not (kw_act.get("continue_actions") or [])
            ):
                ch_map = (
                    "webhook"
                    if push_channel == "custom"
                    else (push_channel if push_channel in ("telegram", "bark", "webhook") else "default")
                )
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": ch_map,
                        "title": f"监控命中 · {raw_name}",
                        "body": "命中关键词「{keyword}」\n来源：{chat_title} / {sender}\n内容：{text}",
                        "include_url": True,
                    }
                )
            if kw_act.get("continue_actions"):
                cont_target = str(kw_act.get("continue_chat_id") or "").strip()
                steps.extend(_convert_actions(kw_act.get("continue_actions") or [], chat_target=cont_target))
            if not steps:
                steps.append({"type": "push_notify", "channel": "default", "title": f"监控命中 · {raw_name}", "body": "{text}"})

            return self.create_workflow(
                name=f"{raw_name} (已迁移)",
                description="从旧版关键词监听任务自动迁移",
                category="monitor",
                account_names=acc_names,
                trigger_mode="monitor",
                monitor_config={
                    "listen_chats": target_chat_str,
                    "keywords": kw_text,
                    "exclude_keywords": excl_text,
                    "match_mode": match_mode if match_mode in ("contains", "exact", "regex") else "contains",
                    "case_sensitive": case_sensitive,
                    "ignore_self": True,
                    "ignore_bots": False,
                    "cooldown_seconds": 3,
                },
                steps=steps,
                enabled=bool(task.get("enabled", True)),
            )

        # Scheduled fixed / range sign task (insert switch_target nodes cleanly for multi-chat legacy tasks)
        steps = []
        for idx, ch in enumerate(chats):
            if not isinstance(ch, dict):
                continue
            ch_id_str = str(ch.get("chat_id") or "").strip()
            if idx > 0 and ch_id_str:
                steps.append(
                    {
                        "type": "switch_target",
                        "target": ch_id_str,
                        "auto_start": False,
                        "wait_reply_seconds": 1,
                    }
                )
            steps.extend(_convert_actions(ch.get("actions") or [], chat_target=""))
        if not steps:
            steps.append({"type": "send_message", "text": "/checkin", "wait_reply_seconds": 2})

        trigger_mode = "range" if exec_mode == "range" else "daily"
        # Extract HH:MM from sign_at (supports "HH:MM" or 5/6-field cron "0 30 8 * * *")
        sign_at = str(task.get("sign_at") or "08:00").strip()
        sched_hhmm = "08:00"
        if ":" in sign_at:
            p = sign_at.split(":")
            if len(p) >= 2 and p[0].isdigit() and p[1].isdigit():
                sched_hhmm = f"{int(p[0]):02d}:{int(p[1]):02d}"
        else:
            parts = sign_at.split()
            if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit():
                sched_hhmm = f"{int(parts[1]):02d}:{int(parts[0]):02d}"
            elif len(parts) == 6 and parts[1].isdigit() and parts[2].isdigit():
                sched_hhmm = f"{int(parts[2]):02d}:{int(parts[1]):02d}"

        r_start = str(task.get("range_start") or sched_hhmm or "08:00")[:5]
        r_end = str(task.get("range_end") or "09:30")[:5]
        return self.create_workflow(
            name=f"{raw_name} (已迁移)",
            description="从旧版定时签到任务自动迁移",
            category="scheduled",
            account_names=acc_names,
            target_bot=target_chat_str,
            trigger_mode=trigger_mode,
            schedule_time=sched_hhmm,
            range_start=r_start,
            range_end=r_end,
            steps=steps,
            enabled=bool(task.get("enabled", True)),
        )

    def import_workflows(
        self,
        items: List[Dict[str, Any]],
        *,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Import workflow definitions from backup JSON."""
        imported = 0
        skipped = 0
        errors: List[str] = []
        if not isinstance(items, list):
            return {"imported": 0, "skipped": 0, "errors": ["Invalid workflows payload"]}

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            existing = list(data.get("workflows", []))
            by_id = {str(w.get("id") or ""): idx for idx, w in enumerate(existing)}
            by_name = {str(w.get("name") or ""): idx for idx, w in enumerate(existing)}

            for raw in items:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("name") or "").strip()
                if not name:
                    errors.append("Skipped workflow with empty name")
                    continue
                try:
                    raw_steps = raw.get("steps") or []
                    if not raw_steps:
                        raise ValueError("工作流缺少节点")
                    normalized_steps = [normalize_step(step) for step in raw_steps]
                    mode, t_sched, t_start, t_end = self._normalize_trigger(
                        raw.get("trigger_mode", "manual"),
                        raw.get("schedule_time", "08:00"),
                        raw.get("range_start", "08:00"),
                        raw.get("range_end", "09:00"),
                    )
                    normalized_targets = normalize_target_bots(
                        raw.get("target_bots"),
                        str(raw.get("target_bot") or ""),
                        validate=True,
                    )
                    target_bot = normalized_targets[0] if normalized_targets else ""
                    wf_id = str(raw.get("id") or "").strip()
                    if wf_id:
                        wf_id = validate_storage_name(wf_id, field_name="workflow_id")
                    else:
                        wf_id = f"wf_{uuid.uuid4().hex[:12]}"

                    existing_idx = by_id.get(wf_id)
                    if existing_idx is None:
                        existing_idx = by_name.get(name)
                    if existing_idx is not None and not overwrite:
                        skipped += 1
                        continue

                    now = utc_now_iso()
                    resolved_cat = infer_workflow_category(raw.get("category"), mode)
                    norm_daily_times = normalize_daily_times(raw.get("daily_times"), t_sched, strict=False)
                    wf_obj = {
                        "id": existing[existing_idx]["id"] if existing_idx is not None else wf_id,
                        "name": name[:100],
                        "description": str(raw.get("description") or "").strip()[:300],
                        "category": resolved_cat,
                        "account_names": self._normalize_account_names(raw.get("account_names")),
                        "account_interval": str(raw.get("account_interval") or "2-5").strip() or "2-5",
                        "shuffle_accounts": bool(raw.get("shuffle_accounts", False)),
                    "max_accounts_per_run": max(0, min(500, int(raw.get("max_accounts_per_run") or 0))),
                        "referral_mode": str(raw.get("referral_mode") or "off"),
                        "referral_var": str(raw.get("referral_var") or "ref_link"),
                        "target_bot": target_bot,
                        "target_bots": normalized_targets,
                        "target_interval": str(raw.get("target_interval") or "2-5").strip() or "2-5",
                        "continue_on_target_error": bool(raw.get("continue_on_target_error", True)),
                        "auto_start_target": bool(raw.get("auto_start_target", False)),
                        "trigger_mode": mode,
                        "schedule_time": t_sched,
                        "daily_times": norm_daily_times,
                        "range_start": t_start,
                        "range_end": t_end,
                        "interval_minutes": normalize_interval_minutes(raw.get("interval_minutes"), 60),
                        "quiet_hours": str(raw.get("quiet_hours") or "").strip()[:15],
                        "schedule_days": normalize_schedule_days(raw.get("schedule_days")),
                        "retry_failed_after_minutes": max(0, min(int(raw.get("retry_failed_after_minutes") or 0), 120)),
                        "max_consecutive_failures": max(0, min(int(raw.get("max_consecutive_failures") or 0), 20)),
                        "monitor_config": normalize_monitor_config(
                            raw.get("monitor_config"),
                            require_keywords=(mode == "monitor"),
                        ),
                        "enabled": bool(raw.get("enabled", True)),
                        "pinned": bool(raw.get("pinned", False)),
                        "steps": normalized_steps,
                        "edges": normalize_edges(raw.get("edges"), normalized_steps),
                        "created_at": str(raw.get("created_at") or now),
                        "updated_at": now,
                    }
                    if existing_idx is not None:
                        existing[existing_idx] = wf_obj
                    else:
                        existing.insert(0, wf_obj)
                        by_id = {str(w.get("id") or ""): i for i, w in enumerate(existing)}
                        by_name = {str(w.get("name") or ""): i for i, w in enumerate(existing)}
                    imported += 1
                except Exception as exc:
                    errors.append(f"Failed to import workflow '{name}': {exc}")

            data["workflows"] = existing
            self._save_store_unlocked(data)

        return {"imported": imported, "skipped": skipped, "errors": errors}

    @staticmethod
    def _parse_iso_dt(value: Any) -> Optional[datetime]:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            return None

    def cleanup_old_runs(self, retention_days: int = 7) -> int:
        """Prune workflow run history older than retention_days."""
        days = max(1, int(retention_days or 7))
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        removed = 0
        hist_dir = self._history_dir(ensure=False)
        if not hist_dir.exists():
            return 0
        for path in hist_dir.glob("*.json"):
            wf_id = path.stem
            try:
                with self._history_lock:
                    items = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(items, list):
                        continue
                    kept = []
                    for entry in items:
                        ts = self._parse_iso_dt(
                            entry.get("finished_at") or entry.get("started_at")
                        )
                        if ts is not None and ts < cutoff:
                            removed += 1
                            continue
                        kept.append(entry)
                    if len(kept) != len(items):
                        atomic_write_json(path, kept, indent=2)
                        self._latest_history_cache.pop(wf_id, None)
                        self._history_entries_cache.pop(wf_id, None)
            except Exception as exc:
                logger.warning("Failed to prune workflow history %s: %s", path.name, exc)
        try:
            idx_removed = prune_indexed_workflow_history(days)
            if removed == 0:
                removed = idx_removed
        except Exception:
            pass
        return removed

    def rebuild_history_index(self) -> int:
        """Rebuild the SQLite workflow_run_history index from on-disk history/*.json files."""
        return rebuild_workflow_history_index(
            self._history_dir(ensure=False),
            self._workflow_name_map(),
        )

    def clear_all_history_logs(self) -> int:
        """Delete all saved workflow run history files, SQLite index rows, and in-memory caches."""
        removed = 0
        hist_dir = self._history_dir()
        with self._history_lock:
            if hist_dir.exists():
                for path in hist_dir.glob("*.json"):
                    try:
                        items = json.loads(path.read_text(encoding="utf-8"))
                        if isinstance(items, list):
                            removed += len(items)
                        path.unlink()
                    except Exception:
                        pass
            self._latest_history_cache.clear()
            self._history_entries_cache.clear()
        try:
            idx_removed = clear_all_indexed_workflow_history()
            if removed == 0:
                removed = idx_removed
        except Exception:
            pass
        return removed

    def _workflow_name_map(self) -> Dict[str, str]:
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked(readonly=True)
            workflows = list(data.get("workflows", []))
        return {str(w.get("id") or ""): str(w.get("name") or w.get("id") or "") for w in workflows}

    def _read_history_entries_unlocked(self, path: Path) -> List[Dict[str, Any]]:
        """Read workflow history JSON with mtime+size LRU cache (caller holds self._history_lock)."""
        wf_id = path.stem
        try:
            st = path.stat()
        except OSError:
            self._history_entries_cache.pop(wf_id, None)
            return []
        path_str = str(path)
        cached = self._history_entries_cache.get(wf_id)
        if cached and cached[0] == path_str and cached[1] == st.st_mtime_ns and cached[2] == st.st_size:
            self._history_entries_cache.move_to_end(wf_id)
            return cached[3]
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                entries = []
        except Exception:
            entries = []
        self._put_history_entries_cache_unlocked(wf_id, path_str, st.st_mtime_ns, st.st_size, entries)
        return entries

    def _read_history_entries_cached(self, path: Path) -> List[Dict[str, Any]]:
        """Thread-safe mtime+size LRU cached read of a workflow history JSON file."""
        with self._history_lock:
            return list(self._read_history_entries_unlocked(path))

    def get_unified_history_logs(
        self,
        *,
        account_name: Optional[str] = None,
        date: Optional[str] = None,
        limit: int = 200,
        include_flow_logs: bool = True,
    ) -> List[Dict[str, Any]]:
        """Flatten workflow run history into Dashboard/Logs compatible entries."""
        normalized_account = (
            validate_storage_name(account_name, field_name="account_name")
            if account_name
            else None
        )
        normalized_date = str(date or "").strip()[:10]
        name_map = self._workflow_name_map()
        hist_dir = self._history_dir()

        # Fast path: use indexed SQLite workflow_run_history for summary list queries
        # when using the default production workflows directory.
        default_hist_dir = (get_settings().resolve_workdir() / "workflows" / "history").resolve()
        if not include_flow_logs and hist_dir.resolve() == default_hist_dir:
            indexed = query_indexed_workflow_history(
                account_name=normalized_account,
                date=normalized_date or None,
                limit=max(1, min(int(limit), 1000)),
            )
            if indexed:
                fast_records: List[Dict[str, Any]] = []
                for row in indexed:
                    acc_name = str(row.get("account_name") or "").strip()
                    if not acc_name or acc_name == "*":
                        continue
                    wf_id = str(row.get("workflow_id") or "")
                    wf_name = name_map.get(wf_id) or str(row.get("workflow_name") or wf_id)
                    success = bool(row.get("success", False))
                    extracted = str(row.get("extracted") or "").strip()
                    err = str(row.get("error") or "").strip()
                    if success:
                        msg = f"提取结果: {extracted}" if extracted else "工作流执行成功"
                    else:
                        msg = err or f"工作流执行失败 ({row.get('state') or 'failed'})"
                    fast_records.append(
                        {
                            "time": str(row.get("created_at") or ""),
                            "success": success,
                            "message": msg,
                            "flow_logs": [],
                            "flow_truncated": False,
                            "flow_line_count": 0,
                            "account_name": acc_name,
                            "task_name": wf_name,
                            "last_target_message": "",
                            "workflow_id": wf_id,
                            "run_id": str(row.get("run_id") or ""),
                        }
                    )
                if fast_records:
                    return fast_records[: max(1, int(limit))]

        if not hist_dir.exists():
            return []

        records: List[Dict[str, Any]] = []
        for path in hist_dir.glob("*.json"):
            wf_id = path.stem
            wf_name = name_map.get(wf_id) or wf_id
            entries = self._read_history_entries_cached(path)
            if not entries:
                continue

            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                logs = [str(line) for line in (entry.get("logs") or [])]
                fallback_time = str(entry.get("finished_at") or entry.get("started_at") or "")
                account_results = entry.get("account_results") or []
                for acc_res in account_results:
                    if not isinstance(acc_res, dict):
                        continue
                    acc_name = str(acc_res.get("account_name") or "").strip()
                    if not acc_name:
                        continue
                    if normalized_account and acc_name != normalized_account:
                        continue
                    ts = str(acc_res.get("finished_at") or acc_res.get("started_at") or fallback_time)
                    if normalized_date and not ts.startswith(normalized_date):
                        matched_app_tz = False
                        try:
                            from zoneinfo import ZoneInfo

                            parsed_ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                            if parsed_ts.tzinfo is not None:
                                app_tz = ZoneInfo(get_settings().timezone)
                                matched_app_tz = parsed_ts.astimezone(app_tz).strftime("%Y-%m-%d") == normalized_date
                        except Exception:
                            matched_app_tz = False
                        if not matched_app_tz:
                            continue
                    acc_status = str(acc_res.get("status") or "")
                    success = acc_status == "success"
                    extracted = str(acc_res.get("extracted") or "").strip()
                    err = str(acc_res.get("error") or "").strip()
                    if success:
                        msg = f"提取结果: {extracted}" if extracted else f"工作流执行成功 ({acc_res.get('steps_completed', 0)}/{acc_res.get('steps_total', 0)} 节点)"
                    else:
                        msg = err or f"工作流执行失败 ({acc_status or 'failed'})"
                    acc_prefix = f"[{acc_name}]"
                    acc_logs = [line for line in logs if acc_prefix in line] or logs
                    records.append(
                        {
                            "time": ts,
                            "success": success,
                            "message": msg,
                            "flow_logs": acc_logs,
                            "flow_truncated": False,
                            "flow_line_count": len(acc_logs),
                            "task_name": wf_name,
                            "account_name": acc_name,
                            "last_target_message": extracted or (msg if success else ""),
                            "source": "workflow",
                        }
                    )

        records.sort(key=lambda item: str(item.get("time") or ""), reverse=True)
        return records[: max(1, limit)]

    @staticmethod
    def _timestamps_match(ts_a: str, ts_b: str) -> bool:
        a = str(ts_a or "").strip()
        b = str(ts_b or "").strip()
        if not a or not b:
            return False
        if a == b:
            return True
        try:
            from datetime import datetime, timezone

            da = datetime.fromisoformat(a.replace("Z", "+00:00"))
            db = datetime.fromisoformat(b.replace("Z", "+00:00"))
            if da.tzinfo is None:
                da = da.replace(tzinfo=timezone.utc)
            if db.tzinfo is None:
                db = db.replace(tzinfo=timezone.utc)
            return abs((da - db).total_seconds()) <= 2.0
        except ValueError:
            return False

    def get_unified_history_log_detail(
        self,
        *,
        account_name: str,
        task_name: str,
        created_at: str,
    ) -> Optional[Dict[str, Any]]:
        target_time = str(created_at or "").strip()
        if not target_time:
            return None
        for item in self.get_unified_history_logs(account_name=account_name, limit=500, include_flow_logs=True):
            if item.get("task_name") == task_name and self._timestamps_match(str(item.get("time") or ""), target_time):
                return item
        return None

    def delete_unified_history_log(
        self,
        *,
        account_name: str,
        task_name: str,
        created_at: str,
    ) -> bool:
        """Delete a single account record (or entire run if last account) from workflow history JSON & SQLite."""
        target_time = str(created_at or "").strip()
        target_acc = str(account_name or "").strip()
        target_task = str(task_name or "").strip()
        if not target_time or not target_task:
            return False
        hist_dir = self._history_dir()
        deleted_any = False
        name_map = self._workflow_name_map()
        with self._history_lock:
            if hist_dir.exists():
                for path in hist_dir.glob("*.json"):
                    wf_id = path.stem
                    wf_name = name_map.get(wf_id) or wf_id
                    if wf_name != target_task and wf_id != target_task:
                        continue
                    try:
                        entries = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(entries, list):
                            continue
                    except Exception:
                        continue
                    changed = False
                    new_entries: List[Dict[str, Any]] = []
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        entry_time = str(entry.get("finished_at") or entry.get("started_at") or "").strip()
                        acc_results = entry.get("account_results") or []
                        if isinstance(acc_results, list) and acc_results:
                            kept = []
                            removed_from_entry = False
                            for r in acc_results:
                                if isinstance(r, dict) and str(r.get("account_name") or "") == target_acc:
                                    r_time = str(r.get("finished_at") or entry_time).strip()
                                    if self._timestamps_match(r_time, target_time) or self._timestamps_match(entry_time, target_time):
                                        removed_from_entry = True
                                        continue
                                kept.append(r)
                            if removed_from_entry:
                                changed = True
                                if kept:
                                    updated = dict(entry)
                                    updated["account_results"] = kept
                                    updated["total_accounts"] = len(kept)
                                    updated["success_count"] = sum(
                                        1 for r in kept if isinstance(r, dict) and r.get("status") == "success"
                                    )
                                    updated["failed_count"] = sum(
                                        1 for r in kept if isinstance(r, dict) and r.get("status") == "failed"
                                    )
                                    new_entries.append(updated)
                                continue
                        elif self._timestamps_match(entry_time, target_time):
                            changed = True
                            continue
                        new_entries.append(entry)
                    if changed:
                        try:
                            atomic_write_json(path, new_entries, indent=2)
                            self._latest_history_cache.pop(wf_id, None)
                            self._history_entries_cache.pop(wf_id, None)
                            deleted_any = True
                            break
                        except Exception:
                            return False
        idx_deleted = delete_indexed_workflow_history_entry(
            account_name=target_acc,
            workflow_name=target_task,
            created_at=target_time,
        )
        return deleted_any or idx_deleted > 0

    def _resolve_execution_accounts(
        self,
        workflow: Dict[str, Any],
        override_accounts: Optional[List[str]] = None,
    ) -> List[str]:
        target_list = override_accounts if override_accounts else workflow.get("account_names", ["*"])
        if not target_list or "*" in target_list:
            return self._discover_all_accounts()
        has_tags = any(str(acc or "").strip().lower().startswith("@tag:") for acc in target_list)
        discovered = set(self._discover_all_accounts()) if has_tags else set()
        result: List[str] = []
        for acc in target_list:
            raw = str(acc or "").strip()
            if not raw:
                continue
            if raw.lower().startswith("@tag:"):
                tag_name = raw[5:].strip()
                for tagged_acc in get_accounts_by_tag(tag_name):
                    if (not discovered or tagged_acc in discovered) and tagged_acc not in result:
                        result.append(tagged_acc)
                continue
            cleaned = validate_storage_name(raw, field_name="account_name")
            if cleaned not in result:
                result.append(cleaned)
        return result

    def _discover_all_accounts(self) -> List[str]:
        names = set(list_account_names())
        settings = get_settings()
        session_dir = settings.resolve_session_dir().resolve()
        session_dir.mkdir(parents=True, exist_ok=True)
        if session_dir.exists():
            for pattern in ("*.session", "*.session_string"):
                for p in session_dir.glob(pattern):
                    if p.stem:
                        names.add(p.stem)
        return sorted(names)

    def _get_effective_proxy(self, account_name: str) -> Optional[str]:
        global_proxy: Optional[str] = None
        settings: Dict[str, Any] = {}
        try:
            from backend.services.config import get_config_service

            settings = get_config_service().get_global_settings()
            gp = settings.get("global_proxy")
            if isinstance(gp, str) and gp.strip():
                global_proxy = gp.strip()
        except Exception:
            pass
        from backend.services.proxy_pool import resolve_proxy_for_account

        return resolve_proxy_for_account(
            account_name,
            fallback_global=global_proxy,
            settings=settings,
        )

    def _load_decrypted_ai_cfg(self) -> Optional[Dict[str, Any]]:
        import os

        env_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if env_key:
            return {
                "api_key": env_key,
                "base_url": os.environ.get("OPENAI_BASE_URL") or None,
                "model": os.environ.get("OPENAI_MODEL") or None,
            }
        try:
            from backend.services.config import get_config_service

            cfg = get_config_service().get_ai_config()
            if cfg and str(cfg.get("api_key") or "").strip():
                return cfg
        except Exception:
            pass
        try:
            from tg_signer.ai_tools import OpenAIConfigManager

            cfg = OpenAIConfigManager(get_settings().resolve_workdir()).load_config()
            if cfg and str(cfg.get("api_key") or "").strip():
                return dict(cfg)
        except Exception:
            pass
        return None

    def _has_ai_config(self) -> bool:
        if self._ai_tools_factory is not None:
            return self._ai_tools_factory() is not None
        return self._load_decrypted_ai_cfg() is not None

    def _get_ai_tools(self) -> Optional[Any]:
        if self._ai_tools_factory is not None:
            return self._ai_tools_factory()
        try:
            from tg_signer.ai_tools import AITools

            cfg = self._load_decrypted_ai_cfg()
            if not cfg or not cfg.get("api_key"):
                return None
            sig = (cfg.get("api_key"), cfg.get("base_url"), cfg.get("model"))
            if self._cached_ai_tools is not None and self._cached_ai_sig == sig:
                return self._cached_ai_tools
            tools = AITools(cfg)  # type: ignore[arg-type]
            self._cached_ai_sig = sig
            self._cached_ai_tools = tools
            return tools
        except Exception as exc:
            logger.debug("Failed to load AI tools for workflow: %s", exc)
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

        return get_client(
            name=account_name,
            workdir=session_dir,
            api_id=api_id,
            api_hash=api_hash,
            session_string=session_string,
            in_memory=use_in_memory,
            proxy=proxy_dict,
            no_updates=True,
        )

    @staticmethod
    def _order_steps_from_graph(workflow: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Resolve execution order following visual canvas edges from 'trigger'."""
        steps = [s for s in workflow.get("steps", []) if s.get("enabled", True)]
        if not steps:
            return []
        edges = workflow.get("edges") or []
        if not edges:
            return steps

        step_by_id = {str(s["id"]): s for s in steps}
        adjacency: Dict[str, List[str]] = {}
        for edge in edges:
            src = str(edge.get("source") or "")
            tgt = str(edge.get("target") or "")
            if src and tgt:
                adjacency.setdefault(src, []).append(tgt)

        ordered: List[Dict[str, Any]] = []
        visited: set[str] = set()
        queue = list(adjacency.get("trigger", []))
        while queue:
            nid = queue.pop(0)
            if nid in visited:
                continue
            visited.add(nid)
            if nid in step_by_id:
                ordered.append(step_by_id[nid])
            for nxt in adjacency.get(nid, []):
                if nxt not in visited:
                    queue.append(nxt)

        # Append any remaining enabled nodes not yet visited (preserves legacy behavior)
        for s in steps:
            if str(s["id"]) not in visited:
                ordered.append(s)
        return ordered

    def get_run_status(self, workflow_id: str) -> Dict[str, Any]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        try:
            from backend.services.workflow_modules.cooldown import get_pending_cooldown_for_workflow

            next_cd = get_pending_cooldown_for_workflow(safe_id)
        except Exception:
            next_cd = None
        active = self._active_runs.get(safe_id)
        if active:
            return {
                **active,
                "next_cooldown_at": next_cd,
                "logs": list(active.get("logs", [])),
                "account_results": [dict(r) for r in active.get("account_results", [])],
            }
        return {
            "workflow_id": safe_id,
            "run_id": "",
            "state": "idle",
            "success": None,
            "total_accounts": 0,
            "success_count": 0,
            "failed_count": 0,
            "started_at": None,
            "finished_at": None,
            "duration_ms": None,
            "next_cooldown_at": next_cd,
            "current_step_id": None,
            "failed_step_id": None,
            "completed_step_ids": [],
            "logs": [],
            "account_results": [],
        }

    def _resolve_max_concurrent_runs(self) -> int:
        override = getattr(self, "_max_concurrent_runs", None)
        if override is not None:
            return max(1, min(int(override), 10))
        raw = str(os.getenv("WORKFLOW_MAX_CONCURRENT_RUNS", "2") or "2").strip()
        try:
            val = int(raw)
        except ValueError:
            val = 2
        return max(1, min(val, 10))

    def _get_run_scheduler_semaphore(self) -> asyncio.Semaphore:
        limit = self._resolve_max_concurrent_runs()
        loop = asyncio.get_running_loop()
        if (
            self._run_scheduler_sem is None
            or self._run_scheduler_loop is not loop
            or self._run_scheduler_limit != limit
        ):
            self._run_scheduler_sem = asyncio.Semaphore(limit)
            self._run_scheduler_loop = loop
            self._run_scheduler_limit = limit
        return self._run_scheduler_sem

    def _emit_workflow_event(self, run_state: Dict[str, Any]) -> None:
        wf_id = str(run_state.get("workflow_id") or "")
        try:
            from backend.api.routes.events import notify_workflow_event

            notify_workflow_event(
                {
                    "type": "workflow_status",
                    "workflow_id": wf_id,
                    "run_id": str(run_state.get("run_id") or ""),
                    "state": str(run_state.get("state") or "idle"),
                    "queue_position": int(run_state.get("queue_position") or 0),
                    "success": run_state.get("success"),
                    "total_accounts": int(run_state.get("total_accounts") or 0),
                    "success_count": int(run_state.get("success_count") or 0),
                    "failed_count": int(run_state.get("failed_count") or 0),
                    "started_at": run_state.get("started_at"),
                    "finished_at": run_state.get("finished_at"),
                    "duration_ms": run_state.get("duration_ms"),
                }
            )
        except Exception as exc:
            logger.debug("Failed to emit workflow SSE event: %s", exc)
        if wf_id:
            self.notify_run_update(wf_id)

    def _recompute_queue_positions(self) -> None:
        for idx, wf_id in enumerate(self._run_queue_order, start=1):
            st = self._active_runs.get(wf_id)
            if st and st.get("state") == "queued":
                prev_pos = int(st.get("queue_position") or 0)
                st["queue_position"] = idx
                if prev_pos != idx:
                    self._emit_workflow_event(st)

    def _prune_finished_runs(self) -> None:
        finished = [
            (str(st.get("finished_at") or ""), wf_id)
            for wf_id, st in self._active_runs.items()
            if st.get("state") not in ("running", "queued")
        ]
        if len(finished) <= self._max_finished_active_runs:
            return
        finished.sort(key=lambda item: item[0])
        to_evict = len(finished) - self._max_finished_active_runs
        for _, wf_id in finished[:to_evict]:
            self._active_runs.pop(wf_id, None)

    def is_workflow_running(self, workflow_id: str) -> bool:
        active = self._active_runs.get(workflow_id)
        return bool(active and active.get("state") in ("running", "queued"))

    async def start_workflow_run(
        self,
        workflow_id: str,
        account_names: Optional[List[str]] = None,
        *,
        is_auto_retry: bool = False,
        extra_vars: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        workflow = self.get_workflow(safe_id)
        if not workflow:
            raise ValueError(f"工作流 {safe_id} 不存在")

        if self.is_workflow_running(safe_id):
            return {**self.get_run_status(safe_id), "already_running": True}

        # Cancel any previously scheduled auto-retry for this workflow when a new run starts
        prev_retry = self._pending_retry_tasks.pop(safe_id, None)
        if prev_retry is not None and not prev_retry.done():
            prev_retry.cancel()

        raw_target_accounts = account_names if account_names else workflow.get("account_names", ["*"])
        needs_account_scan = (
            not raw_target_accounts
            or "*" in raw_target_accounts
            or any(str(a or "").strip().lower().startswith("@tag:") for a in raw_target_accounts)
        )
        if needs_account_scan:
            accounts = await asyncio.to_thread(
                self._resolve_execution_accounts, workflow, account_names
            )
        else:
            accounts = self._resolve_execution_accounts(workflow, account_names)
        if not accounts:
            raise ValueError("没有可用于执行的 Telegram 账号，请先在账号管理中登录账号")

        referral_mode = str(workflow.get("referral_mode") or "off").strip().lower()
        if referral_mode not in ("off", "star", "ring"):
            referral_mode = "off"
        referral_var = sanitize_var_name(workflow.get("referral_var"), default="ref_link")
        if bool(workflow.get("shuffle_accounts", False)) and len(accounts) > 1:
            import random

            accounts = list(accounts)
            if referral_mode == "star":
                master_acc, rest_accs = accounts[0], accounts[1:]
                random.shuffle(rest_accs)
                accounts = [master_acc, *rest_accs]
            else:
                random.shuffle(accounts)

        max_per_run = max(0, min(500, int(workflow.get("max_accounts_per_run") or 0)))
        if not account_names and max_per_run > 0 and len(accounts) > max_per_run:
            try:
                from backend.services.workflow_modules.catchup import _app_tz, _iso_to_local_date

                tz = _app_tz()
                today_str = datetime.now(tz).strftime("%Y-%m-%d")
                succeeded_today: set[str] = set()
                for entry in self.get_history(safe_id, limit=25):
                    if not isinstance(entry, dict):
                        continue
                    ed = _iso_to_local_date(entry.get("finished_at") or entry.get("started_at"), tz)
                    if ed != today_str:
                        continue
                    for ar in entry.get("account_results") or []:
                        if isinstance(ar, dict) and ar.get("status") == "success":
                            an = str(ar.get("account_name") or "").strip()
                            if an:
                                succeeded_today.add(an)
                pending_today = [a for a in accounts if a not in succeeded_today]
                accounts = pending_today[:max_per_run] if pending_today else accounts[:max_per_run]
            except Exception:
                accounts = accounts[:max_per_run]

        run_id = uuid.uuid4().hex[:12]
        started_at = utc_now_iso()
        started_mono = time.monotonic()
        enabled_steps = self._order_steps_from_graph(workflow)

        scheduler_sem = self._get_run_scheduler_semaphore()
        active_executing = sum(
            1 for st in self._active_runs.values() if st.get("state") == "running"
        )
        should_queue = (
            active_executing >= self._resolve_max_concurrent_runs()
            or scheduler_sem.locked()
            or bool(self._run_queue_order)
        )
        initial_state = "queued" if should_queue else "running"
        queue_position = 0
        if should_queue:
            if safe_id not in self._run_queue_order:
                self._run_queue_order.append(safe_id)
            queue_position = self._run_queue_order.index(safe_id) + 1

        run_state: Dict[str, Any] = {
            "workflow_id": safe_id,
            "workflow_name": workflow["name"],
            "run_id": run_id,
            "state": initial_state,
            "queue_position": queue_position,
            "success": None,
            "total_accounts": len(accounts),
            "success_count": 0,
            "failed_count": 0,
            "started_at": started_at,
            "finished_at": None,
            "duration_ms": None,
            "current_step_id": None,
            "failed_step_id": None,
            "completed_step_ids": [],
            "logs": (
                [
                    f"[{time.strftime('%H:%M:%S')}] 已加入自动调度队列（排队位置 #{queue_position}），等待前序工作流释放资源..."
                ]
                if should_queue
                else []
            ),
            "account_results": [
                {
                    "account_name": acc,
                    "status": "pending",
                    "error": "",
                    "extracted": "",
                    "steps_completed": 0,
                    "steps_total": len(enabled_steps),
                    "started_at": None,
                    "finished_at": None,
                    "duration_ms": None,
                    "failed_step_id": None,
                    "step_timings": [],
                }
                for acc in accounts
            ],
        }
        self._active_runs[safe_id] = run_state
        self._emit_workflow_event(run_state)

        async def _runner() -> None:
            shared_run_state: Dict[str, Any] = {"run_once_results": {}, "run_once_locks": {}}

            def _append_log(line: str) -> None:
                ts = time.strftime("%H:%M:%S")
                entry = f"[{ts}] {line}"
                logs = run_state["logs"]
                logs.append(entry)
                if len(logs) > 1000:
                    run_state["logs"] = logs[-800:]
                self.notify_run_update(safe_id)

            def _resolve_concurrency() -> int:
                try:
                    from backend.services.config import get_config_service

                    val = int(get_config_service().get_global_settings().get("tg_global_concurrency") or 1)
                    return max(1, min(val, 10))
                except Exception:
                    return 1

            async def _run_one_account(
                idx: int, acc: str, extra_vars_override: Optional[Dict[str, str]] = None
            ) -> None:
                acc_result = run_state["account_results"][idx]
                if len(accounts) > 1 or is_auto_retry:
                    try:
                        from backend.utils.tg_session import is_account_quarantined

                        q_flag, q_reason, q_until = is_account_quarantined(acc)
                        if q_flag:
                            acc_result["status"] = "skipped"
                            acc_result["error"] = f"已自动隔离熔断至 {q_until or 'manual'}: {q_reason}"
                            acc_result["finished_at"] = utc_now_iso()
                            acc_result["duration_ms"] = 0
                            _append_log(f"[{acc}] 账号处于自动熔断隔离期，已跳过 ({q_reason})")
                            return
                    except Exception:
                        pass
                acc_result["status"] = "running"
                acc_result["started_at"] = utc_now_iso()
                acc_start_mono = time.monotonic()
                _append_log(f"─── [{idx + 1}/{len(accounts)}] 账号 {acc} 开始执行 ───")

                step_start_mono: Dict[str, float] = {}

                def _on_step_event(event_kind: str, sid: str) -> None:
                    if event_kind == "running":
                        run_state["current_step_id"] = sid
                        step_start_mono[sid] = time.monotonic()
                    elif event_kind == "done":
                        if sid not in run_state["completed_step_ids"]:
                            run_state["completed_step_ids"].append(sid)
                        started_m = step_start_mono.pop(sid, None)
                        dur_ms = int((time.monotonic() - started_m) * 1000) if started_m is not None else 0
                        timings = acc_result.setdefault("step_timings", [])
                        if len(timings) < 100:
                            timings.append({"step_id": sid, "status": "success", "duration_ms": dur_ms})
                    elif event_kind == "failed":
                        run_state["failed_step_id"] = sid
                        acc_result["failed_step_id"] = sid
                        started_m = step_start_mono.pop(sid, None)
                        dur_ms = int((time.monotonic() - started_m) * 1000) if started_m is not None else 0
                        timings = acc_result.setdefault("step_timings", [])
                        if len(timings) < 100:
                            timings.append({"step_id": sid, "status": "failed", "duration_ms": dur_ms})
                    self.notify_run_update(safe_id)

                def _resolve_account_timeout() -> float:
                    override = getattr(self, "_account_timeout_seconds", None)
                    if override is not None:
                        return max(0.05, float(override))
                    raw = os.getenv("WORKFLOW_ACCOUNT_TIMEOUT_SECONDS", "300").strip()
                    try:
                        val = float(raw)
                    except ValueError:
                        val = 300.0
                    return max(15.0, min(val, 1800.0))

                account_timeout = _resolve_account_timeout()
                has_explicit_override = getattr(self, "_account_timeout_seconds", None) is not None
                # Give outer wait_for extra queue headroom when waiting on per-account lock,
                # while _execute_for_account enforces account_timeout strictly after lock acquisition.
                outer_timeout = (
                    account_timeout
                    if has_explicit_override
                    else min(1800.0, account_timeout + 300.0)
                )
                try:
                    exec_kwargs: Dict[str, Any] = {
                        "account_name": acc,
                        "workflow": workflow,
                        "steps": enabled_steps,
                        "log_fn": lambda msg, a=acc: _append_log(f"[{a}] {msg}"),
                        "extra_vars": (extra_vars_override if extra_vars_override is not None else extra_vars),
                        "step_callback": _on_step_event,
                    }
                    try:
                        sig = inspect.signature(self._execute_for_account)
                        if "_shared_run_state" in sig.parameters or any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                        ):
                            exec_kwargs["_shared_run_state"] = shared_run_state
                    except (TypeError, ValueError):
                        exec_kwargs["_shared_run_state"] = shared_run_state
                    ok, err_msg, completed, extracted = await asyncio.wait_for(
                        self._execute_for_account(**exec_kwargs),
                        timeout=outer_timeout,
                    )
                except asyncio.TimeoutError:
                    ok = False
                    completed = len(run_state["completed_step_ids"])
                    extracted = ""
                    stalled_sid = run_state.get("current_step_id")
                    if stalled_sid:
                        run_state["failed_step_id"] = stalled_sid
                        acc_result["failed_step_id"] = stalled_sid
                        started_m = step_start_mono.pop(stalled_sid, None)
                        dur_ms = int((time.monotonic() - started_m) * 1000) if started_m is not None else 0
                        timings = acc_result.setdefault("step_timings", [])
                        if len(timings) < 100:
                            timings.append({"step_id": stalled_sid, "status": "failed", "duration_ms": dur_ms})
                    err_msg = f"单账号执行超时（超过 {account_timeout:g} 秒），已自动中止防止阻塞"
                acc_result["steps_completed"] = completed
                acc_result["extracted"] = extracted
                acc_result["finished_at"] = utc_now_iso()
                acc_result["duration_ms"] = int((time.monotonic() - acc_start_mono) * 1000)
                if ok:
                    acc_result["status"] = "success"
                    run_state["success_count"] += 1
                    suffix = f"（提取: {extracted}）" if extracted else ""
                    _append_log(f"[{acc}] 工作流执行完成 ✓{suffix}")
                else:
                    acc_result["status"] = "failed"
                    acc_result["error"] = err_msg
                    run_state["failed_count"] += 1
                    _append_log(f"[{acc}] 工作流执行失败: {err_msg}")
                try:
                    from backend.services.config import get_config_service
                    from backend.utils.tg_session import record_account_run_outcome

                    gcfg = get_config_service().get_global_settings() or {}
                    breaker_th = max(0, int(gcfg.get("account_breaker_threshold", 3) if gcfg.get("account_breaker_threshold") is not None else 3))
                    breaker_hrs = max(1, int(gcfg.get("account_breaker_cooldown_hours", 12) or 12))
                    b_res = record_account_run_outcome(
                        acc,
                        ok=ok,
                        error=err_msg,
                        threshold=breaker_th,
                        cooldown_hours=breaker_hrs,
                    )
                    if not ok and b_res.get("quarantined"):
                        _append_log(
                            f"[{acc}] ⚠️ 账号已触发自动熔断隔离（至 {b_res.get('quarantined_until')}），后续批量任务将自动跳过"
                        )
                except Exception:
                    pass
                try:
                    from backend.services.proxy_pool import record_proxy_runtime_outcome

                    eff_proxy = self._get_effective_proxy(acc)
                    if eff_proxy:
                        err_l = (err_msg or "").lower()
                        is_flood = "flood" in err_l or "限流" in err_l
                        is_net_err = (not ok) and (
                            is_flood
                            or any(k in err_l for k in ("proxy", "代理", "timeout", "超时", "connection", "connect", "network"))
                        )
                        if ok or is_net_err:
                            record_proxy_runtime_outcome(eff_proxy, ok=ok, flood_wait=is_flood)
                except Exception:
                    pass

            concurrency = _resolve_concurrency()
            acquired_slot = False
            final_state = "finished"
            try:
                async with scheduler_sem:
                    acquired_slot = True
                    if safe_id in self._run_queue_order and self._active_runs.get(safe_id) is run_state:
                        self._run_queue_order.remove(safe_id)
                        self._recompute_queue_positions()
                    run_state["state"] = "running"
                    run_state["queue_position"] = 0
                    started_mono_exec = time.monotonic()
                    run_state["started_at"] = utc_now_iso()
                    self._emit_workflow_event(run_state)
                    _append_log(
                        f"开始执行工作流「{workflow['name']}」，共 {len(accounts)} 个账号，{len(enabled_steps)} 个启用节点"
                        + (f"（并发度 {min(concurrency, len(accounts))}）" if concurrency > 1 and len(accounts) > 1 else "")
                    )
                    use_referral = referral_mode in ("star", "ring") and len(accounts) > 1
                    if concurrency > 1 and len(accounts) > 1 and not use_referral:
                        worker_sem = asyncio.Semaphore(min(concurrency, len(accounts)))

                        async def _bounded_worker(idx: int, acc: str) -> None:
                            # Stagger initial launch gently when account_interval > 0 to avoid burst spikes
                            if idx > 0:
                                base_gap = parse_delay_seconds(workflow.get("account_interval", "2-5"), default=0.0)
                                if base_gap > 0:
                                    await asyncio.sleep(min(base_gap, 3.0) * min(idx, concurrency))
                            async with worker_sem:
                                await _run_one_account(idx, acc)

                        await asyncio.gather(*(_bounded_worker(i, a) for i, a in enumerate(accounts)))
                    else:
                        ref_codes: Dict[str, str] = {}
                        if use_referral:
                            for a in accounts:
                                try:
                                    ref_codes[a] = str(get_account_vars(a).get(referral_var) or "").strip()
                                except Exception:
                                    ref_codes[a] = ""
                        for idx, acc in enumerate(accounts):
                            ev_for_acc: Optional[Dict[str, str]] = None
                            if use_referral:
                                merged = dict(extra_vars or {})
                                if referral_mode == "star" and idx > 0:
                                    master_acc = accounts[0]
                                    merged["referral_code"] = ref_codes.get(master_acc, "")
                                    merged["referral_source"] = master_acc
                                elif referral_mode == "ring":
                                    partner_acc = accounts[(idx - 1) % len(accounts)]
                                    merged["referral_code"] = ref_codes.get(partner_acc, "")
                                    merged["referral_source"] = partner_acc
                                if merged.get("referral_code"):
                                    _append_log(
                                        f"[{acc}] 互助编排({referral_mode})已注入来自 {merged.get('referral_source')} 的助力码"
                                    )
                                ev_for_acc = merged
                            await _run_one_account(idx, acc, extra_vars_override=ev_for_acc)
                            if use_referral:
                                try:
                                    live_val = str(get_account_vars(acc).get(referral_var) or "").strip()
                                except Exception:
                                    live_val = ""
                                if live_val:
                                    ref_codes[acc] = live_val
                                elif not ref_codes.get(acc):
                                    ext_fallback = str(run_state["account_results"][idx].get("extracted") or "").strip()
                                    if ext_fallback:
                                        ref_codes[acc] = ext_fallback
                            if idx < len(accounts) - 1:
                                gap = parse_delay_seconds(workflow.get("account_interval", "2-5"), default=2.0)
                                acc_err_low = str(run_state["account_results"][idx].get("error") or "").lower()
                                if (
                                    run_state["account_results"][idx].get("status") == "failed"
                                    and ("floodwait" in acc_err_low or "限流" in acc_err_low)
                                ):
                                    import random

                                    override_cd = getattr(self, "_flood_cooldown_override", None)
                                    extra_cd = (
                                        float(override_cd)
                                        if override_cd is not None
                                        else random.uniform(15.0, 30.0)
                                    )
                                    gap += max(0.0, extra_cd)
                                    _append_log(
                                        f"检测到账号 {acc} 触发限流，自动追加风控冷却 {extra_cd:.1f}s..."
                                    )
                                if gap > 0:
                                    _append_log(f"等待 {gap:.1f} 秒后切换下一个账号...")
                                    await asyncio.sleep(gap)

                    final_state = "finished"
                    run_state["success"] = run_state["failed_count"] == 0
                    run_state["current_step_id"] = None
                    run_state["finished_at"] = utc_now_iso()
                    run_state["duration_ms"] = int((time.monotonic() - started_mono_exec) * 1000)
                    _append_log(
                        f"工作流执行结束：成功 {run_state['success_count']}/{run_state['total_accounts']}，"
                        f"失败 {run_state['failed_count']}/{run_state['total_accounts']}（耗时 {run_state['duration_ms'] / 1000:.1f}s）"
                    )
            except asyncio.CancelledError:
                final_state = "cancelled"
                if run_id not in self._fast_cancelled_run_ids:
                    run_state["state"] = "cancelled"
                    run_state["queue_position"] = 0
                    run_state["success"] = False
                    run_state["current_step_id"] = None
                    run_state["finished_at"] = utc_now_iso()
                    run_state["duration_ms"] = int((time.monotonic() - started_mono) * 1000)
                    for item in run_state["account_results"]:
                        if item["status"] in ("pending", "running"):
                            item["status"] = "cancelled"
                    _append_log("工作流已被用户手动停止")
            except Exception as exc:
                final_state = "finished"
                run_state["queue_position"] = 0
                run_state["success"] = False
                run_state["current_step_id"] = None
                run_state["finished_at"] = utc_now_iso()
                run_state["duration_ms"] = int((time.monotonic() - started_mono) * 1000)
                _append_log(f"工作流调度异常: {exc}")
            finally:
                fast_cancelled = run_id in self._fast_cancelled_run_ids
                self._fast_cancelled_run_ids.discard(run_id)
                current_task = asyncio.current_task()
                if self._active_runs.get(safe_id) is run_state and safe_id in self._run_queue_order:
                    self._run_queue_order.remove(safe_id)
                    self._recompute_queue_positions()
                if not fast_cancelled:
                    snapshot = {
                        "run_id": run_state["run_id"],
                        "state": final_state,
                        "success": bool(run_state["success"]),
                        "total_accounts": run_state["total_accounts"],
                        "success_count": run_state["success_count"],
                        "failed_count": run_state["failed_count"],
                        "started_at": run_state["started_at"],
                        "finished_at": run_state["finished_at"],
                        "duration_ms": run_state["duration_ms"],
                        "failed_step_id": run_state["failed_step_id"],
                        "account_results": [dict(r) for r in run_state["account_results"]],
                        "logs": list(run_state["logs"])[-500:],
                    }
                    try:
                        await self._save_history_entry_async(
                            safe_id, snapshot, workflow_name=workflow["name"]
                        )
                    except (Exception, asyncio.CancelledError) as hist_exc:
                        logger.warning("Async workflow history save failed for %s: %s", safe_id, hist_exc)
                    run_state["state"] = final_state
                    self._emit_workflow_event(run_state)
                if self._active_tasks.get(safe_id) is current_task:
                    self._active_tasks.pop(safe_id, None)
                # Shrink in-memory logs once persisted & evict oldest finished entries to bound RAM
                if len(run_state["logs"]) > 200:
                    run_state["logs"] = run_state["logs"][-200:]
                self._prune_finished_runs()
                if not fast_cancelled and run_state["state"] != "cancelled":
                    consec_count, auto_paused = await asyncio.to_thread(
                        self._record_circuit_breaker_outcome,
                        safe_id,
                        succeeded=bool(run_state["success"]),
                    )
                    if auto_paused:
                        _append_log(
                            f"触发连续失败熔断（已连续失败 {consec_count} 次），工作流已自动暂停以防风控"
                        )
                        try:
                            from backend.scheduler import sync_jobs

                            await sync_jobs()
                        except Exception as sync_exc:
                            logger.debug("Scheduler sync after circuit breaker pause failed: %s", sync_exc)
                if not fast_cancelled and run_state["failed_count"] > 0 and run_state["state"] != "cancelled":
                    try:
                        from backend.services.config import get_config_service
                        from backend.services.push_notifications import (
                            send_workflow_failure_notification,
                        )

                        failed_items = [
                            r
                            for r in run_state["account_results"]
                            if r.get("status") == "failed"
                        ]
                        await send_workflow_failure_notification(
                            get_config_service().get_global_settings(),
                            workflow_name=workflow["name"],
                            failed_accounts=failed_items,
                            total_accounts=run_state["total_accounts"],
                        )
                    except Exception as notify_exc:
                        logger.warning("Failed to dispatch workflow failure notification: %s", notify_exc)

                    # Optional one-shot auto-retry for failed accounts on scheduled workflows
                    retry_mins = int(workflow.get("retry_failed_after_minutes") or 0)
                    if (
                        not is_auto_retry
                        and retry_mins > 0
                        and workflow.get("trigger_mode") in ("daily", "range")
                    ):
                        failed_acc_names = [
                            str(r.get("account_name") or "").strip()
                            for r in run_state["account_results"]
                            if r.get("status") == "failed" and r.get("account_name")
                        ]
                        if failed_acc_names:
                            async def _delayed_retry(
                                wf_id_arg: str = safe_id,
                                accs_arg: List[str] = failed_acc_names,
                                delay_mins: int = retry_mins,
                            ) -> None:
                                try:
                                    await asyncio.sleep(delay_mins * 60)
                                    fresh_wf = self.get_workflow(wf_id_arg)
                                    if fresh_wf and fresh_wf.get("enabled", True):
                                        await self.start_workflow_run(
                                            wf_id_arg,
                                            account_names=accs_arg,
                                            is_auto_retry=True,
                                        )
                                except asyncio.CancelledError:
                                    pass
                                except Exception as retry_exc:
                                    logger.warning(
                                        "Auto-retry for workflow %s failed: %s",
                                        wf_id_arg,
                                        retry_exc,
                                    )
                                finally:
                                    self._pending_retry_tasks.pop(wf_id_arg, None)

                            retry_task = create_logged_task(
                                _delayed_retry(),
                                logger=logger,
                                description=f"workflow auto-retry {safe_id} (+{retry_mins}m)",
                            )
                            self._pending_retry_tasks[safe_id] = retry_task
                if acquired_slot:
                    trim_memory()

        task = create_logged_task(
            _runner(),
            logger=logger,
            description=f"workflow run {safe_id}/{run_id}",
        )
        self._active_tasks[safe_id] = task
        return self.get_run_status(safe_id)

    async def shutdown(self) -> None:
        """Cancel all running workflow executions and pending auto-retry timers cleanly."""
        tasks: List[asyncio.Task] = []
        for task in list(self._active_tasks.values()):
            if task and not task.done():
                task.cancel()
                tasks.append(task)
        for task in list(self._pending_retry_tasks.values()):
            if task and not task.done():
                task.cancel()
                tasks.append(task)
        self._active_tasks.clear()
        self._pending_retry_tasks.clear()
        self._run_queue_order.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _finalize_cancelled_run_state(
        self,
        safe_id: str,
        run_state: Dict[str, Any],
        *,
        from_queue: bool = False,
    ) -> None:
        if safe_id in self._run_queue_order:
            self._run_queue_order.remove(safe_id)
            self._recompute_queue_positions()
        run_state["state"] = "cancelled"
        run_state["queue_position"] = 0
        run_state["success"] = False
        run_state["current_step_id"] = None
        if not run_state.get("finished_at"):
            run_state["finished_at"] = utc_now_iso()
        if run_state.get("duration_ms") is None:
            run_state["duration_ms"] = 0
        for item in run_state.get("account_results", []):
            if item.get("status") in ("pending", "running"):
                item["status"] = "cancelled"
        ts = time.strftime("%H:%M:%S")
        msg = "工作流已在排队阶段被用户手动停止" if from_queue else "工作流已被用户手动停止"
        logs = run_state.setdefault("logs", [])
        if not logs or msg not in logs[-1]:
            logs.append(f"[{ts}] {msg}")
        if len(logs) > 200:
            run_state["logs"] = logs[-200:]
        self._emit_workflow_event(run_state)
        self._prune_finished_runs()

    async def stop_workflow_run(self, workflow_id: str) -> Dict[str, Any]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        retry_task = self._pending_retry_tasks.pop(safe_id, None)
        _cancel_task_safely(retry_task)

        active = self._active_runs.get(safe_id)
        task = self._active_tasks.get(safe_id)

        # Queued workflows have not started executing yet: cancel & free queue slot immediately without waiting.
        if active and active.get("state") == "queued":
            run_id = str(active.get("run_id") or "")
            if run_id:
                if len(self._fast_cancelled_run_ids) >= 128:
                    self._fast_cancelled_run_ids.clear()
                self._fast_cancelled_run_ids.add(run_id)
            self._finalize_cancelled_run_state(safe_id, active, from_queue=True)
            if task is not None:
                if self._active_tasks.get(safe_id) is task:
                    self._active_tasks.pop(safe_id, None)
                if not task.done():
                    task.cancel()
            return self.get_run_status(safe_id)

        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
            if self._active_tasks.get(safe_id) is task and task.done():
                self._active_tasks.pop(safe_id, None)

        # Guard against cancelling a task before its coroutine entered the try/finally block
        active_after = self._active_runs.get(safe_id)
        if active_after and active_after.get("state") in ("running", "queued"):
            if task is None or task.done():
                self._finalize_cancelled_run_state(safe_id, active_after, from_queue=False)
                if self._active_tasks.get(safe_id) is task:
                    self._active_tasks.pop(safe_id, None)

        return self.get_run_status(safe_id)

    def validate_workflow_health(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Run pre-flight configuration diagnostics on a workflow before execution."""
        wf = self.get_workflow(workflow_id)
        if not wf:
            return None
        from backend.services.config import get_config_service

        all_accounts = self._discover_all_accounts()
        resolved_accounts = self._resolve_execution_accounts(wf)
        targets = normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False)
        return validate_workflow_health_data(
            wf,
            all_accounts=all_accounts,
            resolved_accounts=resolved_accounts,
            targets=targets,
            has_ai_tools=self._has_ai_config(),
            global_settings_getter=lambda: get_config_service().get_global_settings(),
        )

    async def retry_failed_accounts(self, workflow_id: str) -> Dict[str, Any]:
        """Start a new run targeting ONLY accounts that failed in the latest run."""
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        wf = self.get_workflow(safe_id)
        if not wf:
            raise ValueError(f"工作流 {safe_id} 不存在")
        if self.is_workflow_running(safe_id):
            raise ValueError("该任务正在运行中，请等待完成或先停止后再重试")

        failed_accounts: List[str] = []
        active = self._active_runs.get(safe_id)
        if active and active.get("account_results"):
            failed_accounts = [
                str(r["account_name"])
                for r in active["account_results"]
                if isinstance(r, dict) and r.get("status") == "failed" and r.get("account_name")
            ]
        if not failed_accounts:
            history = self.get_history(safe_id, limit=1)
            if history:
                failed_accounts = [
                    str(r["account_name"])
                    for r in (history[0].get("account_results") or [])
                    if isinstance(r, dict) and r.get("status") == "failed" and r.get("account_name")
                ]

        if not failed_accounts:
            raise ValueError("最近一次运行没有失败的账号需要重跑")

        return await self.start_workflow_run(safe_id, account_names=failed_accounts)

    @staticmethod
    def _parse_extracted_number(raw: str) -> tuple[Optional[float], str]:
        from backend.services.workflow_modules.ledger import parse_extracted_number

        return parse_extracted_number(raw)

    def get_extracted_ledger(
        self,
        *,
        account_name: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """Aggregate extracted points/balances & check-in streaks per (account, workflow)."""
        from backend.services.workflow_modules.ledger import build_extracted_ledger

        with _WORKFLOW_STORE_LOCK:
            workflows = list(self._load_store_unlocked(readonly=True).get("workflows", []))
        return build_extracted_ledger(
            workflows,
            lambda wf_id, lim: self.get_history(wf_id, limit=lim),
            account_name=account_name,
            limit=limit,
        )

    def simulate_workflow_dry_run(
        self,
        workflow_id: str,
        *,
        sample_reply: str = "",
        account_name: str = "",
        sample_is_self: bool = False,
        sample_is_bot: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Simulate step-by-step workflow execution without touching Telegram or external networks."""
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        wf = self.get_workflow(safe_id)
        if not wf:
            return None
        return run_workflow_dry_run(
            workflow_id=safe_id,
            wf=wf,
            resolved_accounts=self._resolve_execution_accounts(wf),
            targets=normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False),
            has_ai_tools=self._has_ai_config(),
            render_template=_render_wf_template,
            match_monitor=match_monitor_message,
            sample_reply=sample_reply,
            account_name=account_name,
            sample_is_self=sample_is_self,
            sample_is_bot=sample_is_bot,
        )


_workflow_service: Optional[WorkflowService] = None


def get_workflow_service() -> WorkflowService:
    global _workflow_service
    if _workflow_service is None:
        _workflow_service = WorkflowService()
    return _workflow_service
