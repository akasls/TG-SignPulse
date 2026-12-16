"""Indexed SQLite persistence layer for workflow execution history (low-RAM pagination & pruning)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger("backend.workflows.history_index")


def index_workflow_run_entry(workflow_id: str, workflow_name: str, entry: Dict[str, Any]) -> int:
    """Best-effort indexed insert of per-account workflow run rows into SQLite."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory
        from backend.utils.time import utc_now_naive

        session_factory = get_session_local()
    except Exception:
        return 0

    run_id = str(entry.get("run_id") or "")[:32]
    state = str(entry.get("state") or "finished")[:32]
    account_results = entry.get("account_results") or []
    rows_written = 0

    try:
        with session_factory() as db:
            if account_results:
                for item in account_results:
                    if not isinstance(item, dict):
                        continue
                    rec = WorkflowRunHistory(
                        run_id=run_id,
                        workflow_id=workflow_id[:64],
                        workflow_name=str(workflow_name or workflow_id)[:128],
                        account_name=str(item.get("account_name") or "")[:128],
                        state=state,
                        success=(item.get("status") == "success"),
                        extracted=str(item.get("extracted") or "")[:1000] or None,
                        error_message=str(item.get("error") or "")[:1000] or None,
                        created_at=utc_now_naive(),
                    )
                    db.add(rec)
                    rows_written += 1
            else:
                rec = WorkflowRunHistory(
                    run_id=run_id,
                    workflow_id=workflow_id[:64],
                    workflow_name=str(workflow_name or workflow_id)[:128],
                    account_name="*",
                    state=state,
                    success=bool(entry.get("success", False)),
                    extracted=None,
                    error_message=None,
                    created_at=utc_now_naive(),
                )
                db.add(rec)
                rows_written = 1
            db.commit()
    except Exception as exc:
        logger.debug("SQLite workflow history index skipped: %s", exc)
        return 0
    return rows_written


def query_indexed_workflow_history(
    *,
    workflow_id: Optional[str] = None,
    account_name: Optional[str] = None,
    date: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Fast indexed pagination query over workflow_run_history."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return []

    try:
        with session_factory() as db:
            q = db.query(WorkflowRunHistory)
            if workflow_id:
                q = q.filter(WorkflowRunHistory.workflow_id == workflow_id)
            if account_name:
                q = q.filter(WorkflowRunHistory.account_name == account_name)
            if date:
                try:
                    day_start = datetime.strptime(str(date).strip()[:10], "%Y-%m-%d")
                    day_end = day_start + timedelta(days=1)
                    q = q.filter(
                        WorkflowRunHistory.created_at >= day_start,
                        WorkflowRunHistory.created_at < day_end,
                    )
                except ValueError:
                    pass
            rows = (
                q.order_by(WorkflowRunHistory.created_at.desc(), WorkflowRunHistory.id.desc())
                .offset(max(0, int(offset)))
                .limit(max(1, min(int(limit), 1000)))
                .all()
            )
            return [
                {
                    "id": r.id,
                    "run_id": r.run_id,
                    "workflow_id": r.workflow_id,
                    "workflow_name": r.workflow_name,
                    "account_name": r.account_name,
                    "state": r.state,
                    "success": bool(r.success),
                    "extracted": r.extracted or "",
                    "error": r.error_message or "",
                    "created_at": r.created_at.isoformat() if r.created_at else "",
                }
                for r in rows
            ]
    except Exception as exc:
        logger.debug("SQLite workflow history query skipped: %s", exc)
        return []


def prune_indexed_workflow_history(retention_days: int = 7) -> int:
    """Delete indexed workflow_run_history rows older than retention_days."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return 0

    from backend.utils.time import utc_now_naive

    cutoff = utc_now_naive() - timedelta(days=max(1, int(retention_days or 7)))
    try:
        with session_factory() as db:
            deleted = (
                db.query(WorkflowRunHistory)
                .filter(WorkflowRunHistory.created_at < cutoff)
                .delete(synchronize_session=False)
            )
            db.commit()
            return int(deleted or 0)
    except Exception as exc:
        logger.debug("SQLite workflow history prune skipped: %s", exc)
        return 0


def delete_indexed_workflow_history(workflow_id: str) -> int:
    """Delete all indexed workflow_run_history rows belonging to a deleted workflow."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return 0

    try:
        with session_factory() as db:
            deleted = (
                db.query(WorkflowRunHistory)
                .filter(WorkflowRunHistory.workflow_id == str(workflow_id or "")[:64])
                .delete(synchronize_session=False)
            )
            db.commit()
            return int(deleted or 0)
    except Exception as exc:
        logger.debug("SQLite workflow history delete skipped: %s", exc)
        return 0
