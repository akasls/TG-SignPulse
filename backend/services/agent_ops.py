"""Sanitized domain operations shared by /api/agent/* REST routes and /mcp tools.

All responses strictly redact secrets (webhook_secret, proxy passwords, API keys,
Telegram sessions) so AI agents can monitor and control workflows safely.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from backend.core.logging_utils import redact_sensitive_text
from backend.services.workflows import get_workflow_service


async def _sync_all_runtime() -> None:
    from backend.scheduler import sync_jobs

    await sync_jobs()
    try:
        from backend.services.keyword_monitor import get_keyword_monitor_service

        await get_keyword_monitor_service().restart_from_tasks()
    except Exception:
        pass


_DROP_SECRET_KEYS = frozenset(
    {
        "webhook_secret",
        "session_string",
        "password_hash",
        "totp_secret",
        "totp_recovery_codes",
    }
)
_REDACT_EXACT_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "bot_token",
        "auth_token",
        "bearer_token",
        "private_key",
        "cookie",
        "cookies",
        "authorization",
        "proxy_authorization",
        "x-api-key",
        "credential",
        "credentials",
        "emergency_key",
    }
)
_REDACT_SUFFIX_KEYS = (
    "_secret",
    "_password",
    "_passwd",
    "_token",
    "_api_key",
    "_apikey",
    "_private_key",
    "_cookie",
    "_cookies",
)
_SENSITIVE_HEADER_MARKERS = (
    "auth",
    "token",
    "secret",
    "key",
    "cookie",
    "passwd",
    "password",
    "session",
)

_MAX_WF_NAME_LEN = 120
_MAX_WF_DESC_LEN = 2000
_MAX_WF_STEPS = 100
_MAX_WF_EDGES = 200
_MAX_WF_ACCOUNTS = 200
_MAX_WF_TARGETS = 50


def _is_sensitive_key(key: str) -> bool:
    kl = str(key or "").strip().lower()
    if not kl:
        return False
    if kl in _REDACT_EXACT_KEYS:
        return True
    return kl.endswith(_REDACT_SUFFIX_KEYS)


def _redact_headers_dict(headers: Dict[str, Any]) -> Dict[str, Any]:
    redacted: Dict[str, Any] = {}
    for k, v in headers.items():
        kl = str(k or "").lower()
        if any(marker in kl for marker in _SENSITIVE_HEADER_MARKERS):
            redacted[k] = "[REDACTED]"
        else:
            redacted[k] = redact_sensitive_text(str(v))
    return redacted


def redact_agent_payload(obj: Any, *, _depth: int = 0) -> Any:
    """Recursively scrub secrets and sensitive fields from any response returned to AI agents."""
    if _depth > 16:
        return "[TRUNCATED]"
    if isinstance(obj, str):
        return redact_sensitive_text(obj)
    if isinstance(obj, list):
        return [redact_agent_payload(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k or "").strip().lower()
            if kl in _DROP_SECRET_KEYS:
                continue
            if kl == "headers" and isinstance(v, dict):
                out[k] = _redact_headers_dict(v)
            elif _is_sensitive_key(kl):
                if v is None or v == "":
                    out[k] = v
                else:
                    out[k] = "[REDACTED]"
            else:
                out[k] = redact_agent_payload(v, _depth=_depth + 1)
        return out
    return obj


def _validate_workflow_mutation_bounds(payload: Dict[str, Any], *, is_create: bool) -> None:
    if not isinstance(payload, dict):
        raise ValueError("工作流配置必须为对象字典")
    if "name" in payload and payload["name"] is not None:
        name_str = str(payload["name"]).strip()
        if len(name_str) > _MAX_WF_NAME_LEN:
            raise ValueError(f"工作流名称长度不能超过 {_MAX_WF_NAME_LEN} 个字符")
    if "description" in payload and payload["description"] is not None:
        if len(str(payload["description"])) > _MAX_WF_DESC_LEN:
            raise ValueError(f"工作流描述长度不能超过 {_MAX_WF_DESC_LEN} 个字符")
    if "steps" in payload and payload["steps"] is not None:
        steps = payload["steps"]
        if not isinstance(steps, list):
            raise ValueError("steps 必须为数组")
        if len(steps) > _MAX_WF_STEPS:
            raise ValueError(f"工作流步骤数不能超过 {_MAX_WF_STEPS}")
        if not all(isinstance(s, dict) for s in steps):
            raise ValueError("steps 数组元素必须为对象")
    elif is_create:
        raise ValueError("创建工作流必须提供 steps 步骤数组")
    if "edges" in payload and payload["edges"] is not None:
        edges = payload["edges"]
        if not isinstance(edges, list) or len(edges) > _MAX_WF_EDGES:
            raise ValueError(f"工作流连线数不能超过 {_MAX_WF_EDGES}")
    if "account_names" in payload and payload["account_names"] is not None:
        accs = payload["account_names"]
        if not isinstance(accs, list) or len(accs) > _MAX_WF_ACCOUNTS:
            raise ValueError(f"account_names 数量不能超过 {_MAX_WF_ACCOUNTS}")
        if not all(isinstance(a, str) and len(a.strip()) <= 64 for a in accs):
            raise ValueError("account_names 元素必须为不超过 64 字符的字符串")
    if "target_bots" in payload and payload["target_bots"] is not None:
        targets = payload["target_bots"]
        if not isinstance(targets, list) or len(targets) > _MAX_WF_TARGETS:
            raise ValueError(f"target_bots 数量不能超过 {_MAX_WF_TARGETS}")


def sanitize_workflow(wf: Dict[str, Any]) -> Dict[str, Any]:
    """Return a deep-sanitized copy of a workflow dict safe for external AI agents."""
    clean = copy.deepcopy(wf)
    if isinstance(clean.get("last_run"), dict):
        clean["last_run"] = _sanitize_run_status(clean["last_run"])
    return redact_agent_payload(clean)


def _sanitize_run_status(st: Dict[str, Any]) -> Dict[str, Any]:
    clean = copy.deepcopy(st)
    if isinstance(clean.get("logs"), list):
        clean["logs"] = [redact_sensitive_text(str(line)) for line in clean["logs"][-120:]]
    return redact_agent_payload(clean)


def resolve_workflow(identifier: str) -> Dict[str, Any]:
    """Resolve a workflow by exact ID, exact name (case-insensitive), or unique partial name."""
    raw = str(identifier or "").strip()
    if not raw:
        raise ValueError("请提供工作流 ID 或名称")

    svc = get_workflow_service()
    wfs = svc.list_workflows()
    needle = raw.lower()

    # 1. Exact ID match
    for wf in wfs:
        if str(wf.get("id") or "").lower() == needle:
            return wf

    # 2. Exact name match
    for wf in wfs:
        if str(wf.get("name") or "").strip().lower() == needle:
            return wf

    # 3. Partial name match (only if unambiguous)
    partial = [wf for wf in wfs if needle in str(wf.get("name") or "").lower()]
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        names = ", ".join(f"{w.get('name')} ({w.get('id')})" for w in partial[:5])
        raise ValueError(f"匹配到多个工作流，请使用精确名称或 ID：{names}")

    raise LookupError(f"未找到工作流：{raw}")


def op_get_overview() -> Dict[str, Any]:
    from backend.api.routes.config import _collect_runtime_status
    from backend.services.telegram import get_telegram_service

    rt = _collect_runtime_status()
    wfs = get_workflow_service().list_workflows()
    accounts = get_telegram_service().list_accounts()

    running_wfs = [
        {"id": w.get("id"), "name": w.get("name")}
        for w in wfs
        if w.get("is_running") or (w.get("last_run") or {}).get("state") == "running"
    ]
    failed_wfs = [
        {
            "id": w.get("id"),
            "name": w.get("name"),
            "failed_count": (w.get("last_run") or {}).get("failed_count", 0),
        }
        for w in wfs
        if w.get("last_run")
        and not w["last_run"].get("success")
        and w["last_run"].get("state") not in ("running", "cancelled")
    ]
    expired_accounts = [
        str(a.get("name"))
        for a in accounts
        if a.get("needs_relogin") or a.get("status") in ("invalid", "error")
    ]

    return {
        "status": "ok",
        "runtime": {
            "rss_mb": rt.rss_mb,
            "storage_mb": rt.storage_mb,
            "uptime_seconds": rt.uptime_seconds,
            "scheduled_jobs": rt.scheduled_jobs,
            "active_monitor_workflows": rt.active_monitor_workflows,
            "total_workflows": len(wfs),
            "enabled_workflows": sum(1 for w in wfs if w.get("enabled", True)),
            "running_workflows_count": len(running_wfs),
            "failed_workflows_count": rt.failed_workflows_count,
            "total_accounts": len(accounts),
            "expired_accounts_count": rt.expired_accounts_count,
        },
        "running_workflows": running_wfs,
        "failed_workflows": failed_wfs[:15],
        "expired_accounts": expired_accounts,
    }


def op_get_daily_briefing() -> Dict[str, Any]:
    """One-shot operational briefing for AI agents: today's success rate, failures, expired accounts & upcoming queue."""
    from datetime import datetime

    today_str = datetime.now().strftime("%Y-%m-%d")
    overview = op_get_overview()
    today_logs = op_get_recent_logs(limit=200, date=today_str)
    today_total = len(today_logs)
    today_ok = sum(1 for item in today_logs if item.get("success"))
    today_fail = today_total - today_ok
    success_rate = round((today_ok / today_total) * 100, 1) if today_total > 0 else 100.0

    wfs = get_workflow_service().list_workflows()
    upcoming = [
        {
            "id": w.get("id"),
            "name": w.get("name"),
            "trigger_mode": w.get("trigger_mode"),
            "next_run_at": w.get("next_run_at"),
        }
        for w in wfs
        if w.get("enabled", True) and w.get("next_run_at")
    ]
    upcoming.sort(key=lambda x: str(x.get("next_run_at") or ""))

    failed_today_samples = [
        {
            "task_name": item.get("task_name"),
            "account_name": item.get("account_name"),
            "time": item.get("created_at"),
            "summary": item.get("summary") or item.get("message") or "",
        }
        for item in today_logs
        if not item.get("success")
    ][:10]

    return {
        "date": today_str,
        "today": {
            "total_runs": today_total,
            "success_runs": today_ok,
            "failed_runs": today_fail,
            "success_rate_pct": success_rate,
        },
        "runtime": overview.get("runtime", {}),
        "running_workflows": overview.get("running_workflows", []),
        "failed_workflows": overview.get("failed_workflows", []),
        "failed_today_samples": failed_today_samples,
        "expired_accounts": overview.get("expired_accounts", []),
        "upcoming_workflows": upcoming[:10],
    }


def op_list_workflows(
    *,
    query: str = "",
    enabled: Optional[bool] = None,
    trigger_mode: Optional[str] = None,
) -> List[Dict[str, Any]]:
    wfs = get_workflow_service().list_workflows()
    q = str(query or "").strip().lower()
    mode_filter = str(trigger_mode or "").strip().lower()

    out: List[Dict[str, Any]] = []
    for wf in wfs:
        if enabled is not None and bool(wf.get("enabled", True)) != enabled:
            continue
        if mode_filter and str(wf.get("trigger_mode") or "").lower() != mode_filter:
            continue
        if q:
            hay = " ".join(
                [
                    str(wf.get("id") or ""),
                    str(wf.get("name") or ""),
                    str(wf.get("description") or ""),
                    str(wf.get("target_bot") or ""),
                    " ".join(str(t) for t in (wf.get("target_bots") or [])),
                ]
            ).lower()
            if q not in hay:
                continue
        clean = sanitize_workflow(wf)
        out.append(
            {
                "id": clean.get("id"),
                "name": clean.get("name"),
                "description": clean.get("description") or "",
                "category": clean.get("category"),
                "enabled": clean.get("enabled", True),
                "pinned": bool(clean.get("pinned", False)),
                "trigger_mode": clean.get("trigger_mode"),
                "schedule_time": clean.get("schedule_time"),
                "range_start": clean.get("range_start"),
                "range_end": clean.get("range_end"),
                "interval_minutes": clean.get("interval_minutes"),
                "shuffle_accounts": bool(clean.get("shuffle_accounts", False)),
                "max_accounts_per_run": max(0, min(500, int(clean.get("max_accounts_per_run") or 0))),
                "referral_mode": str(clean.get("referral_mode") or "off"),
                "referral_var": str(clean.get("referral_var") or "ref_link"),
                "auto_reschedule_cooldown": bool(clean.get("auto_reschedule_cooldown", False)),
                "snipe_enabled": bool(clean.get("snipe_enabled", False)),
                "snipe_time": str(clean.get("snipe_time") or ""),
                "target_bots": clean.get("target_bots") or ([clean["target_bot"]] if clean.get("target_bot") else []),
                "account_names": clean.get("account_names") or ["*"],
                "steps_count": len(clean.get("steps") or []),
                "is_running": bool(clean.get("is_running", False)),
                "next_run_at": clean.get("next_run_at"),
                "last_run": clean.get("last_run"),
                "updated_at": clean.get("updated_at"),
            }
        )
    return out


def op_get_workflow(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    clean = sanitize_workflow(wf)
    clean["live_status"] = _sanitize_run_status(get_workflow_service().get_run_status(wf_id))
    return clean


def op_get_workflow_run_status(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    st = _sanitize_run_status(get_workflow_service().get_run_status(wf_id))
    st["workflow_id"] = wf_id
    st["workflow_name"] = wf.get("name")
    return st


def op_get_workflow_history(identifier: str, limit: int = 10) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    safe_limit = max(1, min(int(limit or 10), 50))
    rows = get_workflow_service().get_history(wf_id, limit=safe_limit)
    sanitized_rows = []
    for r in rows:
        item = copy.deepcopy(r)
        if isinstance(item.get("logs"), list):
            item["logs"] = [redact_sensitive_text(str(x)) for x in item["logs"][-40:]]
        sanitized_rows.append(redact_agent_payload(item))
    return {
        "workflow_id": wf_id,
        "workflow_name": wf.get("name"),
        "history": sanitized_rows,
    }


def op_list_accounts() -> List[Dict[str, Any]]:
    from backend.services.telegram import get_telegram_service

    accounts = get_telegram_service().list_accounts()
    wfs = get_workflow_service().list_workflows()

    # Count bound workflows per account without leaking secrets
    bound_counts: Dict[str, int] = {}
    for wf in wfs:
        acc_list = wf.get("account_names") or ["*"]
        if "*" in acc_list:
            for a in accounts:
                aname = str(a.get("name") or "")
                bound_counts[aname] = bound_counts.get(aname, 0) + 1
        else:
            for a in accounts:
                aname = str(a.get("name") or "")
                tags = {f"@tag:{t}" for t in (a.get("tags") or [])}
                if aname in acc_list or bool(tags.intersection(acc_list)):
                    bound_counts[aname] = bound_counts.get(aname, 0) + 1

    safe_accounts: List[Dict[str, Any]] = []
    for a in accounts:
        aname = str(a.get("name") or "")
        safe_accounts.append(
            {
                "name": aname,
                "remark": a.get("remark") or "",
                "tags": list(a.get("tags") or []),
                "status": a.get("status") or "unknown",
                "status_message": redact_sensitive_text(str(a.get("status_message") or "")),
                "needs_relogin": bool(a.get("needs_relogin", False)),
                "has_proxy": bool(str(a.get("proxy") or "").strip()),
                "spambot_status": a.get("spambot_status"),
                "consecutive_failures": int(a.get("consecutive_failures") or 0),
                "is_quarantined": bool(a.get("is_quarantined", False)),
                "quarantined_until": a.get("quarantined_until"),
                "quarantine_reason": redact_sensitive_text(str(a.get("quarantine_reason") or "")),
                "bound_workflows": bound_counts.get(aname, 0),
                "status_checked_at": a.get("status_checked_at"),
            }
        )
    return safe_accounts


def op_get_recent_logs(
    *,
    limit: int = 30,
    account_name: Optional[str] = None,
    success: Optional[bool] = None,
    date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 30), 200))
    rows = get_workflow_service().get_unified_history_logs(
        account_name=account_name or None,
        date=date or None,
        limit=safe_limit * 2 if success is not None else safe_limit,
        include_flow_logs=False,
    )
    out: List[Dict[str, Any]] = []
    for r in rows:
        ok = bool(r.get("success", False))
        if success is not None and ok != success:
            continue
        out.append(
            {
                "account_name": r.get("account_name") or "",
                "task_name": r.get("task_name") or "",
                "success": ok,
                "summary": redact_sensitive_text(str(r.get("summary") or r.get("message") or "")),
                "bot_message": redact_sensitive_text(str(r.get("bot_message") or "")),
                "created_at": r.get("time") or "",
            }
        )
        if len(out) >= safe_limit:
            break
    return out


def op_get_points_ledger(
    *,
    account_name: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 50), 200))
    rows = get_workflow_service().get_extracted_ledger(
        account_name=account_name or None,
        limit=safe_limit,
    )
    return redact_agent_payload(rows)


async def op_run_workflow(
    identifier: str,
    account_names: Optional[List[str]] = None,
) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    res = await get_workflow_service().start_workflow_run(
        wf_id,
        account_names=account_names or None,
    )
    return {
        "ok": True,
        "workflow_id": wf_id,
        "workflow_name": wf.get("name"),
        "run": _sanitize_run_status(res),
    }


async def op_stop_workflow(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    res = await get_workflow_service().stop_workflow_run(wf_id)
    return {
        "ok": True,
        "workflow_id": wf_id,
        "workflow_name": wf.get("name"),
        "run": _sanitize_run_status(res),
    }


async def op_retry_failed_accounts(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    res = await get_workflow_service().retry_failed_accounts(wf_id)
    return {
        "ok": True,
        "workflow_id": wf_id,
        "workflow_name": wf.get("name"),
        "run": _sanitize_run_status(res),
    }


async def op_toggle_workflow(identifier: str, enabled: bool) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    updated = get_workflow_service().update_workflow(wf_id, enabled=bool(enabled))
    if not updated:
        raise LookupError(f"未找到工作流：{identifier}")
    await _sync_all_runtime()
    return {
        "ok": True,
        "workflow_id": wf_id,
        "workflow_name": updated.get("name"),
        "enabled": bool(updated.get("enabled", True)),
        "next_run_at": updated.get("next_run_at"),
    }


def op_diagnose_workflow(
    identifier: str,
    *,
    include_dry_run: bool = False,
    sample_reply: str = "",
) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    svc = get_workflow_service()
    health = svc.validate_workflow_health(wf_id)
    diagnosis = svc.diagnose_workflow_failures(wf_id)
    result: Dict[str, Any] = {
        "workflow_id": wf_id,
        "workflow_name": wf.get("name"),
        "health": health,
        "diagnosis": diagnosis,
    }
    if include_dry_run:
        result["dry_run"] = svc.simulate_workflow_dry_run(
            wf_id,
            sample_reply=sample_reply,
        )
    return redact_agent_payload(result)


def op_validate_workflow(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    health = get_workflow_service().validate_workflow_health(wf_id)
    return redact_agent_payload(
        {
            "workflow_id": wf_id,
            "workflow_name": wf.get("name"),
            "ok": bool((health or {}).get("ok", False)),
            "checks": (health or {}).get("checks") or [],
        }
    )


def op_dry_run_workflow(
    identifier: str,
    *,
    sample_reply: str = "",
    account_name: str = "",
) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    sim = get_workflow_service().simulate_workflow_dry_run(
        wf_id,
        sample_reply=sample_reply,
        account_name=account_name,
    )
    return redact_agent_payload(
        {
            "workflow_id": wf_id,
            "workflow_name": wf.get("name"),
            "dry_run": sim,
        }
    )


async def op_create_workflow(payload: Dict[str, Any]) -> Dict[str, Any]:
    _validate_workflow_mutation_bounds(payload, is_create=True)
    svc = get_workflow_service()
    created = svc.create_workflow(
        name=str(payload.get("name") or "").strip(),
        description=str(payload.get("description") or ""),
        category=payload.get("category"),
        account_names=payload.get("account_names") or ["*"],
        account_interval=str(payload.get("account_interval") or "2-5"),
        shuffle_accounts=bool(payload.get("shuffle_accounts", False)),
        max_accounts_per_run=max(0, min(500, int(payload.get("max_accounts_per_run") or 0))),
        referral_mode=str(payload.get("referral_mode") or "off"),
        referral_var=str(payload.get("referral_var") or "ref_link"),
        auto_reschedule_cooldown=bool(payload.get("auto_reschedule_cooldown", False)),
        snipe_enabled=bool(payload.get("snipe_enabled", False)),
        snipe_time=str(payload.get("snipe_time") or ""),
        target_bot=str(payload.get("target_bot") or ""),
        target_bots=payload.get("target_bots"),
        target_interval=str(payload.get("target_interval") or "2-5"),
        continue_on_target_error=bool(payload.get("continue_on_target_error", True)),
        auto_start_target=bool(payload.get("auto_start_target", False)),
        steps=payload.get("steps") or [],
        edges=payload.get("edges"),
        trigger_mode=str(payload.get("trigger_mode") or "range"),
        schedule_time=str(payload.get("schedule_time") or "08:00"),
        daily_times=payload.get("daily_times"),
        range_start=str(payload.get("range_start") or "08:00"),
        range_end=str(payload.get("range_end") or "09:30"),
        interval_minutes=int(payload.get("interval_minutes") or 60),
        quiet_hours=str(payload.get("quiet_hours") or ""),
        schedule_days=payload.get("schedule_days") or [],
        retry_failed_after_minutes=int(payload.get("retry_failed_after_minutes") or 0),
        max_consecutive_failures=int(payload.get("max_consecutive_failures") or 0),
        webhook_enabled=bool(payload.get("webhook_enabled", False)),
        monitor_config=payload.get("monitor_config"),
        enabled=bool(payload.get("enabled", True)),
        pinned=bool(payload.get("pinned", False)),
    )
    await _sync_all_runtime()
    return sanitize_workflow(created)


async def op_update_workflow(identifier: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    _validate_workflow_mutation_bounds(payload, is_create=False)
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    allowed_fields = {
        "name",
        "description",
        "category",
        "account_names",
        "account_interval",
        "shuffle_accounts",
        "max_accounts_per_run",
        "referral_mode",
        "referral_var",
        "auto_reschedule_cooldown",
        "snipe_enabled",
        "snipe_time",
        "target_bot",
        "target_bots",
        "target_interval",
        "continue_on_target_error",
        "auto_start_target",
        "steps",
        "edges",
        "trigger_mode",
        "schedule_time",
        "daily_times",
        "range_start",
        "range_end",
        "interval_minutes",
        "quiet_hours",
        "schedule_days",
        "retry_failed_after_minutes",
        "max_consecutive_failures",
        "webhook_enabled",
        "monitor_config",
        "enabled",
        "pinned",
    }
    updates = {k: v for k, v in payload.items() if k in allowed_fields and v is not None}
    if not updates:
        raise ValueError("未提供可更新的有效字段")
    updated = get_workflow_service().update_workflow(wf_id, **updates)
    if not updated:
        raise LookupError(f"未找到工作流：{identifier}")
    await _sync_all_runtime()
    return sanitize_workflow(updated)


async def op_delete_workflow(identifier: str) -> Dict[str, Any]:
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    deleted = get_workflow_service().delete_workflow(wf_id)
    if not deleted:
        raise LookupError(f"未找到工作流：{identifier}")
    await _sync_all_runtime()
    return {"ok": True, "workflow_id": wf_id, "workflow_name": wf.get("name")}


def op_list_loot_items(
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    account_name: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    from backend.core.database import get_session_local
    from backend.services.loot_vault import list_loot_items

    safe_limit = max(1, min(int(limit or 50), 200))
    db = get_session_local()()
    try:
        res = list_loot_items(
            db,
            status=status or None,
            category=category or None,
            account_name=account_name or None,
            q=q or None,
            limit=safe_limit,
        )
        return redact_agent_payload(res)
    finally:
        db.close()


def op_list_ephemeral_joins(
    *,
    status: Optional[str] = None,
    account_name: Optional[str] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    from backend.core.database import get_session_local
    from backend.services.ephemeral_joins import list_ephemeral_joins

    safe_limit = max(1, min(int(limit or 100), 200))
    db = get_session_local()()
    try:
        res = list_ephemeral_joins(
            db,
            status=status or None,
            account_name=account_name or None,
            limit=safe_limit,
        )
        return redact_agent_payload(res)
    finally:
        db.close()


async def op_cleanup_ephemeral_joins(*, account_name: Optional[str] = None) -> Dict[str, Any]:
    from backend.services.ephemeral_joins import cleanup_due_ephemeral_joins

    res = await cleanup_due_ephemeral_joins(account_name=account_name or None)
    return redact_agent_payload(res)


def op_list_proxy_pool() -> Dict[str, Any]:
    from backend.core.database import get_session_local
    from backend.services.proxy_pool import list_proxy_nodes

    db = get_session_local()()
    try:
        return redact_agent_payload(list_proxy_nodes(db))
    finally:
        db.close()


async def op_check_proxy_pool() -> Dict[str, Any]:
    from backend.services.proxy_pool import check_all_proxies

    return redact_agent_payload(await check_all_proxies())


def op_list_alpha_drops(
    *,
    status: Optional[str] = None,
    min_score: int = 0,
    limit: int = 50,
) -> Dict[str, Any]:
    from backend.core.database import get_session_local
    from backend.services.alpha_radar import list_alpha_drops

    safe_limit = max(1, min(int(limit or 50), 200))
    safe_min = max(0, min(int(min_score or 0), 10))
    db = get_session_local()()
    try:
        items = list_alpha_drops(db, status=status or None, min_score=safe_min, limit=safe_limit)
        return {"items": redact_agent_payload(items)}
    finally:
        db.close()


async def op_propose_workflow_heal(identifier: str) -> Dict[str, Any]:
    from backend.services.workflow_modules.self_heal import generate_heal_proposal

    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    res = await generate_heal_proposal(get_workflow_service(), wf_id)
    return redact_agent_payload(res)


async def op_apply_workflow_heal(identifier: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    import asyncio

    from backend.services.workflow_modules.self_heal import apply_heal_proposal

    if not isinstance(steps, list) or not steps:
        raise ValueError("参数 `steps` 必须为非空步骤数组")
    wf = resolve_workflow(identifier)
    wf_id = str(wf["id"])
    updated = await asyncio.to_thread(apply_heal_proposal, get_workflow_service(), wf_id, steps)
    await _sync_all_runtime()
    return sanitize_workflow(updated)


async def op_trigger_daily_catchup() -> Dict[str, Any]:
    from backend.services.workflow_modules.catchup import run_daily_catchup_sweep

    res = await run_daily_catchup_sweep(get_workflow_service())
    return redact_agent_payload(res)


def op_batch_unquarantine_accounts(account_names: Optional[List[str]] = None) -> Dict[str, Any]:
    from backend.services.telegram import get_telegram_service
    from backend.utils.names import validate_storage_name
    from backend.utils.tg_session import (
        clear_account_quarantine,
        is_account_quarantined,
        list_account_names,
    )

    released: List[str] = []
    if account_names:
        seen: set[str] = set()
        for raw in account_names:
            name = validate_storage_name(str(raw or "").strip(), field_name="account_name")
            if name in seen:
                continue
            seen.add(name)
            clear_account_quarantine(name)
            released.append(name)
    else:
        for name in list_account_names():
            quarantined, _, _ = is_account_quarantined(name)
            if quarantined:
                clear_account_quarantine(name)
                released.append(name)
    if released:
        try:
            get_telegram_service().list_accounts(force_refresh=True)
        except Exception:
            pass
    return {"released": len(released), "accounts": released}


def op_batch_update_account_tags(
    account_names: List[str],
    tags: List[str],
    *,
    mode: str = "add",
) -> Dict[str, Any]:
    from backend.services.telegram import get_telegram_service
    from backend.utils.names import validate_storage_name
    from backend.utils.tg_session import (
        get_account_profile,
        normalize_account_tags,
        set_account_profile,
    )

    clean_mode = str(mode or "add").strip().lower()
    if clean_mode not in ("add", "set", "remove"):
        raise ValueError("参数 `mode` 仅支持 add | set | remove")
    if not account_names:
        raise ValueError("参数 `account_names` 不能为空")

    incoming = normalize_account_tags(tags)
    tg_svc = get_telegram_service()
    existing_names = {a.get("name") for a in tg_svc.list_accounts(force_refresh=True)}
    updated = 0
    for raw in account_names:
        acc_name = validate_storage_name(str(raw or "").strip(), field_name="account_name")
        if acc_name not in existing_names:
            continue
        cur = get_account_profile(acc_name).get("tags") or []
        if clean_mode == "set":
            next_tags = incoming
        elif clean_mode == "remove":
            rem_low = {t.lower() for t in incoming}
            next_tags = [t for t in cur if t.lower() not in rem_low]
        else:
            next_tags = normalize_account_tags([*cur, *incoming])
        set_account_profile(acc_name, tags=next_tags)
        updated += 1
    tg_svc.list_accounts(force_refresh=True)
    return {"ok": True, "updated": updated}


async def op_trigger_account_warmup() -> Dict[str, Any]:
    from backend.services.warmup import run_account_warmup_sweep

    res = await run_account_warmup_sweep()
    return redact_agent_payload(res)
