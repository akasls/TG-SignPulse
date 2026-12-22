"""Indexed SQLite persistence layer for workflow execution history (low-RAM pagination & pruning)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("backend.workflows.history_index")


def _parse_entry_utc_naive(raw_ts: Any) -> datetime:
    from backend.utils.time import utc_now_naive

    s = str(raw_ts or "").strip()
    if s:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                from datetime import timezone

                return dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        except ValueError:
            pass
    return utc_now_naive()


def index_workflow_run_entry(workflow_id: str, workflow_name: str, entry: Dict[str, Any]) -> int:
    """Best-effort indexed insert of per-account workflow run rows into SQLite."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return 0

    run_id = str(entry.get("run_id") or "")[:32]
    state = str(entry.get("state") or "finished")[:32]
    entry_ts = entry.get("finished_at") or entry.get("started_at")
    account_results = entry.get("account_results") or []
    rows_written = 0

    try:
        with session_factory() as db:
            if account_results:
                for item in account_results:
                    if not isinstance(item, dict):
                        continue
                    item_ts = _parse_entry_utc_naive(item.get("finished_at") or entry_ts)
                    rec = WorkflowRunHistory(
                        run_id=run_id,
                        workflow_id=workflow_id[:64],
                        workflow_name=str(workflow_name or workflow_id)[:128],
                        account_name=str(item.get("account_name") or "")[:128],
                        state=state,
                        success=(item.get("status") == "success"),
                        extracted=str(item.get("extracted") or "")[:1000] or None,
                        error_message=str(item.get("error") or "")[:1000] or None,
                        created_at=item_ts,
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
                    created_at=_parse_entry_utc_naive(entry_ts),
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
                    "created_at": f"{r.created_at.isoformat()}+00:00" if r.created_at else "",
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


def clear_all_indexed_workflow_history() -> int:
    """Delete ALL rows from workflow_run_history when user clears all task logs."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return 0

    try:
        with session_factory() as db:
            deleted = db.query(WorkflowRunHistory).delete(synchronize_session=False)
            db.commit()
            return int(deleted or 0)
    except Exception as exc:
        logger.debug("SQLite workflow history clear_all skipped: %s", exc)
        return 0


def delete_indexed_workflow_history_entry(
    *,
    account_name: str,
    workflow_name: str,
    created_at: str,
) -> int:
    """Delete matching single entry from workflow_run_history."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception:
        return 0

    target_dt = _parse_entry_utc_naive(created_at)
    lo = target_dt - timedelta(seconds=2)
    hi = target_dt + timedelta(seconds=2)
    try:
        with session_factory() as db:
            q = db.query(WorkflowRunHistory).filter(
                WorkflowRunHistory.account_name == str(account_name or "")[:128],
                WorkflowRunHistory.workflow_name == str(workflow_name or "")[:128],
                WorkflowRunHistory.created_at >= lo,
                WorkflowRunHistory.created_at <= hi,
            )
            deleted = q.delete(synchronize_session=False)
            db.commit()
            return int(deleted or 0)
    except Exception as exc:
        logger.debug("SQLite workflow history single delete skipped: %s", exc)
        return 0


def rebuild_workflow_history_index(
    history_dir: Path,
    name_map: Optional[Dict[str, str]] = None,
) -> int:
    """Clear and rebuild workflow_run_history from on-disk history/*.json in one transaction."""
    try:
        from backend.core.database import get_session_local
        from backend.models.workflow_history import WorkflowRunHistory

        session_factory = get_session_local()
    except Exception as exc:
        logger.warning("SQLite workflow history rebuild skipped (DB unavailable): %s", exc)
        return 0

    names = name_map or {}
    rows_written = 0
    try:
        with session_factory() as db:
            db.query(WorkflowRunHistory).delete(synchronize_session=False)
            if history_dir.exists() and history_dir.is_dir():
                for path in sorted(history_dir.glob("*.json")):
                    wf_id = path.stem[:64]
                    wf_name = str(names.get(wf_id) or wf_id)[:128]
                    try:
                        entries = json.loads(path.read_text(encoding="utf-8"))
                    except Exception as exc:
                        logger.debug("Skipping unreadable workflow history file %s: %s", path.name, exc)
                        continue
                    if not isinstance(entries, list):
                        continue
                    for entry in entries:
                        if not isinstance(entry, dict):
                            continue
                        run_id = str(entry.get("run_id") or "")[:32]
                        state = str(entry.get("state") or "finished")[:32]
                        entry_ts = entry.get("finished_at") or entry.get("started_at")
                        account_results = entry.get("account_results") or []
                        if account_results:
                            for item in account_results:
                                if not isinstance(item, dict):
                                    continue
                                item_ts = _parse_entry_utc_naive(item.get("finished_at") or entry_ts)
                                db.add(
                                    WorkflowRunHistory(
                                        run_id=run_id,
                                        workflow_id=wf_id,
                                        workflow_name=wf_name,
                                        account_name=str(item.get("account_name") or "")[:128],
                                        state=state,
                                        success=(item.get("status") == "success"),
                                        extracted=str(item.get("extracted") or "")[:1000] or None,
                                        error_message=str(item.get("error") or "")[:1000] or None,
                                        created_at=item_ts,
                                    )
                                )
                                rows_written += 1
                        else:
                            db.add(
                                WorkflowRunHistory(
                                    run_id=run_id,
                                    workflow_id=wf_id,
                                    workflow_name=wf_name,
                                    account_name="*",
                                    state=state,
                                    success=bool(entry.get("success", False)),
                                    extracted=None,
                                    error_message=None,
                                    created_at=_parse_entry_utc_naive(entry_ts),
                                )
                            )
                            rows_written += 1
            db.commit()
    except Exception as exc:
        logger.warning("SQLite workflow history index rebuild failed: %s", exc)
        return 0
    return rows_written
