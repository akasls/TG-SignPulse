from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache
import csv
import io
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.models.login_log import LoginLog
from backend.models.user import User
from backend.services.sign_tasks import get_sign_task_service
from backend.utils.task_logs import extract_last_target_message

router = APIRouter()


class LoginLogItem(BaseModel):
    id: int
    username: str
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    detail: Optional[str] = None
    success: bool
    created_at: str


class TaskHistoryLogItem(BaseModel):
    id: int
    account_name: str
    task_name: str
    message: str
    summary: Optional[str] = None
    bot_message: Optional[str] = None
    success: bool
    created_at: str
    flow_line_count: int = 0


class TaskHistoryLogDetailItem(TaskHistoryLogItem):
    flow_logs: list[str] = []
    flow_truncated: bool = False
    last_target_message: Optional[str] = None


class ClearLogsResponse(BaseModel):
    success: bool
    cleared: int
    message: str


class DeleteLogResponse(BaseModel):
    success: bool
    message: str


class DailyLogStatItem(BaseModel):
    date: str
    label: str
    success: int
    failed: int
    total: int


class LedgerPointItem(BaseModel):
    date: str
    raw: str
    num: Optional[float] = None


class PointsLedgerItem(BaseModel):
    account_name: str
    workflow_id: str
    workflow_name: str
    latest_raw: str = ""
    latest_num: Optional[float] = None
    unit: str = ""
    previous_num: Optional[float] = None
    delta: Optional[float] = None
    success_runs: int = 0
    total_runs: int = 0
    streak_days: int = 0
    last_updated: str = ""
    success_rate: float = 0.0
    consecutive_failures: int = 0
    avg_daily_delta: Optional[float] = None
    days_since_last_success: Optional[int] = None
    health_status: str = "healthy"
    workflow_enabled: bool = True
    recent_points: list[LedgerPointItem] = []


def _csv_safe_cell(val: object) -> str:
    text = str(val if val is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _normalize_date_filter(date: Optional[str]) -> Optional[datetime]:
    if not date:
        return None
    try:
        return datetime.strptime(str(date).strip(), "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="INVALID_DATE_FILTER",
        ) from exc


@router.get("/login", response_model=list[LoginLogItem])
def get_login_logs(
    limit: int = 100,
    offset: int = 0,
    date: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user

    if limit < 1:
        limit = 1
    if limit > 500:
        limit = 500
    if offset < 0:
        offset = 0

    filter_date = _normalize_date_filter(date)
    query = db.query(LoginLog)
    if filter_date is not None:
        next_day = filter_date + timedelta(days=1)
        query = query.filter(
            LoginLog.created_at >= filter_date,
            LoginLog.created_at < next_day,
        )

    rows = query.order_by(LoginLog.created_at.desc()).offset(offset).limit(limit).all()
    return [
        LoginLogItem(
            id=row.id,
            username=row.username,
            ip_address=row.ip_address,
            user_agent=row.user_agent,
            detail=row.detail,
            success=bool(row.success),
            created_at=row.created_at.isoformat(),
        )
        for row in rows
    ]


@router.post("/login/clear", response_model=ClearLogsResponse)
def clear_login_logs(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user

    cleared = db.query(LoginLog).delete()
    db.commit()
    return ClearLogsResponse(success=True, cleared=cleared, message="Login logs cleared")


@router.delete("/login/{log_id}", response_model=DeleteLogResponse)
def delete_login_log(
    log_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    del current_user

    row = db.query(LoginLog).filter(LoginLog.id == log_id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LOGIN_LOG_NOT_FOUND")

    db.delete(row)
    db.commit()
    return DeleteLogResponse(success=True, message="Login log deleted")


@router.get("/tasks", response_model=list[TaskHistoryLogItem])
def get_task_logs(
    limit: int = 100,
    offset: int = 0,
    account_name: Optional[str] = None,
    date: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    del current_user
    _normalize_date_filter(date)

    if limit < 1:
        limit = 1
    if limit > 500:
        limit = 500
    if offset < 0:
        offset = 0
    if offset >= 1000:
        return []

    fetch_limit = min(offset + limit, 1000)
    history = get_sign_task_service().get_filtered_history_logs(
        account_name=account_name,
        date=date,
        limit=fetch_limit,
    )
    try:
        from backend.services.workflows import get_workflow_service

        wf_history = get_workflow_service().get_unified_history_logs(
            account_name=account_name,
            date=date,
            limit=fetch_limit,
            include_flow_logs=False,
        )
        history = sorted(
            [*history, *wf_history],
            key=lambda item: str(item.get("time") or ""),
            reverse=True,
        )
    except Exception:
        pass

    page_slice = history[offset : offset + limit]

    return [
        TaskHistoryLogItem(
            id=offset + index + 1,
            account_name=str(item.get("account_name") or ""),
            task_name=str(item.get("task_name") or "Unknown Task"),
            message=str(item.get("message") or ""),
            summary=(
                f"Task: {str(item.get('task_name') or 'Unknown Task')} "
                f"{'success' if bool(item.get('success')) else 'failed'}"
            ),
            bot_message=str(item.get("last_target_message") or "").strip()
            or extract_last_target_message(item.get("flow_logs")),
            success=bool(item.get("success", False)),
            created_at=str(item.get("time") or ""),
            flow_line_count=int(item.get("flow_line_count") or 0),
        )
        for index, item in enumerate(page_slice)
    ]


@router.get("/tasks/export")
def export_task_logs_csv(
    limit: int = 500,
    account_name: Optional[str] = None,
    date: Optional[str] = None,
    task_name: Optional[str] = None,
    status_filter: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    """Export filtered task execution logs as Excel-compatible UTF-8 BOM CSV."""
    safe_limit = max(1, min(int(limit or 500), 500))
    fetch_limit = 500 if (task_name or status_filter) else safe_limit
    items = get_task_logs(
        limit=fetch_limit,
        account_name=account_name,
        date=date,
        current_user=current_user,
    )
    if task_name:
        needle = task_name.strip().lower()
        items = [it for it in items if needle in it.task_name.lower()]
    if status_filter == "success":
        items = [it for it in items if it.success]
    elif status_filter == "error":
        items = [it for it in items if not it.success]
    items = items[:safe_limit]

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["时间", "账号", "任务名称", "结果", "执行摘要", "目标回复"])
    for it in items:
        writer.writerow(
            [
                _csv_safe_cell(it.created_at),
                _csv_safe_cell(it.account_name),
                _csv_safe_cell(it.task_name),
                "成功" if it.success else "失败",
                _csv_safe_cell(it.message or it.summary or ""),
                _csv_safe_cell(it.bot_message or ""),
            ]
        )

    filename = f"tg-signpulse-task-logs-{datetime.now().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/tasks/item", response_model=TaskHistoryLogDetailItem)
def get_task_log_detail(
    account_name: str,
    task_name: str,
    created_at: str,
    current_user: User = Depends(get_current_user),
):
    del current_user

    detail = get_sign_task_service().get_history_log_detail(
        account_name=account_name,
        task_name=task_name,
        created_at=created_at,
    )
    if detail is None:
        try:
            from backend.services.workflows import get_workflow_service

            detail = get_workflow_service().get_unified_history_log_detail(
                account_name=account_name,
                task_name=task_name,
                created_at=created_at,
            )
        except Exception:
            detail = None
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="TASK_LOG_NOT_FOUND")

    return TaskHistoryLogDetailItem(
        id=1,
        account_name=str(detail.get("account_name") or ""),
        task_name=str(detail.get("task_name") or "Unknown Task"),
        message=str(detail.get("message") or ""),
        summary=(
            f"Task: {str(detail.get('task_name') or 'Unknown Task')} "
            f"{'success' if bool(detail.get('success')) else 'failed'}"
        ),
        bot_message=str(detail.get("last_target_message") or "").strip()
        or extract_last_target_message(detail.get("flow_logs")),
        success=bool(detail.get("success", False)),
        created_at=str(detail.get("time") or ""),
        flow_line_count=int(detail.get("flow_line_count") or 0),
        flow_logs=[str(line) for line in detail.get("flow_logs") or []],
        flow_truncated=bool(detail.get("flow_truncated", False)),
        last_target_message=str(detail.get("last_target_message") or "").strip() or None,
    )


@router.post("/tasks/clear", response_model=ClearLogsResponse)
def clear_task_logs(current_user: User = Depends(get_current_user)):
    del current_user

    result = get_sign_task_service().clear_all_history_logs()
    cleared = int(result.get("removed_entries", 0))
    try:
        from backend.services.workflows import get_workflow_service

        cleared += get_workflow_service().clear_all_history_logs()
    except Exception:
        pass
    return ClearLogsResponse(
        success=True,
        cleared=cleared,
        message="Task logs cleared",
    )


@router.delete("/tasks/item", response_model=DeleteLogResponse)
def delete_task_log(
    account_name: str,
    task_name: str,
    created_at: str,
    current_user: User = Depends(get_current_user),
):
    del current_user

    deleted = get_sign_task_service().delete_history_log(
        account_name=account_name,
        task_name=task_name,
        created_at=created_at,
    )
    if not deleted:
        try:
            from backend.services.workflows import get_workflow_service

            deleted = get_workflow_service().delete_unified_history_log(
                account_name=account_name,
                task_name=task_name,
                created_at=created_at,
            )
        except Exception:
            deleted = False
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="TASK_LOG_NOT_FOUND")

    return DeleteLogResponse(success=True, message="Task log deleted")


@lru_cache(maxsize=8)
def _cached_zoneinfo(tz_name: str):
    from zoneinfo import ZoneInfo

    return ZoneInfo(tz_name)


@router.get("/stats/daily", response_model=list[DailyLogStatItem])
def get_daily_task_stats(
    days: int = 7,
    current_user: User = Depends(get_current_user),
):
    """Aggregate real daily success/failure counts across SignTasks and Workflows."""
    del current_user
    safe_days = max(3, min(int(days or 7), 30))
    try:
        from backend.core.config import get_settings

        app_tz = _cached_zoneinfo(get_settings().timezone)
        today = datetime.now(app_tz).date()
    except Exception:
        app_tz = None
        today = datetime.now().date()
    buckets: dict[str, dict[str, int]] = {}
    ordered_dates: list[str] = []
    for offset in range(safe_days - 1, -1, -1):
        d = today - timedelta(days=offset)
        key = d.strftime("%Y-%m-%d")
        ordered_dates.append(key)
        buckets[key] = {"success": 0, "failed": 0}

    all_entries: list[dict] = []
    try:
        all_entries.extend(
            get_sign_task_service().get_filtered_history_logs(limit=1000) or []
        )
    except Exception:
        pass
    try:
        from backend.services.workflows import get_workflow_service

        all_entries.extend(
            get_workflow_service().get_unified_history_logs(limit=1000, include_flow_logs=False) or []
        )
    except Exception:
        pass

    for item in all_entries:
        raw_t = str(item.get("time") or "").strip()
        if not raw_t:
            continue
        day_key = ""
        try:
            parsed = datetime.fromisoformat(raw_t.replace("Z", "+00:00"))
            if parsed.tzinfo is not None and app_tz is not None:
                day_key = parsed.astimezone(app_tz).strftime("%Y-%m-%d")
            elif parsed.tzinfo is not None:
                day_key = parsed.astimezone().strftime("%Y-%m-%d")
            else:
                day_key = parsed.strftime("%Y-%m-%d")
        except Exception:
            day_key = raw_t[:10]
        if day_key in buckets:
            if bool(item.get("success", False)):
                buckets[day_key]["success"] += 1
            else:
                buckets[day_key]["failed"] += 1

    return [
        DailyLogStatItem(
            date=d_key,
            label=d_key[5:],
            success=buckets[d_key]["success"],
            failed=buckets[d_key]["failed"],
            total=buckets[d_key]["success"] + buckets[d_key]["failed"],
        )
        for d_key in ordered_dates
    ]


@router.get("/ledger", response_model=list[PointsLedgerItem])
def get_points_ledger(
    account_name: Optional[str] = None,
    limit: int = 200,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.services.workflows import get_workflow_service

    safe_limit = max(1, min(int(limit or 200), 500))
    rows = get_workflow_service().get_extracted_ledger(
        account_name=account_name,
        limit=safe_limit,
    )
    return [PointsLedgerItem(**r) for r in rows]


@router.get("/ledger/export")
def export_points_ledger_csv(
    account_name: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.services.workflows import get_workflow_service

    rows = get_workflow_service().get_extracted_ledger(
        account_name=account_name,
        limit=500,
    )
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel compatibility
    writer = csv.writer(buf)
    writer.writerow(["账号", "任务名称", "最新提取值", "较上次变化", "连签天数", "成功次数", "总次数", "最近更新时间"])
    for r in rows:
        delta_str = ""
        if r.get("delta") is not None:
            d_val = r["delta"]
            delta_str = f"+{d_val:g}" if d_val > 0 else f"{d_val:g}"
        writer.writerow(
            [
                _csv_safe_cell(r.get("account_name")),
                _csv_safe_cell(r.get("workflow_name")),
                _csv_safe_cell(r.get("latest_raw") or "-"),
                _csv_safe_cell(delta_str or "-"),
                r.get("streak_days", 0),
                r.get("success_runs", 0),
                r.get("total_runs", 0),
                _csv_safe_cell(r.get("last_updated")),
            ]
        )

    filename = f"tg-signpulse-ledger-{datetime.now().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
