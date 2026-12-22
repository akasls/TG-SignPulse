"""Daily missed check-in auto-catchup scanner and runner."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from backend.core.config import get_settings

logger = logging.getLogger("backend.workflows.catchup")


def _app_tz() -> ZoneInfo:
    tz_name = str(get_settings().timezone or "Asia/Shanghai").strip() or "Asia/Shanghai"
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo("UTC")


def _parse_hhmm(raw: str) -> Optional[tuple[int, int]]:
    text = str(raw or "").strip()
    parts = text.split(":")
    if len(parts) < 2:
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except (TypeError, ValueError):
        return None
    return None


def _iso_to_local_date(raw_ts: Any, tz: ZoneInfo) -> Optional[str]:
    text = str(raw_ts or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz).strftime("%Y-%m-%d")
    except ValueError:
        return text[:10] if len(text) >= 10 else None


def find_missed_scheduled_workflows(
    wf_service: Any,
    *,
    now_dt: Optional[datetime] = None,
    grace_minutes: int = 5,
) -> List[Dict[str, Any]]:
    """Return enabled daily/range workflows with accounts that have not succeeded today."""
    tz = _app_tz()
    if now_dt is None:
        now_local = datetime.now(tz)
    elif now_dt.tzinfo is None:
        now_local = now_dt.replace(tzinfo=tz)
    else:
        now_local = now_dt.astimezone(tz)

    today_str = now_local.strftime("%Y-%m-%d")
    today_weekday = now_local.weekday()
    cutoff_dt = now_local - timedelta(minutes=max(0, int(grace_minutes)))

    missed_list: List[Dict[str, Any]] = []
    for wf in wf_service.list_workflows():
        if not wf.get("enabled", True):
            continue
        mode = str(wf.get("trigger_mode") or "manual").strip().lower()
        if mode not in ("daily", "range"):
            continue

        sched_days = wf.get("schedule_days") or []
        if sched_days and today_weekday not in sched_days:
            continue

        # Only catch up workflows whose scheduled window should already have fired today
        if mode == "daily":
            daily_times = wf.get("daily_times") or []
            slot = str(daily_times[0] if daily_times else wf.get("schedule_time") or "08:00")
            parsed = _parse_hhmm(slot)
        else:
            slot = str(wf.get("range_end") or wf.get("range_start") or "09:00")
            parsed = _parse_hhmm(slot)
        if parsed is None:
            continue
        due_dt = now_local.replace(hour=parsed[0], minute=parsed[1], second=0, microsecond=0)
        if due_dt > cutoff_dt:
            continue

        wf_id = str(wf.get("id") or "").strip()
        if not wf_id:
            continue
        try:
            target_accounts = wf_service._resolve_execution_accounts(wf)
        except Exception:
            continue
        if not target_accounts:
            continue

        succeeded_today: set[str] = set()
        for entry in wf_service.get_history(wf_id, limit=20):
            if not isinstance(entry, dict):
                continue
            fallback_ts = entry.get("finished_at") or entry.get("started_at")
            for ar in entry.get("account_results") or []:
                if not isinstance(ar, dict):
                    continue
                if str(ar.get("status") or "") != "success":
                    continue
                acc_name = str(ar.get("account_name") or "").strip()
                if not acc_name:
                    continue
                ts = ar.get("finished_at") or ar.get("started_at") or fallback_ts
                if _iso_to_local_date(ts, tz) == today_str:
                    succeeded_today.add(acc_name)

        missed_accounts = [acc for acc in target_accounts if acc not in succeeded_today]
        if missed_accounts:
            missed_list.append(
                {
                    "workflow_id": wf_id,
                    "workflow_name": str(wf.get("name") or wf_id),
                    "missed_accounts": missed_accounts,
                }
            )
    return missed_list


async def run_daily_catchup_sweep(
    wf_service: Optional[Any] = None,
    *,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Scan missed daily/range workflows and trigger catch-up runs only for missed accounts."""
    if wf_service is None:
        from backend.services.workflows import get_workflow_service

        wf_service = get_workflow_service()

    candidates = find_missed_scheduled_workflows(wf_service, now_dt=now_dt)
    triggered: List[Dict[str, Any]] = []
    skipped_running: List[str] = []

    for item in candidates:
        wf_id = item["workflow_id"]
        if wf_service.is_workflow_running(wf_id):
            skipped_running.append(wf_id)
            continue
        try:
            await wf_service.start_workflow_run(
                wf_id,
                account_names=item["missed_accounts"],
                is_auto_retry=True,
            )
            triggered.append(item)
            logger.info(
                "Daily catch-up triggered workflow %s (%s) for missed accounts: %s",
                item["workflow_name"],
                wf_id,
                ", ".join(item["missed_accounts"]),
            )
        except Exception as exc:
            logger.warning("Daily catch-up failed for workflow %s: %s", wf_id, exc)

    return {
        "checked": len(candidates),
        "triggered": len(triggered),
        "skipped_running": skipped_running,
        "workflows": triggered,
    }
