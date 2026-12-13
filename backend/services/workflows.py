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
    button_text_matches,
    extract_bot_start_links_from_message,
    extract_join_targets_from_message,
    extract_webapp_buttons_from_message,
    find_direct_verify_button,
    is_verification_message,
    message_mentions_user,
    parse_bot_url,
    parse_delay_seconds,
    parse_join_targets_text,
    solve_simple_math_expression,
)
from backend.utils.tg_session import (
    get_account_proxy,
    get_account_session_string,
    get_account_vars,
    get_accounts_by_tag,
    get_global_semaphore,
    get_session_mode,
    list_account_names,
    load_session_string_file,
    set_account_status,
)
from backend.services.workflow_modules.history_index import (
    delete_indexed_workflow_history,
    index_workflow_run_entry,
    prune_indexed_workflow_history,
)
from backend.services.workflow_modules.resilience import (
    extract_flood_wait_seconds,
    has_explicit_branches,
    is_fatal_auth_error,
    resolve_condition_branch_target,
)
from backend.services.workflow_modules.triggers import (
    compute_next_run_display,
    generate_webhook_secret,
    normalize_daily_times,
    normalize_interval_minutes,
)
from backend.utils.time import utc_now_iso
from backend.utils.url_safety import (
    extract_json_path,
    is_safe_outbound_url,
    sanitize_var_name,
    validate_safe_regex,
)
from tg_signer.async_utils import create_logged_task
from tg_signer.core import get_client
from tg_signer.utils import atomic_write_json

logger = logging.getLogger("backend.workflows")

SUPPORTED_STEP_TYPES = {
    "start_bot",
    "auto_join_required",
    "join_chat",
    "verify_group",
    "send_message",
    "click_button",
    "check_result",
    "condition",
    "switch_target",
    "wait",
    "forward_message",
    "push_notify",
    "reply_message",
    "ai_reply",
    "http_request",
}

SUPPORTED_CATEGORIES = {"scheduled", "monitor", "workflow"}
_WF_TEMPLATE_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_.]*)\}")
_WEEKDAY_CRON_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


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


def _render_wf_template(text: str, variables: Optional[Dict[str, str]]) -> str:
    if not text or not variables:
        return text

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables:
            return str(variables.get(key) or "")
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

    quiet_hours = str(cfg.get("quiet_hours") or "").strip()
    if quiet_hours and not re.match(r"^\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}$", quiet_hours):
        raise ValueError("免打扰时段格式无效，请使用 HH:MM-HH:MM（如 00:00-07:00）")

    return {
        "listen_chats": listen_chats,
        "keywords": keywords,
        "exclude_keywords": exclude_keywords,
        "match_mode": match_mode,
        "case_sensitive": bool(cfg.get("case_sensitive", False)),
        "ignore_self": bool(cfg.get("ignore_self", True)),
        "ignore_bots": bool(cfg.get("ignore_bots", False)),
        "cooldown_seconds": cooldown,
        "quiet_hours": quiet_hours,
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
    "hcaptcha.com/1/api.js",
    "recaptcha/api.js",
    "g-recaptcha",
    "arkoselabs",
    "geetest",
)

_WORKFLOW_STORE_LOCK = Lock()


def get_builtin_templates() -> List[Dict[str, Any]]:
    """Curated built-in automation templates across scheduled, monitor, and workflow categories."""
    return [
        {
            "id": "daily_bot_checkin",
            "category": "scheduled",
            "tags": ["签到", "Emby", "防风控"],
            "name_zh": "机器人每日随机时段签到",
            "name_en": "Daily Bot Button Check-in",
            "description_zh": "每天在随机时间段自动启动机器人、点击「签到」按钮并验证回复与提取积分。",
            "description_en": "Auto-start a bot in a daily random window, click Check-in, and extract points.",
            "trigger_mode": "range",
            "schedule_time": "08:00",
            "range_start": "08:00",
            "range_end": "09:30",
            "auto_start_target": True,
            "target_bot": "",
            "target_bots": [],
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "click_button",
                    "enabled": True,
                    "button_text": "签到",
                    "target": "",
                    "wait_timeout": 15,
                    "optional": False,
                },
                {
                    "id": "tpl_2",
                    "type": "check_result",
                    "enabled": True,
                    "target": "",
                    "success_keywords": "签到成功, 已签到, 积分, 获得",
                    "failure_keywords": "失败, 错误, 上限",
                    "extract_regex": r"(\d+(?:\.\d+)?)\s*(?:积分|金币|分|GB|MB|天)",
                    "wait_timeout": 8,
                },
            ],
        },
        {
            "id": "captcha_checkin_notify",
            "category": "scheduled",
            "tags": ["验证码", "AI识图", "推送"],
            "name_zh": "带过验证的智能签到并推送",
            "name_en": "Smart Captcha Check-in & Push",
            "description_zh": "点击签到后自动通过算术/按钮/AI 图形验证码，检查结果并把积分推送到通知中心。",
            "description_en": "Click check-in, auto-solve math/button/AI captcha, verify result, and push summary.",
            "trigger_mode": "range",
            "schedule_time": "08:15",
            "range_start": "08:10",
            "range_end": "09:20",
            "auto_start_target": True,
            "target_bot": "",
            "target_bots": [],
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "click_button",
                    "enabled": True,
                    "button_text": "签到",
                    "target": "",
                    "wait_timeout": 15,
                    "optional": False,
                },
                {
                    "id": "tpl_2",
                    "type": "verify_group",
                    "enabled": True,
                    "target": "",
                    "verify_keywords": "",
                    "wait_timeout": 12,
                    "use_ai": True,
                    "ai_prompt": "",
                    "optional": True,
                },
                {
                    "id": "tpl_3",
                    "type": "check_result",
                    "enabled": True,
                    "target": "",
                    "success_keywords": "签到成功, 成功, 已签到",
                    "failure_keywords": "失败, 错误, 验证失败",
                    "extract_regex": r"(\d+(?:\.\d+)?)\s*(?:积分|金币|分|GB|MB)",
                    "wait_timeout": 8,
                },
                {
                    "id": "tpl_4",
                    "type": "push_notify",
                    "enabled": True,
                    "channel": "default",
                    "title": "{workflow} · {account}",
                    "body": "目标：{target}\n提取结果：{extracted}\n机器人回复：{last_reply}",
                    "include_url": False,
                },
            ],
        },
        {
            "id": "bot_send_command",
            "category": "scheduled",
            "tags": ["发命令", "群打卡"],
            "name_zh": "定时发消息 / 命令打卡",
            "name_en": "Scheduled Command / Message",
            "description_zh": "按设定时间给机器人或群组发送 /checkin 等自定义指令，并自动校验回复。",
            "description_en": "Send /checkin or custom text on schedule and verify the reply.",
            "trigger_mode": "daily",
            "schedule_time": "08:30",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": False,
            "target_bot": "",
            "target_bots": [],
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "send_message",
                    "enabled": True,
                    "text": "/checkin",
                    "target": "",
                    "wait_reply_seconds": 2,
                },
                {
                    "id": "tpl_2",
                    "type": "check_result",
                    "enabled": True,
                    "target": "",
                    "success_keywords": "成功, 已签到, 打卡成功",
                    "failure_keywords": "失败, 错误",
                    "extract_regex": "",
                    "wait_timeout": 8,
                },
            ],
        },
        {
            "id": "multi_bot_chain",
            "category": "scheduled",
            "tags": ["多目标", "串联"],
            "name_zh": "多机器人一条龙串联签到",
            "name_en": "Multi-Bot Chain Workflow",
            "description_zh": "同一任务串联多个不同步骤的机器人：先发指令，再切换目标点击按钮。",
            "description_en": "Chain multiple bots with different actions using Switch Target node.",
            "trigger_mode": "daily",
            "schedule_time": "08:30",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": True,
            "target_bot": "",
            "target_bots": [],
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "send_message",
                    "enabled": True,
                    "text": "/checkin",
                    "target": "",
                    "wait_reply_seconds": 2,
                },
                {
                    "id": "tpl_2",
                    "type": "switch_target",
                    "enabled": True,
                    "target": "",
                    "auto_start": True,
                    "wait_reply_seconds": 2,
                },
                {
                    "id": "tpl_3",
                    "type": "click_button",
                    "enabled": True,
                    "button_text": "签到",
                    "target": "",
                    "wait_timeout": 15,
                    "optional": False,
                },
            ],
        },
        {
            "id": "monitor_keyword_forward",
            "category": "monitor",
            "tags": ["实时监控", "转发收藏夹", "推送"],
            "name_zh": "关键词监控 → 转发收藏夹并推送",
            "name_en": "Keyword Monitor -> Forward & Push",
            "description_zh": "实时监听群组/频道消息，命中福利、抽奖、红包等关键词立即转发至收藏夹并推送提醒。",
            "description_en": "Watch group/channel keywords, forward hits to Saved Messages, and send push alert.",
            "trigger_mode": "monitor",
            "schedule_time": "08:00",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": False,
            "monitor_config": {
                "listen_chats": "",
                "keywords": "抽奖, 红包, 兑换码, 限免",
                "exclude_keywords": "广告, 代充",
                "match_mode": "contains",
                "case_sensitive": False,
                "ignore_self": True,
                "ignore_bots": False,
                "cooldown_seconds": 3,
                "quiet_hours": "",
            },
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "forward_message",
                    "enabled": True,
                    "target_chat": "me",
                    "mode": "forward",
                    "copy_prefix": "",
                },
                {
                    "id": "tpl_2",
                    "type": "push_notify",
                    "enabled": True,
                    "channel": "default",
                    "title": "监控命中：{keyword}",
                    "body": "来源：{chat_title} / {sender}\n内容：{text}",
                    "include_url": True,
                },
            ],
        },
        {
            "id": "monitor_ai_digest",
            "category": "monitor",
            "tags": ["AI总结", "提取兑换码"],
            "name_zh": "AI 监控福利并提取重点推送",
            "name_en": "AI Monitor Summarizer",
            "description_zh": "命中群组或频道关键消息后调用 AI 自动提炼要点、优惠码或链接并推送通知。",
            "description_en": "Summarize matched announcements with AI and push key codes/links.",
            "trigger_mode": "monitor",
            "schedule_time": "08:00",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": False,
            "monitor_config": {
                "listen_chats": "",
                "keywords": "公告, 福利, 兑换码, 活动",
                "exclude_keywords": "",
                "match_mode": "contains",
                "case_sensitive": False,
                "ignore_self": True,
                "ignore_bots": False,
                "cooldown_seconds": 10,
                "quiet_hours": "",
            },
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "ai_reply",
                    "enabled": True,
                    "prompt": "请用 2 句话提炼这条通知的核心信息，如果包含兑换码、邀请码或活动链接请单独列出：",
                    "action": "push",
                    "target_chat": "me",
                    "quote_trigger": False,
                },
            ],
        },
        {
            "id": "monitor_grab_code",
            "category": "monitor",
            "tags": ["正则提取", "自动跟发"],
            "name_zh": "正则抓口令 → 群内自动跟发",
            "name_en": "Regex Code Grabber & Auto Reply",
            "description_zh": "使用正则捕获群内口令文本（如 口令：XXXX），命中后立即在原群引用回复抢口令。",
            "description_en": "Capture codes via regex group1 and auto-reply in the triggered chat.",
            "trigger_mode": "monitor",
            "schedule_time": "08:00",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": False,
            "monitor_config": {
                "listen_chats": "",
                "keywords": r"口令[:：]\s*(\S+)",
                "exclude_keywords": "已结束, 无效",
                "match_mode": "regex",
                "case_sensitive": False,
                "ignore_self": True,
                "ignore_bots": False,
                "cooldown_seconds": 5,
                "quiet_hours": "",
            },
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "reply_message",
                    "enabled": True,
                    "text": "{group1}",
                    "quote_trigger": True,
                },
            ],
        },
        {
            "id": "batch_join_and_verify",
            "category": "workflow",
            "tags": ["批量加群", "自动过验证"],
            "name_zh": "批量加群 / 频道（自动过验证）",
            "name_en": "Batch Join & Auto Verify",
            "description_zh": "粘贴多个群组或频道链接批量加入，自动识别并完成群内验证按钮、私聊验证或算术/AI 验证。",
            "description_en": "Join multiple groups/channels and auto-pass button, PM, math, or AI captchas.",
            "trigger_mode": "manual",
            "schedule_time": "08:00",
            "range_start": "08:00",
            "range_end": "09:00",
            "auto_start_target": False,
            "target_bot": "",
            "target_bots": [],
            "steps": [
                {
                    "id": "tpl_1",
                    "type": "join_chat",
                    "enabled": True,
                    "targets": "",
                    "join_interval": "2-4",
                    "auto_verify_group": True,
                    "verify_timeout": 12,
                    "use_ai_verify": True,
                    "ignore_errors": True,
                },
            ],
        },
    ]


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
            cleaned.append(
                {
                    "id": str(raw.get("id") or f"e_{src}_{tgt}"),
                    "source": src,
                    "target": tgt,
                }
            )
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

    if step_type == "start_bot":
        bot_url = str(step.get("bot_url") or "").strip()
        if enabled and not bot_url:
            raise ValueError("「启动机器人」节点需要填写机器人链接或用户名")
        if bot_url:
            parse_bot_url(bot_url)
        wait_reply = max(0.0, min(float(step.get("wait_reply_seconds", 3) or 0), 60.0))
        base.update({"bot_url": bot_url, "wait_reply_seconds": wait_reply})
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
        base.update(
            {
                "target": target,
                "success_keywords": str(step.get("success_keywords") or "").strip(),
                "failure_keywords": str(step.get("failure_keywords") or "").strip(),
                "extract_regex": extract_regex,
                "save_as": sanitize_var_name(step.get("save_as"), default=""),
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
                "wait_timeout": max(1.0, min(float(step.get("wait_timeout", 15) or 15), 120.0)),
                "optional": bool(step.get("optional", False)),
            }
        )
    elif step_type == "condition":
        keywords = str(step.get("keywords") or "").strip()
        if enabled and not keywords:
            raise ValueError("「条件判断」节点需要填写至少一个判断关键词或正则")
        operator = str(step.get("operator") or "contains").strip().lower()
        if operator not in ("contains", "not_contains", "regex"):
            operator = "contains"
        if operator == "regex" and keywords:
            for pat in _split_lines_or_commas(keywords, split_commas=False):
                try:
                    validate_safe_regex(pat)
                except ValueError as exc:
                    raise ValueError(f"「条件判断」正则无效「{pat}」: {exc}") from exc
        on_match = str(step.get("on_match") or "stop_success").strip().lower()
        if on_match not in ("continue", "stop_success"):
            on_match = "stop_success"
        base.update(
            {
                "operator": operator,
                "keywords": keywords,
                "on_match": on_match,
                "target": str(step.get("target") or "").strip(),
                "true_step_id": str(step.get("true_step_id") or "").strip()[:40],
                "false_step_id": str(step.get("false_step_id") or "").strip()[:40],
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


class WorkflowService:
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
        self._history_max_entries = 30
        # Lightweight mtime+size caches to eliminate redundant JSON disk I/O on list/poll hot paths
        self._store_cache_sig: Optional[tuple[str, int, int]] = None
        self._store_cache_data: Optional[Dict[str, Any]] = None
        self._latest_history_cache: Dict[str, tuple[str, int, int, Optional[Dict[str, Any]]]] = {}

    def _workflows_dir(self) -> Path:
        settings = get_settings()
        path = settings.resolve_workdir() / "workflows"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _store_path(self) -> Path:
        return self._workflows_dir() / "workflows.json"

    def _history_dir(self) -> Path:
        path = self._workflows_dir() / "history"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _history_file(self, workflow_id: str) -> Path:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        return self._history_dir() / f"{safe_id}.json"

    def _load_store_unlocked(self) -> Dict[str, Any]:
        path = self._store_path()
        if not path.exists():
            self._store_cache_sig = None
            self._store_cache_data = None
            return {"workflows": []}
        try:
            st = path.stat()
            sig = (str(path), st.st_mtime_ns, st.st_size)
            if self._store_cache_sig == sig and self._store_cache_data is not None:
                return copy.deepcopy(self._store_cache_data)
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {"workflows": []}
        if not isinstance(data, dict) or not isinstance(data.get("workflows"), list):
            return {"workflows": []}
        self._store_cache_sig = sig
        self._store_cache_data = copy.deepcopy(data)
        return data

    def _save_store_unlocked(self, data: Dict[str, Any]) -> None:
        path = self._store_path()
        atomic_write_json(path, data, indent=2)
        try:
            st = path.stat()
            self._store_cache_sig = (str(path), st.st_mtime_ns, st.st_size)
            self._store_cache_data = copy.deepcopy(data)
        except OSError:
            self._store_cache_sig = None
            self._store_cache_data = None

    def _get_latest_history_summary(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Read latest run summary using file mtime+size cache to avoid N+1 disk JSON parses."""
        path = self._history_file(workflow_id)
        if not path.exists():
            self._latest_history_cache.pop(workflow_id, None)
            return None
        try:
            st = path.stat()
            cached = self._latest_history_cache.get(workflow_id)
            if cached and cached[0] == str(path) and cached[1] == st.st_mtime_ns and cached[2] == st.st_size:
                return dict(cached[3]) if cached[3] else None
            items = json.loads(path.read_text(encoding="utf-8"))
            latest = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
            summary = (
                {
                    "run_id": latest.get("run_id"),
                    "state": latest.get("state", "finished"),
                    "success": latest.get("success"),
                    "total_accounts": latest.get("total_accounts", 0),
                    "success_count": latest.get("success_count", 0),
                    "failed_count": latest.get("failed_count", 0),
                    "started_at": latest.get("started_at"),
                    "finished_at": latest.get("finished_at"),
                }
                if latest
                else None
            )
            self._latest_history_cache[workflow_id] = (str(path), st.st_mtime_ns, st.st_size, summary)
            return dict(summary) if summary else None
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

    def _enrich_workflow(self, wf: Dict[str, Any]) -> Dict[str, Any]:
        wf_id = str(wf.get("id") or "")
        steps = list(wf.get("steps") or [])
        edges = normalize_edges(wf.get("edges"), steps)
        active = self._active_runs.get(wf_id)
        is_running = bool(active and active.get("state") == "running")
        last_run = None
        if active:
            last_run = {
                "run_id": active.get("run_id"),
                "state": active.get("state"),
                "success": active.get("success"),
                "total_accounts": active.get("total_accounts", 0),
                "success_count": active.get("success_count", 0),
                "failed_count": active.get("failed_count", 0),
                "started_at": active.get("started_at"),
                "finished_at": active.get("finished_at"),
            }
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
                from backend.services.keyword_monitor import get_keyword_monitor_service

                monitor_active = get_keyword_monitor_service().is_workflow_monitoring_active(wf_id)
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
            "target_bot": primary_target,
            "target_bots": normalized_targets,
            "target_interval": str(wf.get("target_interval") or "2-5").strip() or "2-5",
            "continue_on_target_error": bool(wf.get("continue_on_target_error", True)),
            "auto_start_target": bool(wf.get("auto_start_target", False)),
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
            "webhook_enabled": webhook_enabled,
            "webhook_secret": webhook_secret if webhook_enabled else "",
            "next_run_at": next_run_at,
            "monitor_config": monitor_config,
            "monitor_active": monitor_active,
            "edges": edges,
            "is_running": is_running,
            "last_run": last_run,
        }

    def list_workflows(self) -> List[Dict[str, Any]]:
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = list(data.get("workflows", []))
        workflows.sort(key=lambda w: 0 if w.get("pinned") else 1)
        return [self._enrich_workflow(wf) for wf in workflows]

    def get_workflow(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            for wf in data.get("workflows", []):
                if wf.get("id") == safe_id:
                    return self._enrich_workflow(wf)
        return None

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
        now = utc_now_iso()
        wh_enabled = bool(webhook_enabled)
        wf = {
            "id": f"wf_{uuid.uuid4().hex[:12]}",
            "name": clean_name,
            "description": str(description or "").strip()[:300],
            "category": resolved_category,
            "account_names": self._normalize_account_names(account_names),
            "account_interval": str(account_interval or "2-5").strip() or "2-5",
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
    ) -> Optional[Dict[str, Any]]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = data.get("workflows", [])
            target = next((w for w in workflows if w.get("id") == safe_id), None)
            if target is None:
                return None

            if name is not None:
                clean_name = str(name).strip()
                if not clean_name:
                    raise ValueError("任务名称不能为空")
                if len(clean_name) > 100:
                    raise ValueError("任务名称不能超过 100 个字符")
                target["name"] = clean_name
            if description is not None:
                target["description"] = str(description).strip()[:300]
            if account_names is not None:
                target["account_names"] = self._normalize_account_names(account_names)
            if account_interval is not None:
                target["account_interval"] = str(account_interval).strip() or "2-5"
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
                target["edges"] = normalize_edges(edges, normalized_steps)
            elif edges is not None:
                target["edges"] = normalize_edges(edges, target.get("steps", []))

            target["updated_at"] = utc_now_iso()
            self._save_store_unlocked(data)
            updated = dict(target)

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
                if int(target.get("consecutive_failures") or 0) != 0:
                    target["consecutive_failures"] = 0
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

    def delete_workflow(self, workflow_id: str) -> bool:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        active_task = self._active_tasks.get(safe_id)
        if active_task and not active_task.done():
            active_task.cancel()
        retry_task = self._pending_retry_tasks.pop(safe_id, None)
        if retry_task and not retry_task.done():
            retry_task.cancel()

        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = data.get("workflows", [])
            next_list = [w for w in workflows if w.get("id") != safe_id]
            if len(next_list) == len(workflows):
                return False
            data["workflows"] = next_list
            self._save_store_unlocked(data)

        self._active_runs.pop(safe_id, None)
        self._active_tasks.pop(safe_id, None)
        self._latest_history_cache.pop(safe_id, None)
        try:
            hist = self._history_file(safe_id)
            if hist.exists():
                hist.unlink()
        except Exception:
            pass
        delete_indexed_workflow_history(safe_id)
        return True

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
            target_bot=existing.get("target_bot", ""),
            target_bots=existing.get("target_bots"),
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
        path = self._history_file(workflow_id)
        if not path.exists():
            return []
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                return []
            return items[: max(1, limit)]
        except Exception:
            return []

    def _save_history_entry(self, workflow_id: str, entry: Dict[str, Any]) -> None:
        path = self._history_file(workflow_id)
        existing = self.get_history(workflow_id, limit=self._history_max_entries)
        existing.insert(0, entry)
        existing = existing[: self._history_max_entries]
        try:
            atomic_write_json(path, existing, indent=2)
            self._latest_history_cache.pop(workflow_id, None)
        except Exception as exc:
            logger.warning("Failed to save workflow history for %s: %s", workflow_id, exc)
        try:
            wf_meta = self.get_workflow(workflow_id)
            wf_name = str((wf_meta or {}).get("name") or workflow_id)
            index_workflow_run_entry(workflow_id, wf_name, entry)
        except Exception:
            pass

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
            "target_bot": wf.get("target_bot", ""),
            "target_bots": wf.get("target_bots", []),
            "target_interval": wf.get("target_interval", "2-5"),
            "continue_on_target_error": bool(wf.get("continue_on_target_error", True)),
            "auto_start_target": bool(wf.get("auto_start_target", False)),
            "account_names": ["*"],
            "account_interval": wf.get("account_interval", "2-5"),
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
                active_task = self._active_tasks.get(wid)
                if active_task and not active_task.done():
                    active_task.cancel()
                retry_task = self._pending_retry_tasks.pop(wid, None)
                if retry_task and not retry_task.done():
                    retry_task.cancel()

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
            for wid in affected_ids:
                self._active_runs.pop(wid, None)
                self._active_tasks.pop(wid, None)
                self._latest_history_cache.pop(wid, None)
                try:
                    hist = self._history_file(wid)
                    if hist.exists():
                        hist.unlink()
                except Exception:
                    pass
                delete_indexed_workflow_history(wid)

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
        """Return 24-hour firing distribution and burst-conflict analysis for enabled scheduled workflows."""
        workflows = self.list_workflows()
        hours: List[Dict[str, Any]] = [
            {"hour": h, "label": f"{h:02d}:00", "count": 0, "workflow_ids": []}
            for h in range(24)
        ]
        items: List[Dict[str, Any]] = []

        for wf in workflows:
            if wf.get("enabled") is False:
                continue
            mode = str(wf.get("trigger_mode") or "manual")
            if mode not in ("daily", "range"):
                continue

            start_str = str(
                wf.get("schedule_time") if mode == "daily" else wf.get("range_start") or "08:00"
            )
            end_str = str(
                wf.get("schedule_time") if mode == "daily" else wf.get("range_end") or start_str
            )
            start_min = self._hhmm_to_minutes(start_str)
            end_min = self._hhmm_to_minutes(end_str)
            start_hour = start_min // 60
            hours[start_hour]["count"] += 1
            hours[start_hour]["workflow_ids"].append(wf["id"])

            targets = list(wf.get("target_bots") or [])
            if not targets and wf.get("target_bot"):
                targets = [wf["target_bot"]]

            items.append(
                {
                    "id": wf["id"],
                    "name": wf.get("name", ""),
                    "trigger_mode": mode,
                    "schedule_time": wf.get("schedule_time", "08:00"),
                    "range_start": wf.get("range_start", "08:00"),
                    "range_end": wf.get("range_end", "09:00"),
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
            "peak_hour": peak_hour["hour"] if peak_hour["count"] > 0 else None,
            "peak_count": peak_hour["count"],
            "hours": hours,
            "conflicts": conflicts,
            "items": items,
        }

    def stagger_schedules(self, gap_minutes: int = 5) -> Dict[str, Any]:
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

            if changes:
                data["workflows"] = workflows
                self._save_store_unlocked(data)

        return {
            "gap_minutes": safe_gap,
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
        failed_samples: List[Dict[str, str]] = []
        for run in history:
            for ar in run.get("account_results") or []:
                if not isinstance(ar, dict):
                    continue
                if ar.get("status") == "failed" or ar.get("error"):
                    failed_samples.append(
                        {
                            "account": str(ar.get("account_name") or ""),
                            "error": str(ar.get("error") or ""),
                            "reply": str(ar.get("last_reply") or ""),
                        }
                    )
            if run.get("success") is False and not (run.get("account_results") or []):
                logs_tail = " ".join(str(x) for x in (run.get("logs") or [])[-6:])
                failed_samples.append({"account": "", "error": logs_tail, "reply": ""})

        buckets: Dict[str, Dict[str, Any]] = {}

        def _hit(code: str, account: str, snippet: str) -> None:
            b = buckets.setdefault(code, {"count": 0, "accounts": [], "sample": ""})
            b["count"] += 1
            if account and account not in b["accounts"]:
                b["accounts"].append(account)
            if snippet and not b["sample"]:
                b["sample"] = snippet[:160]

        for sample in failed_samples:
            combined = f"{sample['error']} {sample['reply']}".lower()
            acc = sample["account"]
            if any(k in combined for k in ("floodwait", "flood_wait", "too many requests", "速率限制", "频繁")):
                _hit("flood_wait", acc, sample["error"])
            if any(k in combined for k in ("auth_key", "session_revoked", "unauthorized", "未授权", "登录已失效", "user_deactivated")):
                _hit("auth_expired", acc, sample["error"])
            if any(k in combined for k in ("未找到按钮", "button", "找不到按钮", "未匹配按钮")):
                _hit("button_not_found", acc, sample["error"])
            if any(k in combined for k in ("加入群", "加入频道", "关注频道", "未加入", "人机验证", "captcha", "验证失败", "verify")):
                _hit("group_verify_required", acc, sample["error"] or sample["reply"])
            if any(k in combined for k in ("timeout", "超时", "connection", "proxy", "无法连接", "network", "dns")):
                _hit("network_proxy", acc, sample["error"])
            if any(k in combined for k in ("验证结果", "未命中成功", "命中失败关键词", "check_result")):
                _hit("check_result_mismatch", acc, sample["error"] or sample["reply"])

        findings: List[Dict[str, Any]] = []
        rule_meta = {
            "flood_wait": {
                "severity": "high",
                "title": "触发 Telegram 速率限制 (FloodWait)",
                "explanation": "多账号或多步骤请求过于密集。建议拉大账号与目标间隔、为步骤补充随机等待并启用随机时段触发。",
                "patch_id": "increase_intervals",
                "patch_label": "一键拉大间隔并随机防风控",
                "action_hint": None,
            },
            "auth_expired": {
                "severity": "high",
                "title": "部分账号 Session 已失效或被登出",
                "explanation": "这些账号在 Telegram 端已失效，请前往「账号管理」重新扫码或导入新 Session String。",
                "patch_id": None,
                "patch_label": None,
                "action_hint": "open_accounts",
            },
            "button_not_found": {
                "severity": "medium",
                "title": "未找到目标按钮（按钮文字变更或未先发 /start）",
                "explanation": "机器人回复可能慢于等待超时，或需要重新发送 /start 唤出菜单；也可打开实时对话抽屉点击真实按钮同步。",
                "patch_id": "enable_auto_start_and_timeout",
                "patch_label": "一键开启自动 /start 并延长等待至 25s",
                "action_hint": None,
            },
            "group_verify_required": {
                "severity": "medium",
                "title": "机器人要求先加入频道/群组或完成入群验证",
                "explanation": "可在流程最前面自动插入「自动加群并过验证」节点，满足前置条件后再执行签到。",
                "patch_id": "insert_auto_join_verify",
                "patch_label": "一键前置「自动加群+过验证」节点",
                "action_hint": None,
            },
            "network_proxy": {
                "severity": "medium",
                "title": "网络或代理连接超时",
                "explanation": "可能是代理波动或 Telegram DC 瞬时抖动。建议开启失败 15 分钟自动重跑并在设置页测试代理连通性。",
                "patch_id": "enable_auto_retry",
                "patch_label": "一键开启失败 15 分钟自动重跑",
                "action_hint": "open_settings",
            },
            "check_result_mismatch": {
                "severity": "low",
                "title": "验证结果关键词或正则未命中",
                "explanation": "机器人回复文案可能已微调，建议用「模拟演练」粘贴最新回复测试关键词与提取正则。",
                "patch_id": None,
                "patch_label": None,
                "action_hint": "open_dry_run",
            },
        }

        for code in (
            "auth_expired",
            "flood_wait",
            "group_verify_required",
            "button_not_found",
            "network_proxy",
            "check_result_mismatch",
        ):
            if code in buckets:
                meta = rule_meta[code]
                b = buckets[code]
                findings.append(
                    {
                        "code": code,
                        "severity": meta["severity"],
                        "title": meta["title"],
                        "explanation": meta["explanation"],
                        "occurrences": b["count"],
                        "affected_accounts": b["accounts"][:8],
                        "sample_error": b["sample"],
                        "patch_id": meta["patch_id"],
                        "patch_label": meta["patch_label"],
                        "action_hint": meta["action_hint"],
                    }
                )

        # Static resilience advice if no failure findings yet
        if not findings:
            if wf.get("trigger_mode") in ("daily", "range") and int(wf.get("retry_failed_after_minutes") or 0) == 0:
                findings.append(
                    {
                        "code": "resilience_retry_tip",
                        "severity": "info",
                        "title": "建议为定时任务开启失败自动补跑",
                        "explanation": "近期无失败记录，开启失败后 15 分钟自动仅重跑失败账号可进一步提升夜间无人值守成功率。",
                        "occurrences": 0,
                        "affected_accounts": [],
                        "sample_error": "",
                        "patch_id": "enable_auto_retry",
                        "patch_label": "一键开启 15 分钟失败补跑",
                        "action_hint": None,
                    }
                )

        return {
            "workflow_id": workflow_id,
            "analyzed_runs": len(history),
            "failed_samples": len(failed_samples),
            "healthy": len(failed_samples) == 0,
            "findings": findings,
        }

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
                    "account_names": raw.get("account_names") if isinstance(raw.get("account_names"), list) and raw.get("account_names") else ["*"],
                    "account_interval": str(raw.get("account_interval") or "2-5"),
                    "target_bot": str(raw.get("target_bot") or ""),
                    "target_bots": raw.get("target_bots") if isinstance(raw.get("target_bots"), list) else None,
                    "target_interval": str(raw.get("target_interval") or "2-5"),
                    "continue_on_target_error": bool(raw.get("continue_on_target_error", True)),
                    "auto_start_target": bool(raw.get("auto_start_target", False)),
                    "steps": steps,
                    "edges": raw.get("edges") if isinstance(raw.get("edges"), list) else [],
                    "trigger_mode": str(raw.get("trigger_mode") or "manual"),
                    "schedule_time": str(raw.get("schedule_time") or "08:00"),
                    "range_start": str(raw.get("range_start") or "08:00"),
                    "range_end": str(raw.get("range_end") or "09:30"),
                    "schedule_days": raw.get("schedule_days") if isinstance(raw.get("schedule_days"), list) else [],
                    "retry_failed_after_minutes": int(raw.get("retry_failed_after_minutes") or 0),
                    "monitor_config": raw.get("monitor_config") if isinstance(raw.get("monitor_config"), dict) else None,
                    "enabled": raw.get("enabled", True) is not False,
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
    ) -> Dict[str, Any]:
        """On-demand single RPC to inspect a target bot/chat's recent messages & interactive buttons."""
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
                    recent = await self._fetch_recent_messages(client, chat_id, limit=safe_limit + 4)

        items: List[Dict[str, Any]] = []
        all_buttons: List[str] = []
        seen_btns: set[str] = set()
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

        trim_memory()
        return {
            "chat_id": chat_id,
            "chat_title": chat_title,
            "username": getattr(chat, "username", None) or parsed.username or "",
            "messages": items,
            "buttons": all_buttons,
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
                    target_bot = str(raw.get("target_bot") or "").strip()
                    if target_bot:
                        parse_bot_url(target_bot)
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
                    wf_obj = {
                        "id": existing[existing_idx]["id"] if existing_idx is not None else wf_id,
                        "name": name[:100],
                        "description": str(raw.get("description") or "").strip()[:300],
                        "category": resolved_cat,
                        "account_names": self._normalize_account_names(raw.get("account_names")),
                        "account_interval": str(raw.get("account_interval") or "2-5").strip() or "2-5",
                        "target_bot": target_bot,
                        "auto_start_target": bool(raw.get("auto_start_target", False)),
                        "trigger_mode": mode,
                        "schedule_time": t_sched,
                        "range_start": t_start,
                        "range_end": t_end,
                        "schedule_days": normalize_schedule_days(raw.get("schedule_days")),
                        "monitor_config": normalize_monitor_config(
                            raw.get("monitor_config"),
                            require_keywords=(mode == "monitor"),
                        ),
                        "enabled": bool(raw.get("enabled", True)),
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
        hist_dir = self._history_dir()
        if not hist_dir.exists():
            return 0
        for path in hist_dir.glob("*.json"):
            try:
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
            except Exception as exc:
                logger.warning("Failed to prune workflow history %s: %s", path.name, exc)
        try:
            removed += prune_indexed_workflow_history(days)
        except Exception:
            pass
        return removed

    def clear_all_history_logs(self) -> int:
        """Delete all saved workflow run history files."""
        removed = 0
        hist_dir = self._history_dir()
        if not hist_dir.exists():
            return 0
        for path in hist_dir.glob("*.json"):
            try:
                items = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(items, list):
                    removed += len(items)
                path.unlink()
            except Exception:
                pass
        try:
            removed += prune_indexed_workflow_history(days)
        except Exception:
            pass
        return removed

    def _workflow_name_map(self) -> Dict[str, str]:
        with _WORKFLOW_STORE_LOCK:
            data = self._load_store_unlocked()
            workflows = list(data.get("workflows", []))
        return {str(w.get("id") or ""): str(w.get("name") or w.get("id") or "") for w in workflows}

    def get_unified_history_logs(
        self,
        *,
        account_name: Optional[str] = None,
        date: Optional[str] = None,
        limit: int = 200,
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
        if not hist_dir.exists():
            return []

        records: List[Dict[str, Any]] = []
        for path in hist_dir.glob("*.json"):
            wf_id = path.stem
            wf_name = name_map.get(wf_id) or wf_id
            try:
                entries = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(entries, list):
                    continue
            except Exception:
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
        for item in self.get_unified_history_logs(account_name=account_name, limit=500):
            if item.get("task_name") == task_name and item.get("time") == target_time:
                return item
        return None

    def delete_unified_history_log(
        self,
        *,
        account_name: str,
        task_name: str,
        created_at: str,
    ) -> bool:
        """Delete a single account record (or entire run if last account) from workflow history JSON."""
        target_time = str(created_at or "").strip()
        target_acc = str(account_name or "").strip()
        target_task = str(task_name or "").strip()
        if not target_time or not target_task:
            return False
        hist_dir = self._history_dir()
        if not hist_dir.exists():
            return False
        name_map = self._workflow_name_map()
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
                if entry_time != target_time:
                    new_entries.append(entry)
                    continue
                acc_results = entry.get("account_results") or []
                if isinstance(acc_results, list) and acc_results:
                    kept = [
                        r
                        for r in acc_results
                        if not (isinstance(r, dict) and str(r.get("account_name") or "") == target_acc)
                    ]
                    if len(kept) != len(acc_results):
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
                else:
                    changed = True
                    continue
                new_entries.append(entry)
            if changed:
                try:
                    atomic_write_json(path, new_entries, indent=2)
                    return True
                except Exception:
                    return False
        return False

    def _resolve_execution_accounts(
        self,
        workflow: Dict[str, Any],
        override_accounts: Optional[List[str]] = None,
    ) -> List[str]:
        target_list = override_accounts if override_accounts else workflow.get("account_names", ["*"])
        if not target_list or "*" in target_list:
            return self._discover_all_accounts()
        discovered = set(self._discover_all_accounts())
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

    def _get_ai_tools(self) -> Optional[Any]:
        if self._ai_tools_factory is not None:
            return self._ai_tools_factory()
        try:
            from tg_signer.ai_tools import AITools, OpenAIConfigManager

            workdir = get_settings().resolve_workdir()
            cfg = OpenAIConfigManager(workdir).load_config()
            if not cfg or not cfg.get("api_key"):
                return None
            return AITools(cfg)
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
        active = self._active_runs.get(safe_id)
        if active:
            return {
                **active,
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
            "logs": [],
            "account_results": [],
        }

    def is_workflow_running(self, workflow_id: str) -> bool:
        active = self._active_runs.get(workflow_id)
        return bool(active and active.get("state") == "running")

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

        accounts = self._resolve_execution_accounts(workflow, account_names)
        if not accounts:
            raise ValueError("没有可用于执行的 Telegram 账号，请先在账号管理中登录账号")

        run_id = uuid.uuid4().hex[:12]
        started_at = utc_now_iso()
        enabled_steps = self._order_steps_from_graph(workflow)

        run_state: Dict[str, Any] = {
            "workflow_id": safe_id,
            "workflow_name": workflow["name"],
            "run_id": run_id,
            "state": "running",
            "success": None,
            "total_accounts": len(accounts),
            "success_count": 0,
            "failed_count": 0,
            "started_at": started_at,
            "finished_at": None,
            "logs": [],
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
                }
                for acc in accounts
            ],
        }
        self._active_runs[safe_id] = run_state

        async def _runner() -> None:
            def _append_log(line: str) -> None:
                ts = time.strftime("%H:%M:%S")
                entry = f"[{ts}] {line}"
                run_state["logs"].append(entry)
                if len(run_state["logs"]) > 2000:
                    run_state["logs"].pop(0)

            _append_log(
                f"开始执行工作流「{workflow['name']}」，共 {len(accounts)} 个账号，{len(enabled_steps)} 个启用节点"
            )
            try:
                for idx, acc in enumerate(accounts):
                    acc_result = run_state["account_results"][idx]
                    acc_result["status"] = "running"
                    acc_result["started_at"] = utc_now_iso()
                    _append_log(f"─── [{idx + 1}/{len(accounts)}] 账号 {acc} 开始执行 ───")

                    ok, err_msg, completed, extracted = await self._execute_for_account(
                        account_name=acc,
                        workflow=workflow,
                        steps=enabled_steps,
                        log_fn=lambda msg, a=acc: _append_log(f"[{a}] {msg}"),
                        extra_vars=extra_vars,
                    )
                    acc_result["steps_completed"] = completed
                    acc_result["extracted"] = extracted
                    acc_result["finished_at"] = utc_now_iso()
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

                    if idx < len(accounts) - 1:
                        gap = parse_delay_seconds(workflow.get("account_interval", "2-5"), default=2.0)
                        if gap > 0:
                            _append_log(f"等待 {gap:.1f} 秒后切换下一个账号...")
                            await asyncio.sleep(gap)

                run_state["state"] = "finished"
                run_state["success"] = run_state["failed_count"] == 0
                run_state["finished_at"] = utc_now_iso()
                _append_log(
                    f"工作流执行结束：成功 {run_state['success_count']}/{run_state['total_accounts']}，"
                    f"失败 {run_state['failed_count']}/{run_state['total_accounts']}"
                )
            except asyncio.CancelledError:
                run_state["state"] = "cancelled"
                run_state["success"] = False
                run_state["finished_at"] = utc_now_iso()
                for item in run_state["account_results"]:
                    if item["status"] in ("pending", "running"):
                        item["status"] = "cancelled"
                _append_log("工作流已被用户手动停止")
            except Exception as exc:
                run_state["state"] = "finished"
                run_state["success"] = False
                run_state["finished_at"] = utc_now_iso()
                _append_log(f"工作流调度异常: {exc}")
            finally:
                snapshot = {
                    "run_id": run_state["run_id"],
                    "state": run_state["state"],
                    "success": bool(run_state["success"]),
                    "total_accounts": run_state["total_accounts"],
                    "success_count": run_state["success_count"],
                    "failed_count": run_state["failed_count"],
                    "started_at": run_state["started_at"],
                    "finished_at": run_state["finished_at"],
                    "account_results": [dict(r) for r in run_state["account_results"]],
                    "logs": list(run_state["logs"])[-500:],
                }
                self._save_history_entry(safe_id, snapshot)
                self._active_tasks.pop(safe_id, None)
                if run_state["state"] != "cancelled":
                    consec_count, auto_paused = self._record_circuit_breaker_outcome(
                        safe_id, succeeded=bool(run_state["success"])
                    )
                    if auto_paused:
                        _append_log(
                            f"触发连续失败熔断（已连续失败 {consec_count} 次），工作流已自动暂停以防风控"
                        )
                        try:
                            from backend.scheduler import sync_jobs

                            await sync_jobs()
                        except Exception:
                            pass
                if run_state["failed_count"] > 0 and run_state["state"] != "cancelled":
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
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def stop_workflow_run(self, workflow_id: str) -> Dict[str, Any]:
        safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
        task = self._active_tasks.get(safe_id)
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        return self.get_run_status(safe_id)

    async def _execute_for_account(
        self,
        *,
        account_name: str,
        workflow: Optional[Dict[str, Any]] = None,
        steps: List[Dict[str, Any]],
        log_fn: Callable[[str], None],
        extra_vars: Optional[Dict[str, str]] = None,
    ) -> tuple[bool, str, int, str]:
        completed = 0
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
        }

        try:
            async with account_lock:
                async with get_global_semaphore():
                    async with client:
                        try:
                            if hasattr(client, "get_me"):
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
                            if isinstance(extra_vars, dict):
                                for ek, ev in extra_vars.items():
                                    ctx["trigger_vars"][str(ek)] = str(ev)
                            if is_multi_target:
                                log_fn(f"── 目标 [{t_idx}/{len(target_slots)}] {target_label} ──")
                            try:
                                if target_bot:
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
                                            sent = await self._send_start_command(
                                                client, chat_id, username, parsed.start_param, log_fn
                                            )
                                            if sent is not None:
                                                ctx["last_sent_msg_id"] = getattr(sent, "id", 0) or 0
                                            await asyncio.sleep(2.0)

                                step_index_by_id = {
                                    str(s.get("id") or ""): i for i, s in enumerate(steps) if s.get("id")
                                }
                                cursor = 0
                                exec_guard = 0
                                max_execs = max(len(steps) * 2 + 4, 20)
                                while 0 <= cursor < len(steps) and exec_guard < max_execs:
                                    exec_guard += 1
                                    step = steps[cursor]
                                    idx = cursor + 1
                                    ctx["next_step_id"] = None
                                    log_fn(f"节点 {idx}/{len(steps)}: {self._step_label(step)}")
                                    max_retries = max(0, min(int(step.get("retry_count", 0) or 0), 3))
                                    on_error = str(step.get("on_error") or "stop").strip().lower()
                                    step_succeeded = False
                                    last_step_exc: Optional[Exception] = None
                                    for attempt in range(max_retries + 1):
                                        try:
                                            await self._execute_step(client, step, ctx, log_fn)
                                            step_succeeded = True
                                            break
                                        except asyncio.CancelledError:
                                            raise
                                        except Exception as step_exc:
                                            last_step_exc = step_exc
                                            if is_fatal_auth_error(step_exc):
                                                break
                                            if attempt < max_retries:
                                                log_fn(
                                                    f"节点执行失败（{step_exc}），将在 1.5s 后进行第 {attempt + 1}/{max_retries} 次重试..."
                                                )
                                                await asyncio.sleep(1.5)
                                            else:
                                                break
                                    if not step_succeeded:
                                        if on_error == "continue" and not is_fatal_auth_error(last_step_exc):
                                            log_fn(f"节点失败已按策略忽略并继续: {last_step_exc}")
                                        else:
                                            raise last_step_exc or RuntimeError("节点执行失败")
                                    if not is_multi_target:
                                        completed += 1
                                    if ctx.get("stop_early"):
                                        break
                                    after_delay = parse_delay_seconds(step.get("delay_after"), default=0.0)
                                    if after_delay > 0:
                                        log_fn(f"节点后等待 {after_delay:.1f} 秒...")
                                        await asyncio.sleep(after_delay)
                                    jump_id = ctx.pop("next_step_id", None)
                                    if jump_id and jump_id in step_index_by_id:
                                        cursor = step_index_by_id[jump_id]
                                    else:
                                        cursor += 1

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
            extracted_summary = " | ".join(ctx.get("extracted_values") or [])
            return True, "", completed, extracted_summary
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            extracted_summary = " | ".join(ctx.get("extracted_values") or [])
            return False, str(exc) or type(exc).__name__, completed, extracted_summary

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
        if t == "check_result":
            return "验证结果"
        if t == "condition":
            return f"条件判断（{step.get('keywords', '')[:20]}）"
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
        }

        completed = 0
        ok = True
        err_msg = ""
        try:
            try:
                if hasattr(client, "get_me"):
                    ctx["me"] = await client.get_me()
            except Exception:
                ctx["me"] = None

            for idx, step in enumerate(steps, start=1):
                _log(f"节点 {idx}/{len(steps)}: {self._step_label(step)}")
                max_retries = max(0, min(int(step.get("retry_count", 0) or 0), 3))
                on_error = str(step.get("on_error") or "stop").strip().lower()
                step_ok = False
                last_exc: Optional[Exception] = None
                for attempt in range(max_retries + 1):
                    try:
                        await self._execute_step(client, step, ctx, _log)
                        step_ok = True
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception as step_exc:
                        last_exc = step_exc
                        if attempt < max_retries:
                            _log(f"节点执行失败（{step_exc}），1.5s 后重试 ({attempt + 1}/{max_retries})...")
                            await asyncio.sleep(1.5)
                        else:
                            break
                if not step_ok:
                    if on_error == "continue":
                        _log(f"节点失败已忽略并继续: {last_exc}")
                    else:
                        raise last_exc or RuntimeError("监控动作执行失败")
                completed += 1
                if ctx.get("stop_early"):
                    break
                after_delay = parse_delay_seconds(step.get("delay_after"), default=0.0)
                if after_delay > 0:
                    await asyncio.sleep(after_delay)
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
        self._save_history_entry(wf["id"], snapshot)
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
    ) -> bool:
        """
        Attempt lightweight Telegram Mini App (WebApp) verification via RequestWebView + HTTP GET.
        Never attempts to bypass third-party anti-bot CAPTCHA gates (Turnstile/reCAPTCHA/hCaptcha).
        """
        import httpx

        log_fn(f"检测到小程序验证按钮 [{label}]: {web_url}")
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

        # 2. Load the signed WebView URL with httpx (or custom fetcher if client provides one)
        try:
            if hasattr(client, "fetch_web_view_url"):
                status_code, body = await client.fetch_web_view_url(signed_url)
            else:
                async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as http:
                    resp = await http.get(
                        signed_url,
                        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) TelegramWebApp"},
                    )
                    status_code = resp.status_code
                    body = resp.text[:8000]
        except Exception as exc:
            log_fn(f"访问小程序验证页失败: {exc}")
            return False

        body_lower = str(body or "").lower()
        if any(marker in body_lower for marker in _ANTI_BOT_CAPTCHA_MARKERS):
            log_fn(
                "检测到小程序包含第三方人机验证挑战（如 Turnstile/reCAPTCHA/hCaptcha），系统不绕过此类挑战，请在 Telegram 中手动完成该验证"
            )
            return False

        if 200 <= int(status_code) < 400:
            log_fn(f"已自动打开小程序验证页 (HTTP {status_code}) ✓")
            return True

        log_fn(f"小程序验证页返回异常状态码: HTTP {status_code}")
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
            for label, web_url in webapp_buttons:
                if await self._try_webapp_verification(client, chat_id, msg, label, web_url, log_fn):
                    return True

        content = f"{getattr(msg, 'text', None) or ''}\n{getattr(msg, 'caption', None) or ''}".strip()
        clickable = self._collect_clickable_buttons(msg)

        # 2. Image captcha (photo present) -> use AITools
        if getattr(msg, "photo", None) is not None:
            if not use_ai:
                log_fn("检测到图片验证码，但未开启 AI 识别，跳过自动解题")
                return False
            ai = self._get_ai_tools()
            if ai is None:
                log_fn("检测到图片验证码，请先在「系统设置 → AI 模型配置」配置支持识图的模型即可自动通过")
                return False
            try:
                buf = await client.download_media(msg.photo.file_id, in_memory=True)
                buf.seek(0)
                img_bytes = buf.read()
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
                log_fn(f"AI 识别图片验证码失败: {exc}")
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
        if use_ai and content and any(k in content.lower() for k in ("回答", "答案", "计算", "选择", "题", "solve", "answer")):
            ai = self._get_ai_tools()
            if ai is not None:
                try:
                    log_fn("使用 AI 分析文本验证题...")
                    ai_ans = (await ai.calculate_problem(content, system_prompt=ai_prompt or None)).strip()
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
        min_msg_id = 0 if is_group_chat else int(ctx.get("last_sent_msg_id") or 0)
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
    ) -> bool:
        deadline = time.perf_counter() + max(wait_timeout, 1.0)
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
                            return await self._try_webapp_verification(
                                client, chat_id, msg, label, str(web_url), log_fn
                            )

                        if btn_url:
                            log_fn(f"按钮 [{label}] 为链接按钮: {btn_url}")
                            return True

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
                        log_fn(f"匹配到菜单按钮 [{label}]，发送按钮文本")
                        await self._call_tg_with_flood_retry(
                            lambda lbl=label: client.send_message(chat_id, lbl),
                            log_fn,
                            f"点击菜单 [{label}]",
                        )
                        return True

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

    async def _execute_step(
        self,
        client: Any,
        step: Dict[str, Any],
        ctx: Dict[str, Any],
        log_fn: Callable[[str], None],
    ) -> None:
        step_type = step["type"]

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
            raw_kws = str(step.get("keywords") or "").strip()
            on_match = str(step.get("on_match") or "stop_success").strip().lower()
            sample_parts: List[str] = []
            tv = ctx.get("trigger_vars") or {}
            if tv.get("text"):
                sample_parts.append(str(tv["text"]))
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
            haystack = "\n".join(sample_parts)
            haystack_lower = haystack.lower()
            matched = False
            if operator == "regex":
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
            wait_timeout = float(step.get("wait_timeout", 8) or 8)
            deadline = time.perf_counter() + max(wait_timeout, 1.0)
            min_msg_id = int(ctx.get("last_sent_msg_id") or 0)
            last_seen_reply = ""

            while True:
                texts_to_check: List[str] = []
                cb_toast = str(ctx.get("last_callback_answer") or "").strip()
                if cb_toast:
                    texts_to_check.append(cb_toast)
                try:
                    recent = await self._fetch_recent_messages(client, chat_id, limit=6)
                    fresh = [m for m in recent if (getattr(m, "id", 0) or 0) >= min_msg_id]
                    for msg in (fresh or recent):
                        if getattr(getattr(msg, "from_user", None), "is_self", False):
                            continue
                        content = f"{getattr(msg, 'text', None) or ''} {getattr(msg, 'caption', None) or ''}".strip()
                        if content:
                            texts_to_check.append(content)
                except Exception:
                    pass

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
                    except re.error:
                        pass

                if last_seen_reply:
                    tv = ctx.setdefault("trigger_vars", {})
                    tv["last_reply"] = last_seen_reply
                    if not tv.get("text"):
                        tv["text"] = last_seen_reply

                for fkw in failure_kws:
                    if fkw.lower() in joined_text:
                        raise RuntimeError(f"结果验证失败，命中失败关键词「{fkw}」: {last_seen_reply[:120]}")

                if success_kws:
                    for skw in success_kws:
                        if skw.lower() in joined_text:
                            _try_extract(joined_raw)
                            log_fn(f"结果验证通过，命中成功关键词「{skw}」✓")
                            return
                else:
                    if last_seen_reply or time.perf_counter() >= deadline:
                        _try_extract(joined_raw)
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
            log_fn(f"已发送消息: {text}")
            wait_reply = float(step.get("wait_reply_seconds", 2) or 0)
            if wait_reply > 0 and chat_id != "me":
                await asyncio.sleep(wait_reply)
                try:
                    recent = await self._fetch_recent_messages(client, chat_id, limit=3)
                    for msg in recent:
                        from_user = getattr(msg, "from_user", None)
                        if not getattr(from_user, "is_self", False):
                            summary = _summarize_message(msg)
                            if summary:
                                tv = ctx.setdefault("trigger_vars", {})
                                tv["last_reply"] = summary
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
            await send_system_notification(
                global_settings,
                title=title,
                body=body,
                url=url,
                channel_override=ch_override,
            )
            log_fn(f"已推送通知（渠道: {ch}）: {title} ✓")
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
            log_fn(f"已快捷回复: {text[:80]} ✓")
            return

        if step_type == "ai_reply":
            ai_tools = self._get_ai_tools()
            if ai_tools is None:
                raise RuntimeError("「AI 处理」需要先在系统设置中配置 OpenAI 兼容 API Key")
            trigger_vars = ctx.get("trigger_vars") or {}
            prompt = _render_wf_template(str(step.get("prompt") or ""), trigger_vars)
            source_text = trigger_vars.get("text") or ""
            if not source_text and ctx.get("current_chat_id") is not None:
                recent = await self._fetch_recent_messages(client, ctx["current_chat_id"], limit=2)
                if recent:
                    source_text = str(
                        getattr(recent[0], "text", None) or getattr(recent[0], "caption", None) or ""
                    )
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
                        await ai_tools.get_reply(prompt or "请简洁处理以下内容", source_text or prompt) or ""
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
            import httpx

            trigger_vars = ctx.setdefault("trigger_vars", {})
            method = str(step.get("method") or "POST").strip().upper()
            url = _render_wf_template(str(step.get("url") or "").strip(), trigger_vars)
            if not is_safe_outbound_url(url):
                raise RuntimeError(f"拒绝不安全的外部请求地址: {url}")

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
            req_kwargs: Dict[str, Any] = {"headers": req_headers}
            if method != "GET" and body_raw:
                if body_raw.startswith("{") or body_raw.startswith("["):
                    try:
                        req_kwargs["json"] = json.loads(body_raw)
                    except Exception:
                        req_kwargs["content"] = body_raw.encode("utf-8")
                else:
                    req_kwargs["content"] = body_raw.encode("utf-8")

            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as http_client:
                resp = await http_client.request(method, url, **req_kwargs)

            status_code = int(resp.status_code)
            resp_text = (resp.text or "")[:4000]
            trigger_vars["http_status"] = str(status_code)
            trigger_vars["http_body"] = resp_text[:1000]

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
            save_var = sanitize_var_name(step.get("save_as"), default="http_value")
            extracted_val = ""
            if extract_path:
                try:
                    parsed_json = resp.json()
                    extracted_val = extract_json_path(parsed_json, extract_path)
                except Exception:
                    extracted_val = ""
                if not extracted_val:
                    try:
                        m = re.search(extract_path, resp_text)
                        if m:
                            extracted_val = (m.group(1) if m.groups() else m.group(0)).strip()
                    except re.error:
                        pass
            if extracted_val:
                trigger_vars[save_var] = extracted_val
                ctx.setdefault("extracted_values", []).append(extracted_val)
                trigger_vars["extracted"] = ", ".join(ctx["extracted_values"])
                log_fn(f"HTTP {method} {status_code} ✓ 提取 {{{save_var}}} = {extracted_val[:80]}")
            else:
                log_fn(f"HTTP {method} {status_code} ✓ ({resp_text[:80]})")
            return

        if step_type == "click_button":
            chat_id, _ = await self._resolve_step_chat(
                client, step.get("target", ""), ctx, log_fn
            )
            button_text = str(step["button_text"])
            wait_timeout = float(step.get("wait_timeout", 15) or 15)
            optional = bool(step.get("optional", False))

            clicked = await self._click_button_in_chat(
                client,
                chat_id,
                button_text,
                wait_timeout=wait_timeout,
                min_message_id=int(ctx.get("last_sent_msg_id") or 0),
                log_fn=log_fn,
                ctx=ctx,
            )
            if not clicked:
                if optional:
                    log_fn(f"未找到可选按钮「{button_text}」，已自动跳过")
                else:
                    raise RuntimeError(f"在 {wait_timeout:g} 秒内未找到匹配「{button_text}」的按钮")
            else:
                await asyncio.sleep(1.0)
            return

        raise ValueError(f"未知节点类型: {step_type}")

    async def generate_workflow_draft(
        self,
        prompt: str,
        *,
        preferred_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate a normalized visual workflow draft from plain-language description.

        Uses configured OpenAI-compatible AI model when available, and gracefully
        falls back to a deterministic local parser so beginners can test immediately.
        """
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            raise ValueError("请输入任务描述，例如：每天早上8点给 @my_bot 点击签到并检查包含签到成功")
        if len(clean_prompt) > 1500:
            clean_prompt = clean_prompt[:1500]

        warnings: List[str] = []
        raw_obj: Optional[Dict[str, Any]] = None
        mode = "local"

        ai_tools = self._get_ai_tools()
        if ai_tools is not None:
            system_prompt = (
                "你是 TG-SignPulse 的 Telegram 自动化工作流编排专家。"
                "请把用户的白话需求转换成严格合法的 JSON 对象（不要输出任何 Markdown 代码块或额外解释）。\n"
                "JSON 结构如下：\n"
                "{\n"
                '  "name": "简短中文任务名(<=24字)",\n'
                '  "description": "一句话说明",\n'
                '  "category": "scheduled | monitor | workflow",\n'
                '  "trigger_mode": "daily | range | monitor | manual",\n'
                '  "target_bots": ["@bot1", "@bot2"],\n'
                '  "auto_start_target": false,\n'
                '  "target_interval": "2-5",\n'
                '  "continue_on_target_error": true,\n'
                '  "schedule_time": "08:00",\n'
                '  "range_start": "08:00",\n'
                '  "range_end": "09:30",\n'
                '  "schedule_days": [],\n'
                '  "retry_failed_after_minutes": 0,\n'
                '  "monitor_config": {\n'
                '    "listen_chats": "",\n'
                '    "keywords": "",\n'
                '    "exclude_keywords": "",\n'
                '    "match_mode": "contains | exact | regex",\n'
                '    "ignore_self": true,\n'
                '    "ignore_bots": false,\n'
                '    "cooldown_seconds": 3,\n'
                '    "quiet_hours": ""\n'
                "  },\n"
                '  "steps": [\n'
                "    // 支持的 step.type:\n"
                '    // 1. click_button: {"type":"click_button","button_text":"签到","optional":false,"wait_timeout":15}\n'
                '    // 2. send_message: {"type":"send_message","text":"/checkin","wait_reply_seconds":2}\n'
                '    // 3. switch_target: {"type":"switch_target","target":"@bot2","auto_start":false,"wait_reply_seconds":2}\n'
                '    // 4. verify_group: {"type":"verify_group","use_ai":true,"optional":true,"wait_timeout":12}\n'
                '    // 5. join_chat: {"type":"join_chat","targets":"","auto_extract_from_reply":true,"auto_verify_group":true}\n'
                '    // 6. check_result: {"type":"check_result","success_keywords":"签到成功,已签到","failure_keywords":"失败,错误","extract_regex":""}\n'
                '    // 7. condition: {"type":"condition","operator":"contains","keywords":"已签到","on_match":"stop_success"}\n'
                '    // 8. forward_message: {"type":"forward_message","target_chat":"me","mode":"forward"}\n'
                '    // 9. push_notify: {"type":"push_notify","channel":"default","title":"监控命中","body":"{chat_title}: {text}","include_url":true}\n'
                '    // 10. reply_message: {"type":"reply_message","text":"{group1}","quote_trigger":true}\n'
                '    // 11. ai_reply: {"type":"ai_reply","prompt":"总结重点","action":"push","target_chat":"me"}\n'
                "  ],\n"
                '  "summary": "用一句大白话向用户总结生成的执行流程"\n'
                "}\n"
                "规则：\n"
                "1. 多个机器人执行相同步骤 -> 全部放入 target_bots 列表；多个机器人执行不同步骤 -> target_bots 放第一个，中间用 switch_target 切换。\n"
                "2. 说到定时/每天/每周几 -> category=scheduled，trigger_mode=daily 或 range；schedule_days 中 0=周一..6=周日，每天为空数组 []。\n"
                "3. 说到监听/监控/关键词/抢口令/转发提醒 -> category=monitor，trigger_mode=monitor，把关键词填入 monitor_config.keywords。\n"
                "4. 如果需要点击按钮且可能是首次打开机器人，可把 auto_start_target 设为 true。\n"
            )
            user_prompt = clean_prompt
            if preferred_category in {"scheduled", "monitor", "workflow"}:
                user_prompt = f"（当前页面分类参考：{preferred_category}，但请以用户实际描述为准）\n{clean_prompt}"

            try:
                import inspect
                import json_repair

                sig = inspect.signature(ai_tools.get_reply)
                params = [
                    p
                    for p in sig.parameters.values()
                    if p.name != "self"
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(params) >= 2:
                    raw_reply = await ai_tools.get_reply(system_prompt, user_prompt)
                else:
                    raw_reply = await ai_tools.get_reply(f"{system_prompt}\n\n用户需求：{user_prompt}")

                text_reply = str(raw_reply or "").strip()
                if text_reply.startswith("```"):
                    text_reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_reply, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json_repair.loads(text_reply)
                if isinstance(parsed, dict):
                    raw_obj = parsed
                    mode = "ai"
                else:
                    warnings.append("AI 返回内容格式异常，已自动使用本地规则解析生成。")
            except Exception as exc:
                warnings.append(f"AI 模型调用失败（{str(exc)[:120]}），已自动降级为本地规则解析生成。")
        else:
            warnings.append(
                "尚未在系统设置中配置 AI API Key，已使用本地规则智能解析生成；配置 AI 模型后可理解更复杂的口语需求。"
            )

        if raw_obj is None:
            raw_obj = self._heuristic_generate_workflow_draft(
                clean_prompt, preferred_category=preferred_category
            )
            mode = "local"

        draft, summary, sanitize_warnings = self._sanitize_generated_draft(
            raw_obj,
            original_prompt=clean_prompt,
            preferred_category=preferred_category,
        )
        warnings.extend(sanitize_warnings)
        return {
            "draft": draft,
            "mode": mode,
            "summary": summary,
            "warnings": warnings,
        }

    @staticmethod
    def _heuristic_generate_workflow_draft(
        prompt: str,
        *,
        preferred_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Zero-dependency local natural-language parser for common TG automation requests."""
        text = prompt.strip()
        lower = text.lower()

        # 1. Extract targets (@username, t.me links, -100... IDs)
        found_targets: List[str] = []
        seen_t: set[str] = set()
        for m in re.finditer(
            r"(?:https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_+/?=&-]+|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
            text,
        ):
            val = m.group(0).strip().rstrip(".,;，。；、)）")
            k = val.lower()
            if k not in seen_t:
                seen_t.add(k)
                found_targets.append(val)

        # 2. Detect monitor vs scheduled vs workflow
        is_monitor = any(k in text for k in ("监控", "监听", "关键词", "盯群", "抢口令", "有人发", "当群里"))
        has_time_hint = bool(
            re.search(r"每天|每日|每周|周[一二三四五六日天]|定时|随机|\d{1,2}[:：点时]", text)
        )
        if is_monitor:
            category = "monitor"
            trigger_mode = "monitor"
        elif has_time_hint or preferred_category == "scheduled":
            category = "scheduled"
            trigger_mode = "daily"
        elif preferred_category == "monitor":
            category = "monitor"
            trigger_mode = "monitor"
        else:
            category = "workflow"
            trigger_mode = "manual"

        # 3. Parse time / random range / weekdays
        schedule_time = "08:00"
        range_start = "08:00"
        range_end = "09:30"
        schedule_days: List[int] = []

        def _fmt_hhmm(h_str: str, m_str: Optional[str], pm_hint: bool = False) -> str:
            h = int(h_str)
            m = 30 if m_str == "半" else (int(m_str) if m_str else 0)
            if pm_hint and 1 <= h <= 11:
                h += 12
            h = max(0, min(23, h))
            m = max(0, min(59, m))
            return f"{h:02d}:{m:02d}"

        if not is_monitor:
            is_pm = any(w in text for w in ("下午", "晚上", "傍晚", "晚间"))
            rng_m = re.search(
                r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?\s*(?:到|至|-|~|—)\s*(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?",
                text,
            )
            if rng_m and ("随机" in text or "之间" in text or "时段" in text or category == "scheduled"):
                trigger_mode = "range"
                category = "scheduled"
                range_start = _fmt_hhmm(rng_m.group(1), rng_m.group(2) or rng_m.group(3), is_pm)
                range_end = _fmt_hhmm(rng_m.group(4), rng_m.group(5) or rng_m.group(6), is_pm)
                schedule_time = range_start
            else:
                t_m = re.search(r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)", text)
                if t_m:
                    trigger_mode = "daily"
                    category = "scheduled"
                    schedule_time = _fmt_hhmm(t_m.group(1), t_m.group(2) or t_m.group(3), is_pm)

            day_map = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
            if "工作日" in text:
                schedule_days = [0, 1, 2, 3, 4]
            elif "周末" in text:
                schedule_days = [5, 6]
            else:
                wk_m = re.search(r"(?:每周|星期|周)([一二三四五六日天、,，和与]+)", text)
                if wk_m:
                    schedule_days = sorted({day_map[ch] for ch in wk_m.group(1) if ch in day_map})

        # 4. Build monitor config or steps
        steps: List[Dict[str, Any]] = []
        monitor_config: Dict[str, Any] = {
            "listen_chats": "",
            "keywords": "",
            "exclude_keywords": "",
            "match_mode": "contains",
            "case_sensitive": False,
            "ignore_self": True,
            "ignore_bots": False,
            "cooldown_seconds": 3,
            "quiet_hours": "",
        }

        if is_monitor:
            if found_targets:
                # If prompt mentions forwarding to a specific target like "转发到 @archive"
                fwd_m = re.search(
                    r"(?:转发|复制|发)(?:到|给|至)\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                    text,
                    flags=re.IGNORECASE,
                )
                fwd_target_raw = fwd_m.group(1) if fwd_m else ""
                listen_list = [
                    t for t in found_targets if t.lower() != fwd_target_raw.lower()
                ]
                monitor_config["listen_chats"] = "\n".join(listen_list)

            # Extract keywords
            kw_m = re.search(
                r"(?:关键词|关键字|监控|监听|包含|出现)\s*[：:「\"“]?\s*([^，。；\n」\"”]{1,60}?)(?:[」\"”]|后|时|就|自动|转发|推送|通知|回复|$)",
                text,
            )
            kws_raw = kw_m.group(1).strip() if kw_m else ""
            kws_raw = re.sub(r"^(?:群里|群组|频道|消息|有|带|含|出现|关键词|关键字)+", "", kws_raw).strip()
            if not kws_raw:
                kws_raw = "抽奖, 福利, 兑换码"
            monitor_config["keywords"] = kws_raw

            excl_m = re.search(r"(?:排除|屏蔽|忽略)\s*[：:「\"“]?\s*([^，。；\n」\"”]{1,40})", text)
            if excl_m:
                monitor_config["exclude_keywords"] = excl_m.group(1).strip()

            if any(w in text for w in ("转发", "收藏夹", "复制到")):
                fwd_m = re.search(
                    r"(?:转发|复制)(?:到|给|至)\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                    text,
                    flags=re.IGNORECASE,
                )
                tgt_chat = "me"
                if fwd_m:
                    val = fwd_m.group(1).strip()
                    tgt_chat = "me" if val in ("收藏夹", "me", "ME") else val
                steps.append(
                    {
                        "type": "forward_message",
                        "target_chat": tgt_chat,
                        "mode": "copy" if "复制" in text else "forward",
                    }
                )
            if any(w in text for w in ("推送", "通知", "提醒", "bark", "webhook")):
                ch = "bark" if "bark" in lower else ("webhook" if "webhook" in lower else "default")
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": ch,
                        "title": "TG-SignPulse 监控命中",
                        "body": "命中关键词「{keyword}」\n来源：{chat_title}\n内容：{text}",
                        "include_url": True,
                    }
                )
            if any(w in text for w in ("回复", "抢楼", "跟发", "抢口令")):
                rep_m = re.search(r"(?:回复|跟发)\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
                rep_txt = rep_m.group(1).strip() if rep_m else "{group1}"
                steps.append({"type": "reply_message", "text": rep_txt, "quote_trigger": True})
            if "ai" in lower or "总结" in text:
                steps.append(
                    {
                        "type": "ai_reply",
                        "prompt": "请用简洁中文总结该消息核心信息，若包含兑换码或链接请一并提取：",
                        "action": "push",
                        "target_chat": "me",
                    }
                )
            if not steps:
                steps.append({"type": "forward_message", "target_chat": "me", "mode": "forward"})
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": "default",
                        "title": "TG-SignPulse 监控命中",
                        "body": "命中关键词「{keyword}」\n来源：{chat_title}\n内容：{text}",
                        "include_url": True,
                    }
                )

            first_kw = monitor_config["keywords"].split(",")[0].split("、")[0].strip()[:12]
            return {
                "name": f"监控_{first_kw or '关键词'}",
                "description": text[:120],
                "category": "monitor",
                "trigger_mode": "monitor",
                "target_bots": [],
                "monitor_config": monitor_config,
                "steps": steps,
                "summary": f"实时监听关键词「{monitor_config['keywords']}」，命中后自动执行 {len(steps)} 个动作。",
            }

        # Non-monitor (scheduled / workflow)
        auto_start_target = any(w in lower for w in ("/start", "打开机器人", "启动机器人", "点按钮", "点击"))
        target_bots = list(found_targets)

        # Check if user explicitly wants chained switch_target ("先...再切到/再去 @bot2")
        wants_chain = len(found_targets) >= 2 and any(
            w in text for w in ("再切", "然后切", "切换", "再去", "接着去", "再给")
        )
        if wants_chain:
            target_bots = [found_targets[0]]

        # Detect slash commands like /checkin, /sign (excluding /start)
        slash_cmds = [
            cmd
            for cmd in re.findall(r"/[A-Za-z][A-Za-z0-9_]{1,24}", text)
            if cmd.lower() != "/start"
        ]
        for cmd in slash_cmds:
            steps.append({"type": "send_message", "text": cmd, "wait_reply_seconds": 2})

        # Detect plain send text like 发送「签到」
        send_m = re.search(r"(?:发送|发消息|发一句|输入)\s*[「\"“]([^」\"”]{1,60})[」\"”]", text)
        if send_m and send_m.group(1) not in slash_cmds:
            steps.append({"type": "send_message", "text": send_m.group(1).strip(), "wait_reply_seconds": 2})

        # Detect button clicks
        btn_matches = re.findall(r"(?:点击|点一下|按下|点)\s*[「\"“]([^」\"”]{1,30})[」\"”]", text)
        if btn_matches:
            for btn in btn_matches:
                steps.append({"type": "click_button", "button_text": btn.strip(), "wait_timeout": 15, "optional": False})
        elif any(w in text for w in ("点签到", "点击签到", "按钮签到", "点按钮")):
            steps.append({"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False})

        # Detect join_chat
        if any(w in text for w in ("加群", "加入群", "关注频道", "加入频道")):
            steps.append(
                {
                    "type": "join_chat",
                    "targets": "",
                    "auto_extract_from_reply": True,
                    "auto_verify_group": True,
                    "ignore_errors": True,
                }
            )

        # Detect verify_group
        if any(w in text for w in ("验证", "算术", "人机", "captcha")):
            steps.append({"type": "verify_group", "use_ai": True, "wait_timeout": 12, "optional": True})

        # Detect condition (e.g., 已签到跳过)
        if any(w in text for w in ("已签到就跳过", "已经签到", "跳过后续")):
            steps.append(
                {
                    "type": "condition",
                    "operator": "contains",
                    "keywords": "已签到, 已经签到",
                    "on_match": "stop_success",
                }
            )

        # If chained targets detected, append switch_target + follow-up click/send
        if wants_chain:
            for extra_t in found_targets[1:]:
                steps.append({"type": "switch_target", "target": extra_t, "auto_start": True, "wait_reply_seconds": 2})
                steps.append({"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False})

        # Detect check_result
        if any(w in text for w in ("检查", "验证结果", "签到成功", "提取积分", "提取余额")):
            ok_m = re.search(r"(?:包含|出现|检查)\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
            ok_kws = ok_m.group(1).strip() if ok_m else "签到成功, 已签到, 积分"
            extract_regex = ""
            if "积分" in text:
                extract_regex = r"积分[:：\s]*(\d+)"
            elif "余额" in text:
                extract_regex = r"余额[:：\s]*([\d.]+)"
            steps.append(
                {
                    "type": "check_result",
                    "success_keywords": ok_kws,
                    "failure_keywords": "失败, 错误",
                    "extract_regex": extract_regex,
                    "wait_timeout": 8,
                }
            )

        # Detect push notification at end
        if any(w in text for w in ("推送", "通知我", "发通知")):
            steps.append(
                {
                    "type": "push_notify",
                    "channel": "default",
                    "title": "TG-SignPulse 任务通知",
                    "body": "任务执行完成：{text}",
                    "include_url": False,
                }
            )

        if not steps:
            if "签到" in text:
                steps = [
                    {"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False},
                    {
                        "type": "check_result",
                        "success_keywords": "签到成功, 已签到, 积分",
                        "failure_keywords": "失败, 错误",
                        "wait_timeout": 8,
                    },
                ]
            else:
                steps = [{"type": "send_message", "text": "/start", "wait_reply_seconds": 2}]

        primary_label = ""
        if target_bots:
            primary_label = target_bots[0].replace("https://t.me/", "").lstrip("@").split("?")[0]
        if len(target_bots) > 1:
            name = f"{primary_label or '多目标'} 等{len(target_bots)}目标签到"
        elif primary_label:
            name = f"{primary_label} 自动任务"
        else:
            name = "AI 生成定时任务" if category == "scheduled" else "AI 生成工作流"

        summary_parts = []
        if trigger_mode == "daily":
            summary_parts.append(f"每天 {schedule_time}")
        elif trigger_mode == "range":
            summary_parts.append(f"每天 {range_start}-{range_end} 随机")
        else:
            summary_parts.append("手动运行")
        if len(target_bots) > 1:
            summary_parts.append(f"依次执行 {len(target_bots)} 个目标")
        elif target_bots:
            summary_parts.append(f"针对 {target_bots[0]}")
        summary_parts.append(f"共 {len(steps)} 个步骤")

        return {
            "name": name[:36],
            "description": text[:120],
            "category": category,
            "trigger_mode": trigger_mode,
            "target_bots": target_bots,
            "auto_start_target": auto_start_target,
            "target_interval": "2-5",
            "continue_on_target_error": True,
            "schedule_time": schedule_time,
            "range_start": range_start,
            "range_end": range_end,
            "schedule_days": schedule_days,
            "retry_failed_after_minutes": 0,
            "monitor_config": monitor_config,
            "steps": steps,
            "summary": " · ".join(summary_parts),
        }

    def _sanitize_generated_draft(
        self,
        raw: Dict[str, Any],
        *,
        original_prompt: str,
        preferred_category: Optional[str] = None,
    ) -> tuple[Dict[str, Any], str, List[str]]:
        """Normalize and sanitize an AI/heuristic draft into guaranteed valid canvas state."""
        warnings: List[str] = []
        raw_mode = str(raw.get("trigger_mode") or "").strip().lower()
        if raw_mode not in {"manual", "daily", "range", "monitor"}:
            raw_cat = str(raw.get("category") or preferred_category or "workflow").strip().lower()
            raw_mode = "monitor" if raw_cat == "monitor" else ("daily" if raw_cat == "scheduled" else "manual")

        try:
            mode, t_sched, t_start, t_end = self._normalize_trigger(
                raw_mode,
                raw.get("schedule_time"),
                raw.get("range_start"),
                raw.get("range_end"),
            )
        except ValueError:
            mode, t_sched, t_start, t_end = (raw_mode if raw_mode in {"manual", "daily", "range", "monitor"} else "manual", "08:00", "08:00", "09:30")

        category = infer_workflow_category(raw.get("category"), mode)
        if category == "monitor":
            mode = "monitor"

        raw_targets = raw.get("target_bots")
        raw_single = raw.get("target_bot") or ""
        target_bots = normalize_target_bots(raw_targets, str(raw_single), validate=False)
        target_bot = target_bots[0] if target_bots else ""

        mon_cfg = normalize_monitor_config(raw.get("monitor_config"), require_keywords=False)
        if mode == "monitor" and not mon_cfg.get("keywords"):
            mon_cfg["keywords"] = "抽奖, 福利"
            warnings.append("未能从描述中识别具体监控关键词，已填入示例关键词，请按需修改。")

        raw_steps = raw.get("steps")
        if not isinstance(raw_steps, list):
            raw_steps = []
        clean_steps: List[Dict[str, Any]] = []
        for idx, st in enumerate(raw_steps):
            if not isinstance(st, dict):
                continue
            st_copy = dict(st)
            st_copy.setdefault("id", f"ai_step_{idx + 1}_{uuid.uuid4().hex[:4]}")
            st_copy["enabled"] = True
            # Fill safe placeholder for optional missing required field so normalize_step succeeds cleanly
            st_type = str(st_copy.get("type") or "").strip()
            if st_type not in SUPPORTED_STEP_TYPES:
                continue
            if st_type == "click_button" and not str(st_copy.get("button_text") or "").strip():
                st_copy["button_text"] = "签到"
            elif st_type == "send_message" and not str(st_copy.get("text") or "").strip():
                st_copy["text"] = "/checkin"
            elif st_type == "forward_message" and not str(st_copy.get("target_chat") or "").strip():
                st_copy["target_chat"] = "me"
            elif st_type == "reply_message" and not str(st_copy.get("text") or "").strip():
                st_copy["text"] = "{group1}"
            elif st_type == "ai_reply" and not str(st_copy.get("prompt") or "").strip():
                st_copy["prompt"] = "请总结该消息的核心信息"
            elif st_type == "condition" and not str(st_copy.get("keywords") or "").strip():
                st_copy["keywords"] = "已签到"
            elif st_type == "switch_target" and not str(st_copy.get("target") or "").strip():
                continue
            try:
                norm = normalize_step(st_copy)
                norm["x"] = 40 + (len(clean_steps) + 1) * 256
                norm["y"] = 140
                clean_steps.append(norm)
            except ValueError:
                continue

        if not clean_steps:
            fallback_step = (
                normalize_step({"type": "forward_message", "target_chat": "me", "mode": "forward"})
                if mode == "monitor"
                else normalize_step({"type": "click_button", "button_text": "签到"})
            )
            fallback_step["x"] = 296
            fallback_step["y"] = 140
            clean_steps = [fallback_step]

        edges = normalize_edges(None, clean_steps)
        name = str(raw.get("name") or "").strip()[:60] or (
            "AI 监控任务" if mode == "monitor" else ("AI 定时任务" if category == "scheduled" else "AI 工作流")
        )
        description = str(raw.get("description") or original_prompt[:120]).strip()[:300]
        summary = str(raw.get("summary") or "").strip() or f"已生成「{name}」，包含 {len(clean_steps)} 个可执行步骤。"

        draft = {
            "id": "",
            "name": name,
            "description": description,
            "category": category,
            "target_bot": target_bot,
            "target_bots": target_bots,
            "target_interval": str(raw.get("target_interval") or "2-5").strip() or "2-5",
            "continue_on_target_error": bool(raw.get("continue_on_target_error", True)),
            "auto_start_target": bool(raw.get("auto_start_target", False)),
            "account_names": ["*"],
            "account_interval": "2-5",
            "trigger_mode": mode,
            "schedule_time": t_sched,
            "range_start": t_start,
            "range_end": t_end,
            "schedule_days": normalize_schedule_days(raw.get("schedule_days")),
            "retry_failed_after_minutes": max(0, min(int(raw.get("retry_failed_after_minutes") or 0), 120)),
            "monitor_config": mon_cfg,
            "enabled": True,
            "steps": clean_steps,
            "edges": edges,
        }
        return draft, summary, warnings

    async def edit_workflow_from_prompt(
        self,
        workflow_id: str,
        prompt: str,
        *,
        apply: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Modify an existing workflow via plain-language instruction (LLM + local fallback)."""
        existing = self.get_workflow(workflow_id)
        if not existing:
            return None
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            raise ValueError("请输入修改指令，例如：改成每天 09:30 执行，或再加一个目标 @cloud_bot")
        if len(clean_prompt) > 1200:
            clean_prompt = clean_prompt[:1200]

        warnings: List[str] = []
        mode = "local"
        updated_raw: Optional[Dict[str, Any]] = None
        change_summary = ""

        ai_tools = self._get_ai_tools()
        if ai_tools is not None:
            compact_existing = {
                "name": existing.get("name"),
                "description": existing.get("description"),
                "category": existing.get("category"),
                "trigger_mode": existing.get("trigger_mode"),
                "target_bots": existing.get("target_bots") or ([existing["target_bot"]] if existing.get("target_bot") else []),
                "auto_start_target": existing.get("auto_start_target", False),
                "target_interval": existing.get("target_interval", "2-5"),
                "continue_on_target_error": existing.get("continue_on_target_error", True),
                "schedule_time": existing.get("schedule_time", "08:00"),
                "range_start": existing.get("range_start", "08:00"),
                "range_end": existing.get("range_end", "09:30"),
                "schedule_days": existing.get("schedule_days", []),
                "retry_failed_after_minutes": existing.get("retry_failed_after_minutes", 0),
                "monitor_config": existing.get("monitor_config"),
                "enabled": existing.get("enabled", True),
                "steps": existing.get("steps", []),
            }
            system_prompt = (
                "你是 TG-SignPulse 的工作流编辑助手。请严格根据用户的修改指令更新现有的工作流 JSON，"
                "保留未要求改动的所有字段和步骤，只返回修改后的完整 JSON 对象（不要输出 Markdown 代码块），"
                '并在 JSON 中包含字段 "change_summary"（一句简洁中文说明做了什么修改）。'
            )
            user_prompt = (
                f"当前工作流配置：\n{json.dumps(compact_existing, ensure_ascii=False)}\n\n"
                f"用户修改指令：{clean_prompt}"
            )
            try:
                import inspect
                import json_repair

                sig = inspect.signature(ai_tools.get_reply)
                params = [
                    p
                    for p in sig.parameters.values()
                    if p.name != "self"
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(params) >= 2:
                    raw_reply = await ai_tools.get_reply(system_prompt, user_prompt)
                else:
                    raw_reply = await ai_tools.get_reply(f"{system_prompt}\n\n{user_prompt}")

                text_reply = str(raw_reply or "").strip()
                if text_reply.startswith("```"):
                    text_reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_reply, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json_repair.loads(text_reply)
                if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                    updated_raw = parsed
                    change_summary = str(parsed.get("change_summary") or "").strip()
                    mode = "ai"
                else:
                    warnings.append("模型返回结构异常，已自动使用本地规则执行修改。")
            except Exception as exc:
                warnings.append(f"AI 模型调用失败（{str(exc)[:100]}），已自动使用本地规则执行修改。")

        if updated_raw is None:
            updated_raw, change_summary = self._heuristic_edit_workflow(existing, clean_prompt)
            mode = "local"

        draft, _, san_warnings = self._sanitize_generated_draft(
            updated_raw,
            original_prompt=clean_prompt,
            preferred_category=existing.get("category"),
        )
        warnings.extend(san_warnings)
        # Preserve original account binding, interval, and enabled state unless explicitly modified
        draft["account_names"] = existing.get("account_names") or ["*"]
        draft["account_interval"] = existing.get("account_interval") or "2-5"
        if "enabled" in updated_raw:
            draft["enabled"] = bool(updated_raw["enabled"])
        else:
            draft["enabled"] = bool(existing.get("enabled", True))

        final_wf: Dict[str, Any] = {**existing, **draft, "id": existing["id"]}
        if apply:
            saved = self.update_workflow(
                existing["id"],
                name=draft["name"],
                description=draft["description"],
                category=draft["category"],
                account_names=draft["account_names"],
                account_interval=draft["account_interval"],
                target_bot=draft["target_bot"],
                target_bots=draft["target_bots"],
                target_interval=draft["target_interval"],
                continue_on_target_error=draft["continue_on_target_error"],
                auto_start_target=draft["auto_start_target"],
                trigger_mode=draft["trigger_mode"],
                schedule_time=draft["schedule_time"],
                range_start=draft["range_start"],
                range_end=draft["range_end"],
                schedule_days=draft["schedule_days"],
                retry_failed_after_minutes=draft["retry_failed_after_minutes"],
                monitor_config=draft["monitor_config"],
                enabled=draft["enabled"],
                steps=draft["steps"],
                edges=draft["edges"],
            )
            if saved:
                final_wf = saved

        return {
            "workflow": final_wf,
            "change_summary": change_summary or f"已按指令更新「{final_wf['name']}」",
            "mode": mode,
            "applied": bool(apply),
            "warnings": warnings,
        }

    @staticmethod
    def _heuristic_edit_workflow(
        existing: Dict[str, Any],
        prompt: str,
    ) -> tuple[Dict[str, Any], str]:
        """Deterministic local natural-language editor for modifying an existing workflow."""
        import copy

        wf = copy.deepcopy(existing)
        text = prompt.strip()
        lower = text.lower()
        changes: List[str] = []

        # 1. Rename
        rename_m = re.search(r"(?:改名|重命名|名字改)(?:为|成)?\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
        if rename_m:
            new_name = rename_m.group(1).strip()
            if new_name:
                wf["name"] = new_name
                changes.append(f"重命名为「{new_name}」")

        # 2. Enable / Pause
        if any(w in text for w in ("暂停", "禁用", "关闭定时", "停用", "停止监控")):
            wf["enabled"] = False
            changes.append("已暂停任务")
        elif any(w in text for w in ("启用", "开启", "恢复执行", "打开定时")):
            wf["enabled"] = True
            changes.append("已启用任务")

        # 3. Retry failed after N minutes
        retry_m = re.search(r"(\d{1,3})\s*分钟.*(?:补跑|重试)", text)
        if retry_m:
            mins = max(0, min(int(retry_m.group(1)), 120))
            wf["retry_failed_after_minutes"] = mins
            changes.append(f"失败后 {mins} 分钟自动补跑")
        elif "关闭补跑" in text or "不补跑" in text:
            wf["retry_failed_after_minutes"] = 0
            changes.append("关闭失败补跑")

        # 4. Schedule time / random range / weekdays / manual
        def _fmt_hhmm(h_str: str, m_str: Optional[str], pm_hint: bool = False) -> str:
            h = int(h_str)
            m = 30 if m_str == "半" else (int(m_str) if m_str else 0)
            if pm_hint and 1 <= h <= 11:
                h += 12
            return f"{max(0, min(23, h)):02d}:{max(0, min(59, m)):02d}"

        if "手动" in text and ("改" in text or "切" in text):
            wf["trigger_mode"] = "manual"
            wf["category"] = "workflow"
            changes.append("切换为手动触发")
        elif wf.get("trigger_mode") != "monitor":
            is_pm = any(w in text for w in ("下午", "晚上", "傍晚", "晚间"))
            rng_m = re.search(
                r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?\s*(?:到|至|-|~|—)\s*(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?",
                text,
            )
            if rng_m:
                rs = _fmt_hhmm(rng_m.group(1), rng_m.group(2) or rng_m.group(3), is_pm)
                re_ = _fmt_hhmm(rng_m.group(4), rng_m.group(5) or rng_m.group(6), is_pm)
                wf["trigger_mode"] = "range"
                wf["category"] = "scheduled"
                wf["range_start"] = rs
                wf["range_end"] = re_
                changes.append(f"改为随机时段 {rs}-{re_}")
            else:
                t_m = re.search(r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)", text)
                if t_m:
                    st = _fmt_hhmm(t_m.group(1), t_m.group(2) or t_m.group(3), is_pm)
                    wf["trigger_mode"] = "daily"
                    wf["category"] = "scheduled"
                    wf["schedule_time"] = st
                    changes.append(f"定时改为 {st}")

            day_map = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
            if "工作日" in text:
                wf["schedule_days"] = [0, 1, 2, 3, 4]
                changes.append("周期改为工作日")
            elif "周末" in text:
                wf["schedule_days"] = [5, 6]
                changes.append("周期改为周末")
            elif "每天都" in text or "恢复每天" in text:
                wf["schedule_days"] = []
                changes.append("周期恢复为每天")
            else:
                wk_m = re.search(r"(?:每周|星期|周)([一二三四五六日天、,，和与]+)", text)
                if wk_m:
                    days = sorted({day_map[ch] for ch in wk_m.group(1) if ch in day_map})
                    if days:
                        wf["schedule_days"] = days
                        changes.append(f"周期改为指定星期({len(days)}天)")

        # 5. Add or remove target_bots
        found_targets = [
            m.group(0).strip().rstrip(".,;，。；、)）")
            for m in re.finditer(
                r"(?:https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_+/?=&-]+|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                text,
            )
        ]
        cur_targets = normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False)
        steps: List[Dict[str, Any]] = list(wf.get("steps") or [])

        if found_targets:
            if any(w in text for w in ("切到", "切换目标", "切换到", "再切")):
                for ft in found_targets:
                    steps.append({"type": "switch_target", "target": ft, "auto_start": True, "wait_reply_seconds": 2})
                    changes.append(f"追加切换目标 {ft}")
            elif any(w in text for w in ("移除", "删除", "去掉", "删掉")):
                rm_set = {x.lower() for x in found_targets}
                kept = [x for x in cur_targets if x.lower() not in rm_set]
                if len(kept) != len(cur_targets):
                    cur_targets = kept
                    changes.append(f"移除目标 {', '.join(found_targets)}")
            elif not any(w in text for w in ("转发到", "转发给", "转发至")):
                seen = {x.lower() for x in cur_targets}
                added = []
                for ft in found_targets:
                    if ft.lower() not in seen:
                        seen.add(ft.lower())
                        cur_targets.append(ft)
                        added.append(ft)
                if added:
                    changes.append(f"新增目标 {', '.join(added)}")
        wf["target_bots"] = cur_targets
        wf["target_bot"] = cur_targets[0] if cur_targets else ""

        # 6. Monitor keywords append
        if wf.get("trigger_mode") == "monitor":
            kw_add = re.search(r"(?:加|增加|添加|补充)\s*(?:关键词|关键字)\s*[：:「\"“]?([^，。；\n」\"”]{1,50})[」\"”]?", text)
            if kw_add:
                mon = dict(wf.get("monitor_config") or {})
                cur_kw = str(mon.get("keywords") or "").strip()
                new_kw = kw_add.group(1).strip()
                mon["keywords"] = f"{cur_kw}, {new_kw}" if cur_kw else new_kw
                wf["monitor_config"] = mon
                changes.append(f"新增监控关键词「{new_kw}」")

        # 7. Step removal or additions
        rm_step_m = re.search(r"(?:删除|去掉|删掉)第\s*(\d+)\s*步", text)
        if rm_step_m and steps:
            idx = int(rm_step_m.group(1)) - 1
            if 0 <= idx < len(steps) and len(steps) > 1:
                removed = steps.pop(idx)
                changes.append(f"删除第 {idx + 1} 步（{removed.get('type')}）")
        elif any(w in text for w in ("删除最后一步", "去掉最后一步", "删掉最后一步")) and len(steps) > 1:
            removed = steps.pop()
            changes.append(f"删除最后一步（{removed.get('type')}）")

        if any(w in text for w in ("加", "增加", "追加", "最后", "补充")):
            if any(w in text for w in ("推送", "通知")):
                ch = "bark" if "bark" in lower else ("webhook" if "webhook" in lower else "default")
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": ch,
                        "title": f"{wf.get('name', '任务')} 通知",
                        "body": "执行结果：{text}",
                        "include_url": False,
                    }
                )
                changes.append("末尾添加「推送通知」节点")
            if any(w in text for w in ("过验证", "验证码", "人机")):
                steps.append({"type": "verify_group", "use_ai": True, "wait_timeout": 12, "optional": True})
                changes.append("添加「智能过验证」节点")
            btn_m = re.search(r"(?:点击|点)\s*[「\"“]([^」\"”]{1,30})[」\"”]", text)
            if btn_m:
                steps.append({"type": "click_button", "button_text": btn_m.group(1).strip(), "wait_timeout": 15})
                changes.append(f"添加点击按钮「{btn_m.group(1).strip()}」")
            cmd_m = re.search(r"(?:发送|发)\s*(/[A-Za-z][A-Za-z0-9_]{1,24}|[「\"“][^」\"”]{1,50}[」\"”])", text)
            if cmd_m:
                msg_txt = cmd_m.group(1).strip("「\"”」")
                steps.append({"type": "send_message", "text": msg_txt, "wait_reply_seconds": 2})
                changes.append(f"添加发送消息「{msg_txt}」")
            if any(w in text for w in ("转发到", "转发给", "转发至", "转发收藏夹")):
                fwd_m = re.search(r"(?:转发)(?:到|给|至)?\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})", text, re.IGNORECASE)
                tgt = "me"
                if fwd_m:
                    v = fwd_m.group(1).strip()
                    tgt = "me" if v in ("收藏夹", "me", "ME") else v
                steps.append({"type": "forward_message", "target_chat": tgt, "mode": "forward"})
                changes.append(f"添加转发至 {tgt}")

        wf["steps"] = steps
        if not changes:
            raise ValueError(
                "未识别到明确的修改项；试试说「改成每天 09:30」「再加一个目标 @cloud_bot」「最后加一步推送通知」或「暂停任务」。"
            )
        return wf, "；".join(changes)

    def validate_workflow_health(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Run pre-flight configuration diagnostics on a workflow before execution."""
        wf = self.get_workflow(workflow_id)
        if not wf:
            return None

        checks: List[Dict[str, str]] = []
        mode = str(wf.get("trigger_mode") or "manual")
        steps = [s for s in (wf.get("steps") or []) if s.get("enabled", True)]

        # 1. Accounts check
        all_accounts = self._discover_all_accounts()
        bound = wf.get("account_names") or ["*"]
        if not all_accounts:
            checks.append({
                "level": "error",
                "title": "未检测到已登录账号",
                "detail": "请先在「账号管理」登录至少一个 Telegram 账号。",
            })
        elif "*" not in bound:
            resolved_accounts = self._resolve_execution_accounts(wf)
            missing = [a for a in bound if not a.lower().startswith("@tag:") and a not in all_accounts]
            empty_tags = [
                a for a in bound if a.lower().startswith("@tag:") and not get_accounts_by_tag(a[5:])
            ]
            if missing:
                checks.append({
                    "level": "warning",
                    "title": f"存在 {len(missing)} 个缺失账号",
                    "detail": f"账号 {', '.join(missing)} 未找到本地 Session，运行时会跳过或失败。",
                })
            elif empty_tags:
                checks.append({
                    "level": "warning",
                    "title": f"分组下暂无匹配账号 ({', '.join(empty_tags)})",
                    "detail": "请前往「账号管理」为至少一个账号打上对应分组标签。",
                })
            else:
                checks.append({
                    "level": "ok",
                    "title": f"关联账号就绪 ({len(resolved_accounts)} 个)",
                    "detail": ", ".join(resolved_accounts[:4]) + ("..." if len(resolved_accounts) > 4 else ""),
                })
        else:
            checks.append({
                "level": "ok",
                "title": f"关联全部账号 ({len(all_accounts)} 个)",
                "detail": "将按顺序依次执行。",
            })

        # 2. Targets / Monitor rules check
        targets = normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False)
        if mode == "monitor":
            mon = wf.get("monitor_config") or {}
            kws = str(mon.get("keywords") or "").strip()
            if not kws:
                checks.append({
                    "level": "error",
                    "title": "未填写监控关键词",
                    "detail": "请在触发器中至少填写一个监控关键词或正则。",
                })
            else:
                if mon.get("match_mode") == "regex":
                    try:
                        validate_safe_regex(kws)
                        checks.append({"level": "ok", "title": "监控正则语法正常", "detail": kws[:50]})
                    except ValueError as exc:
                        checks.append({"level": "error", "title": "监控正则表达式有误或存在风险", "detail": str(exc)})
                else:
                    checks.append({"level": "ok", "title": "监控关键词已配置", "detail": kws[:50]})
        else:
            has_step_target = any(
                str(s.get("target") or s.get("bot_url") or s.get("targets") or "").strip()
                for s in steps
            )
            if not targets and not has_step_target:
                checks.append({
                    "level": "error",
                    "title": "缺少目标机器人或群组",
                    "detail": "请在开始触发节点添加至少一个目标机器人、群组或频道。",
                })
            else:
                checks.append({
                    "level": "ok",
                    "title": f"目标会话已配置 ({len(targets) or 1} 个)",
                    "detail": ", ".join(targets[:3]) + ("..." if len(targets) > 3 else ""),
                })

        # 3. Step-level regex & external dependencies check
        if not steps:
            checks.append({
                "level": "warning",
                "title": "未配置启用中的执行节点",
                "detail": "当前流程没有可执行的步骤，运行将直接结束。",
            })
        needs_ai = False
        needs_push = False
        enabled_step_ids = {str(s.get("id") or "") for s in steps}
        for idx, s in enumerate(steps, start=1):
            st = s.get("type")
            if st == "ai_reply":
                needs_ai = True
            elif st == "verify_group" and s.get("use_ai", True):
                needs_ai = True
            elif st == "push_notify":
                needs_push = True
            elif st == "check_result" and str(s.get("extract_regex") or "").strip():
                try:
                    validate_safe_regex(str(s["extract_regex"]))
                except ValueError as exc:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步提取正则无效或存在风险",
                        "detail": str(exc),
                    })
            elif st == "condition":
                if s.get("operator") == "regex":
                    try:
                        validate_safe_regex(str(s.get("keywords") or ""))
                    except ValueError as exc:
                        checks.append({
                            "level": "error",
                            "title": f"第 {idx} 步条件正则无效或存在风险",
                            "detail": str(exc),
                        })
                cur_sid = str(s.get("id") or "")
                for branch_label, ref_key in (("True", "true_step_id"), ("False", "false_step_id")):
                    ref_id = str(s.get(ref_key) or "").strip()
                    if not ref_id:
                        continue
                    if ref_id == cur_sid:
                        checks.append({
                            "level": "error",
                            "title": f"第 {idx} 步 {branch_label} 分支指向自身",
                            "detail": "条件分支不能跳转到当前节点本身，请重新选择目标节点。",
                        })
                    elif ref_id not in enabled_step_ids:
                        checks.append({
                            "level": "warning",
                            "title": f"第 {idx} 步 {branch_label} 分支目标不存在或已禁用",
                            "detail": f"目标节点 ID ({ref_id}) 未在启用步骤列表中，运行时将自动跳过。",
                        })
            elif st == "http_request":
                raw_url = str(s.get("url") or "").strip()
                if not raw_url:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步外部接口未填写 URL",
                        "detail": "请填写 http:// 或 https:// 接口地址。",
                    })
                elif "{" not in raw_url and not is_safe_outbound_url(raw_url):
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步外部接口 URL 不安全",
                        "detail": "禁止访问非 HTTP(S) 协议或云元数据地址。",
                    })

        if needs_ai and self._get_ai_tools() is None:
            checks.append({
                "level": "warning",
                "title": "未配置 AI API Key",
                "detail": "流程含 AI 处理或 AI 识图验证节点，建议前往「系统设置」配置模型 API Key。",
            })
        if needs_push:
            try:
                from backend.services.config import get_config_service

                gs = get_config_service().get_global_settings()
                has_channel = bool(
                    gs.get("notify_bark_url")
                    or gs.get("notify_webhook_url")
                    or (gs.get("bot_token") and gs.get("bot_chat_id"))
                )
                if not has_channel:
                    checks.append({
                        "level": "warning",
                        "title": "未配置通知推送渠道",
                        "detail": "流程含「推送通知」节点，但尚未在系统设置中配置 Telegram Bot / Bark / Webhook。",
                    })
            except Exception:
                pass

        has_error = any(c["level"] == "error" for c in checks)
        return {
            "ok": not has_error,
            "checks": checks,
        }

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
        text = str(raw or "").strip()
        if not text:
            return None, ""
        m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*([^\d\s,，;；/()（）]{0,12})", text)
        if not m:
            return None, ""
        try:
            num = float(m.group(1))
        except ValueError:
            return None, ""
        unit = (m.group(2) or "").strip()
        return num, unit

    def get_extracted_ledger(
        self,
        *,
        account_name: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """Aggregate extracted points/balances & check-in streaks per (account, workflow)."""
        acc_filter = str(account_name or "").strip()
        workflows = self._load_store_unlocked().get("workflows", [])
        wf_name_map = {str(w.get("id") or ""): str(w.get("name") or w.get("id") or "") for w in workflows}
        rows: List[Dict[str, Any]] = []

        for wf_id, wf_name in wf_name_map.items():
            if not wf_id:
                continue
            history = self.get_history(wf_id, limit=60)
            if not history:
                continue

            # Group runs by account in chronological order (oldest -> newest)
            by_acc: Dict[str, List[Dict[str, Any]]] = {}
            for entry in reversed(history):
                run_time = str(entry.get("finished_at") or entry.get("started_at") or "").strip()
                for ar in entry.get("account_results") or []:
                    if not isinstance(ar, dict):
                        continue
                    acc = str(ar.get("account_name") or "").strip()
                    if not acc:
                        continue
                    if acc_filter and acc != acc_filter:
                        continue
                    by_acc.setdefault(acc, []).append(
                        {
                            "time": str(ar.get("finished_at") or run_time),
                            "status": str(ar.get("status") or ""),
                            "extracted": str(ar.get("extracted") or "").strip(),
                        }
                    )

            for acc, samples in by_acc.items():
                total_runs = len(samples)
                success_runs = sum(1 for s in samples if s["status"] == "success")
                extracted_samples = [s for s in samples if s["extracted"]]
                if not extracted_samples and success_runs == 0:
                    continue

                # Compute check-in streak (consecutive distinct calendar dates ending at latest success day)
                success_dates = sorted(
                    {
                        s["time"][:10]
                        for s in samples
                        if s["status"] == "success" and len(s["time"]) >= 10
                    }
                )
                streak = 0
                if success_dates:
                    streak = 1
                    try:
                        prev_d = datetime.strptime(success_dates[-1], "%Y-%m-%d").date()
                        for d_str in reversed(success_dates[:-1]):
                            cur_d = datetime.strptime(d_str, "%Y-%m-%d").date()
                            if (prev_d - cur_d).days == 1:
                                streak += 1
                                prev_d = cur_d
                            else:
                                break
                    except ValueError:
                        streak = len(success_dates)

                latest_raw = extracted_samples[-1]["extracted"] if extracted_samples else ""
                latest_num, unit = self._parse_extracted_number(latest_raw)
                prev_num: Optional[float] = None
                if len(extracted_samples) >= 2:
                    prev_num, _ = self._parse_extracted_number(extracted_samples[-2]["extracted"])
                delta: Optional[float] = None
                if latest_num is not None and prev_num is not None:
                    delta = round(latest_num - prev_num, 4)

                recent_points = []
                for s in extracted_samples[-7:]:
                    n_val, _ = self._parse_extracted_number(s["extracted"])
                    recent_points.append(
                        {
                            "date": s["time"][5:10] if len(s["time"]) >= 10 else s["time"],
                            "raw": s["extracted"],
                            "num": n_val,
                        }
                    )

                last_updated = samples[-1]["time"]
                rows.append(
                    {
                        "account_name": acc,
                        "workflow_id": wf_id,
                        "workflow_name": wf_name,
                        "latest_raw": latest_raw,
                        "latest_num": latest_num,
                        "unit": unit,
                        "previous_num": prev_num,
                        "delta": delta,
                        "success_runs": success_runs,
                        "total_runs": total_runs,
                        "streak_days": streak,
                        "last_updated": last_updated,
                        "recent_points": recent_points,
                    }
                )

        rows.sort(
            key=lambda r: (
                bool(r["latest_raw"]),
                str(r["last_updated"] or ""),
            ),
            reverse=True,
        )
        return rows[: max(1, min(limit, 500))]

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

        resolved_accounts = self._resolve_execution_accounts(wf)
        sim_account = (account_name or "").strip() or (resolved_accounts[0] if resolved_accounts else "demo_account")
        targets = normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False)
        current_target = targets[0] if targets else ""
        mode = str(wf.get("trigger_mode") or "manual")
        sample_text = str(sample_reply or "").strip() or "签到成功，今日获得 68 积分，当前余额 520 积分"

        now = datetime.now()
        sim_vars: Dict[str, str] = {
            "account": sim_account,
            "workflow": str(wf.get("name") or safe_id),
            "target": current_target or "(未指定目标)",
            "chat_title": current_target or "示例群组/机器人",
            "sender": "DemoUser",
            "date": now.strftime("%Y-%m-%d"),
            "time": now.strftime("%H:%M:%S"),
            "text": sample_text,
            "last_reply": sample_text,
            "extracted": "",
            "keyword": "",
            "match": "",
            "group1": "",
            "url": "https://t.me/demo_chat/1001",
        }
        try:
            for vk, vv in get_account_vars(sim_account).items():
                sim_vars[f"var.{vk}"] = vv
        except Exception:
            pass

        triggered = True
        trigger_summary = ""
        if mode == "monitor":
            mon_cfg = wf.get("monitor_config") or {}
            match_info = match_monitor_message(
                mon_cfg,
                sample_text,
                is_self=sample_is_self,
                is_bot=sample_is_bot,
            )
            if match_info is None:
                triggered = False
                trigger_summary = "示例消息未命中监控规则（可能未含关键词、命中了排除词，或被忽略自身/机器人过滤）"
            else:
                sim_vars["keyword"] = str(match_info.get("keyword") or "")
                sim_vars["match"] = str(match_info.get("match") or "")
                sim_vars["group1"] = str(match_info.get("group1") or "")
                trigger_summary = f"命中监控关键词「{sim_vars['keyword']}」" + (
                    f"，捕获分组1=「{sim_vars['group1']}」" if sim_vars["group1"] else ""
                )
        else:
            trigger_summary = f"触发账号 {sim_account}（共匹配 {len(resolved_accounts)} 个账号），目标 {', '.join(targets) if targets else '未填'}"

        trace: List[Dict[str, Any]] = []
        extracted_vals: List[str] = []
        overall_ok = True
        halted = not triggered
        skip_until_step_id: Optional[str] = None

        def _split_kw(raw_str: Any) -> List[str]:
            parts = str(raw_str or "").replace("，", ",").replace("\n", ",").split(",")
            return [p.strip() for p in parts if p.strip()]

        all_steps = wf.get("steps") or []
        valid_step_ids = {str(s.get("id") or "") for s in all_steps if s.get("id")}
        for idx, step in enumerate(all_steps, start=1):
            st_type = str(step.get("type") or "")
            step_id = str(step.get("id") or f"s_{idx}")
            if skip_until_step_id:
                if step_id == skip_until_step_id:
                    skip_until_step_id = None
                else:
                    trace.append({
                        "index": idx,
                        "id": step_id,
                        "type": st_type,
                        "status": "skipped",
                        "target": current_target,
                        "summary": "条件分支未走此路径，已跳过",
                        "detail": "",
                        "rendered_preview": "",
                    })
                    continue
            if step.get("enabled") is False:
                trace.append({
                    "index": idx,
                    "id": step_id,
                    "type": st_type,
                    "status": "skipped",
                    "target": current_target,
                    "summary": "该节点已禁用，跳过执行",
                    "detail": "",
                    "rendered_preview": "",
                })
                continue

            if halted:
                trace.append({
                    "index": idx,
                    "id": step_id,
                    "type": st_type,
                    "status": "skipped",
                    "target": current_target,
                    "summary": "前序节点已终止流程，未执行",
                    "detail": "",
                    "rendered_preview": "",
                })
                continue

            eff_target = str(step.get("target") or "").strip() or current_target

            if st_type == "switch_target":
                nxt = str(step.get("target") or "").strip()
                if not nxt:
                    overall_ok = False
                    halted = True
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type, "status": "error",
                        "target": current_target, "summary": "缺少目标会话", "detail": "请填写要切换的目标机器人或群组。", "rendered_preview": "",
                    })
                else:
                    current_target = nxt
                    sim_vars["target"] = nxt
                    sim_vars["chat_title"] = "收藏夹" if nxt.lower() == "me" else nxt
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type, "status": "pass",
                        "target": current_target, "summary": f"后续目标已切换为 {nxt}",
                        "detail": "同时发送 /start" if step.get("auto_start") else "", "rendered_preview": "",
                    })
            elif st_type == "send_message":
                rendered = _render_wf_template(str(step.get("text") or ""), sim_vars)
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass" if rendered else "error",
                    "target": eff_target, "summary": f"模拟发送消息到 {eff_target or '当前会话'}",
                    "detail": f"等待回复 {step.get('wait_reply_seconds', 2)}s", "rendered_preview": rendered,
                })
                if not rendered:
                    overall_ok = False
            elif st_type == "click_button":
                btn = str(step.get("button_text") or "").strip()
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass" if btn else "error",
                    "target": eff_target, "summary": f"查找并点击包含「{btn}」的按钮" if btn else "未填写按钮文字",
                    "detail": f"超时 {step.get('wait_timeout', 15)}s" + (" · 找不到时忽略" if step.get("optional") else ""),
                    "rendered_preview": "",
                })
                if not btn:
                    overall_ok = False
            elif st_type == "condition":
                op = str(step.get("operator") or "contains").lower()
                kws = _split_kw(step.get("keywords"))
                on_match = str(step.get("on_match") or "stop_success")
                matched = False
                hit_kw = ""
                if op == "regex":
                    for pat in kws:
                        try:
                            if re.search(pat, sample_text, re.IGNORECASE):
                                matched = True
                                hit_kw = pat
                                break
                        except re.error:
                            pass
                elif op == "not_contains":
                    matched = all(k.lower() not in sample_text.lower() for k in kws) if kws else False
                    hit_kw = "均未包含"
                else:
                    for k in kws:
                        if k.lower() in sample_text.lower():
                            matched = True
                            hit_kw = k
                            break
                if has_explicit_branches(step):
                    branch_target = resolve_condition_branch_target(step, matched)
                    if branch_target and branch_target in valid_step_ids:
                        skip_until_step_id = branch_target
                        trace.append({
                            "index": idx, "id": step_id, "type": st_type,
                            "status": "pass",
                            "target": eff_target,
                            "summary": f"条件判断：{'命中 (True)' if matched else '未命中 (False)'}（{hit_kw or ', '.join(kws)}）→ 跳转分支节点 {branch_target}",
                            "detail": f"基于示例文本：{sample_text[:80]}",
                            "rendered_preview": "",
                        })
                    else:
                        halted = True
                        trace.append({
                            "index": idx, "id": step_id, "type": st_type,
                            "status": "stopped",
                            "target": eff_target,
                            "summary": f"条件判断：{'命中 (True)' if matched else '未命中 (False)'}（{hit_kw or ', '.join(kws)}）→ 该分支结束",
                            "detail": f"基于示例文本：{sample_text[:80]}",
                            "rendered_preview": "",
                        })
                else:
                    should_stop = (on_match == "stop_success" and matched) or (on_match == "continue" and not matched)
                    if should_stop:
                        halted = True
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type,
                        "status": "stopped" if should_stop else "pass",
                        "target": eff_target,
                        "summary": f"条件判断：{'命中' if matched else '未命中'}（{hit_kw or ', '.join(kws)}）→ {'提前正常结束' if should_stop else '继续后续节点'}",
                        "detail": f"基于示例文本：{sample_text[:80]}",
                        "rendered_preview": "",
                    })
            elif st_type == "check_result":
                s_kws = _split_kw(step.get("success_keywords"))
                f_kws = _split_kw(step.get("failure_keywords"))
                ex_re = str(step.get("extract_regex") or "").strip()
                save_var = sanitize_var_name(step.get("save_as"), default="")
                fail_hit = next((k for k in f_kws if k.lower() in sample_text.lower()), None)
                succ_hit = next((k for k in s_kws if k.lower() in sample_text.lower()), None)
                if fail_hit:
                    overall_ok = False
                    if step.get("on_error") != "continue":
                        halted = True
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type, "status": "error",
                        "target": eff_target, "summary": f"验证失败：命中失败关键词「{fail_hit}」",
                        "detail": sample_text[:100], "rendered_preview": "",
                    })
                elif s_kws and not succ_hit:
                    overall_ok = False
                    if step.get("on_error") != "continue":
                        halted = True
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type, "status": "error",
                        "target": eff_target, "summary": f"验证失败：未命中成功关键词（{', '.join(s_kws)}）",
                        "detail": sample_text[:100], "rendered_preview": "",
                    })
                else:
                    ex_val = ""
                    if ex_re:
                        try:
                            m = re.search(ex_re, sample_text)
                            if m:
                                ex_val = (m.group(1) if m.groups() else m.group(0)).strip()
                                if ex_val:
                                    extracted_vals.append(ex_val)
                                    sim_vars["extracted"] = ", ".join(extracted_vals)
                                    if save_var:
                                        sim_vars[save_var] = ex_val
                        except re.error:
                            pass
                    detail_parts = []
                    if succ_hit:
                        detail_parts.append(f"命中「{succ_hit}」")
                    if ex_val:
                        detail_parts.append(f"提取={ex_val}" + (f" -> {{{save_var}}}" if save_var else ""))
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type, "status": "pass",
                        "target": eff_target, "summary": "结果验证通过" + (f"（{' · '.join(detail_parts)}）" if detail_parts else ""),
                        "detail": "", "rendered_preview": ex_val,
                    })
            elif st_type == "push_notify":
                title_r = _render_wf_template(str(step.get("title") or ""), sim_vars)
                body_r = _render_wf_template(str(step.get("body") or ""), sim_vars)
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": str(step.get("channel") or "default"),
                    "summary": f"模拟推送通知（渠道: {step.get('channel') or 'default'}）",
                    "detail": f"标题：{title_r}",
                    "rendered_preview": body_r,
                })
            elif st_type == "http_request":
                method = str(step.get("method") or "POST").upper()
                url_r = _render_wf_template(str(step.get("url") or "").strip(), sim_vars)
                body_r = _render_wf_template(str(step.get("body") or "").strip(), sim_vars)
                safe = is_safe_outbound_url(url_r)
                if not safe:
                    overall_ok = False
                else:
                    save_var = sanitize_var_name(step.get("save_as"), default="http_value")
                    sim_vars["http_status"] = "200"
                    sim_vars[save_var] = "<mock_http_value>"
                trace.append({
                    "index": idx, "id": step_id, "type": st_type,
                    "status": "pass" if safe else "error",
                    "target": url_r or "(未填URL)",
                    "summary": f"模拟 {method} {url_r}" if safe else f"URL 校验不通过：{url_r or '空'}",
                    "detail": f"期望状态 {step.get('expect_status', '2xx')} · 超时 {step.get('timeout', 10)}s",
                    "rendered_preview": body_r,
                })
            elif st_type == "reply_message":
                rendered = _render_wf_template(str(step.get("text") or ""), sim_vars)
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass" if rendered else "error",
                    "target": eff_target, "summary": "在原群快捷回复",
                    "detail": "引用触发消息" if step.get("quote_trigger", True) else "直接发送",
                    "rendered_preview": rendered,
                })
            elif st_type == "forward_message":
                tgt_c = str(step.get("target_chat") or "me")
                prefix_r = _render_wf_template(str(step.get("copy_prefix") or ""), sim_vars)
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": tgt_c, "summary": f"{'复制发送' if step.get('mode') == 'copy' else '转发'}到 {tgt_c}",
                    "detail": f"前缀：{prefix_r}" if prefix_r else "",
                    "rendered_preview": f"{prefix_r}\n{sample_text}".strip() if prefix_r else sample_text[:120],
                })
            elif st_type == "ai_reply":
                prompt_r = _render_wf_template(str(step.get("prompt") or ""), sim_vars)
                has_ai = self._get_ai_tools() is not None
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass" if has_ai else "stopped",
                    "target": str(step.get("action") or "push"),
                    "summary": f"AI 处理（动作: {step.get('action') or 'push'}）" + ("" if has_ai else " · 提示：尚未配置 AI Key"),
                    "detail": f"Prompt：{prompt_r[:90]}",
                    "rendered_preview": "",
                })
            else:
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": eff_target, "summary": f"模拟执行节点 {st_type}",
                    "detail": "", "rendered_preview": "",
                })

        return {
            "ok": overall_ok and triggered,
            "triggered": triggered,
            "trigger_summary": trigger_summary,
            "resolved_accounts": resolved_accounts,
            "targets": targets,
            "final_vars": {k: v for k, v in sim_vars.items() if v},
            "steps": trace,
        }


_workflow_service: Optional[WorkflowService] = None


def get_workflow_service() -> WorkflowService:
    global _workflow_service
    if _workflow_service is None:
        _workflow_service = WorkflowService()
    return _workflow_service
