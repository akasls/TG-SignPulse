"""Dynamic Bot cooldown parser and one-shot APScheduler rescheduler."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional

logger = logging.getLogger("backend.workflows.cooldown")

_MIN_COOLDOWN_SECONDS = 10
_MAX_COOLDOWN_SECONDS = 72 * 3600
_COOLDOWN_LOCK = Lock()
_COOLDOWN_STORE_CACHE: Optional[tuple[str, int, int, Dict[str, Dict[str, str]]]] = None

# Trigger phrases ensuring we only parse cooldown texts, not random numbers/timestamps
_COOLDOWN_CONTEXT_RE = re.compile(
    r"(?:冷却|稍后|再来|重试|等待|下一次|下次|距离|倒计时|remaining|cooldown|wait|try again|come back|next claim|available in)",
    flags=re.I,
)
_CLOCK_RE = re.compile(r"\b(\d{1,2}):([0-5]\d):([0-5]\d)\b")
_ZH_DUR_RE = re.compile(
    r"(?:(\d+)\s*(?:天|日))?\s*(?:(\d+)\s*(?:小时|时|个?钟头))?\s*(?:(\d+)\s*(?:分钟|分))?\s*(?:(\d+)\s*秒)?"
)
_EN_DUR_RE = re.compile(
    r"(?:(\d+)\s*d(?:ays?)?)?\s*(?:(\d+)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\s*(?:(\d+)\s*s(?:ec(?:ond)?s?)?)?",
    flags=re.I,
)


def parse_cooldown_seconds(text: str, *, buffer_seconds: int = 15) -> Optional[int]:
    """Parse remaining cooldown duration from a Bot reply/error into bounded seconds."""
    raw = str(text or "").strip()
    if not raw or not _COOLDOWN_CONTEXT_RE.search(raw):
        return None

    total: Optional[int] = None

    m_clk = _CLOCK_RE.search(raw)
    if m_clk:
        h, m, s = int(m_clk.group(1)), int(m_clk.group(2)), int(m_clk.group(3))
        cand = h * 3600 + m * 60 + s
        if cand > 0:
            total = cand

    if total is None:
        for pat in (_ZH_DUR_RE, _EN_DUR_RE):
            best = 0
            for match in pat.finditer(raw):
                d_s, h_s, m_s, s_s = match.groups()
                if not any((d_s, h_s, m_s, s_s)):
                    continue
                cand = (
                    int(d_s or 0) * 86400
                    + int(h_s or 0) * 3600
                    + int(m_s or 0) * 60
                    + int(s_s or 0)
                )
                if cand > best:
                    best = cand
            if best > 0:
                total = best
                break

    if total is None or total <= 0:
        return None
    total += max(0, int(buffer_seconds))
    return max(_MIN_COOLDOWN_SECONDS, min(total, _MAX_COOLDOWN_SECONDS))


def _cooldown_store_path() -> Path:
    from backend.core.config import get_settings

    return get_settings().resolve_workdir() / "cooldown_schedules.json"


def _load_cooldown_store_locked() -> Dict[str, Dict[str, str]]:
    global _COOLDOWN_STORE_CACHE
    path = _cooldown_store_path()
    try:
        if not path.exists():
            _COOLDOWN_STORE_CACHE = None
            return {}
        st = path.stat()
        sig = (str(path), st.st_mtime_ns, st.st_size)
        cached = _COOLDOWN_STORE_CACHE
        if cached is not None and cached[:3] == sig:
            return {k: dict(v) for k, v in cached[3].items()}
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            _COOLDOWN_STORE_CACHE = None
            return {}
        cleaned: Dict[str, Dict[str, str]] = {}
        for job_id, item in raw.items():
            if not isinstance(item, dict):
                continue
            wf_id = str(item.get("workflow_id") or "").strip()
            run_at = str(item.get("run_at") or "").strip()
            if wf_id and run_at:
                cleaned[str(job_id)] = {
                    "workflow_id": wf_id,
                    "account_name": str(item.get("account_name") or "").strip(),
                    "run_at": run_at,
                }
        _COOLDOWN_STORE_CACHE = (sig[0], sig[1], sig[2], cleaned)
        return {k: dict(v) for k, v in cleaned.items()}
    except Exception as exc:
        logger.debug("Failed to load cooldown schedule store: %s", exc)
        _COOLDOWN_STORE_CACHE = None
        return {}


def _save_cooldown_store_locked(store: Dict[str, Dict[str, str]]) -> None:
    global _COOLDOWN_STORE_CACHE
    path = _cooldown_store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(f".tmp.{os.getpid()}")
        tmp_path.write_text(json.dumps(store, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("Failed to persist cooldown schedule store: %s", exc)
    finally:
        _COOLDOWN_STORE_CACHE = None


def _record_cooldown_entry(job_id: str, workflow_id: str, account_name: str, run_at_iso: str) -> None:
    with _COOLDOWN_LOCK:
        store = _load_cooldown_store_locked()
        store[job_id] = {
            "workflow_id": str(workflow_id),
            "account_name": str(account_name or ""),
            "run_at": run_at_iso,
        }
        _save_cooldown_store_locked(store)


def _remove_cooldown_entry(job_id: str) -> None:
    with _COOLDOWN_LOCK:
        store = _load_cooldown_store_locked()
        if job_id in store:
            store.pop(job_id, None)
            _save_cooldown_store_locked(store)


def remove_cooldown_entries_for_workflow(workflow_id: str) -> list[str]:
    """Remove all persisted cooldown entries and APScheduler jobs for a deleted/disabled workflow."""
    clean_wf = str(workflow_id or "").strip()
    if not clean_wf:
        return []
    removed_ids: list[str] = []
    with _COOLDOWN_LOCK:
        store = _load_cooldown_store_locked()
        for job_id, item in list(store.items()):
            if str(item.get("workflow_id") or "").strip() == clean_wf:
                store.pop(job_id, None)
                removed_ids.append(job_id)
        if removed_ids:
            _save_cooldown_store_locked(store)

    if removed_ids:
        try:
            from backend import scheduler as sched_mod

            sched = getattr(sched_mod, "scheduler", None)
            if sched is not None:
                for job_id in removed_ids:
                    try:
                        sched.remove_job(job_id)
                    except Exception:
                        pass
        except Exception:
            pass
    return removed_ids


def remove_cooldown_entry_and_job(job_id: str) -> None:
    """Remove a single stale cooldown entry and its APScheduler job."""
    _remove_cooldown_entry(job_id)
    try:
        from backend import scheduler as sched_mod

        sched = getattr(sched_mod, "scheduler", None)
        if sched is not None:
            try:
                sched.remove_job(job_id)
            except Exception:
                pass
    except Exception:
        pass


def get_all_pending_cooldowns() -> Dict[str, str]:
    """Return {workflow_id: earliest_pending_iso} for all workflows in one pass."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=60)
    with _COOLDOWN_LOCK:
        store = _load_cooldown_store_locked()
    best_by_wf: Dict[str, tuple[datetime, str]] = {}
    for item in store.values():
        wf_id = str(item.get("workflow_id") or "").strip()
        if not wf_id:
            continue
        raw_ts = item.get("run_at") or ""
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if dt < cutoff:
            continue
        prev = best_by_wf.get(wf_id)
        if prev is None or dt < prev[0]:
            best_by_wf[wf_id] = (dt, dt.isoformat())
    return {wf_id: iso for wf_id, (_, iso) in best_by_wf.items()}


def get_pending_cooldown_for_workflow(workflow_id: str) -> Optional[str]:
    """Return the earliest pending persisted cooldown ISO timestamp for a workflow."""
    clean_wf = str(workflow_id or "").strip()
    if not clean_wf:
        return None
    return get_all_pending_cooldowns().get(clean_wf)


def _build_cooldown_job_fn(job_id: str, workflow_id: str, account_name: str) -> Any:
    async def _run_cooldown_followup() -> None:
        _remove_cooldown_entry(job_id)
        from backend.services.workflows import get_workflow_service

        svc = get_workflow_service()
        wf = svc.get_workflow(workflow_id)
        if not wf or not wf.get("enabled", True):
            return
        if svc.is_workflow_running(workflow_id):
            return
        try:
            await svc.start_workflow_run(
                workflow_id,
                account_names=[account_name] if account_name else None,
                is_auto_retry=True,
            )
        except Exception as exc:
            logger.warning("Dynamic cooldown run failed for %s/%s: %s", workflow_id, account_name, exc)

    return _run_cooldown_followup


def schedule_dynamic_cooldown_run(
    workflow_id: str,
    account_name: str,
    delay_seconds: int,
) -> Optional[str]:
    """Schedule and persist a single one-shot workflow retry after a parsed cooldown duration."""
    safe_delay = max(_MIN_COOLDOWN_SECONDS, min(int(delay_seconds or 0), _MAX_COOLDOWN_SECONDS))
    run_at = datetime.now(timezone.utc) + timedelta(seconds=safe_delay)

    from backend import scheduler as sched_mod

    sched = getattr(sched_mod, "scheduler", None)
    if sched is None:
        return None

    job_id = f"wf-cd-{workflow_id}-{account_name or 'all'}"
    try:
        from apscheduler.triggers.date import DateTrigger

        sched.add_job(
            _build_cooldown_job_fn(job_id, workflow_id, account_name),
            trigger=DateTrigger(run_date=run_at),
            id=job_id,
            replace_existing=True,
        )
        run_iso = run_at.isoformat()
        _record_cooldown_entry(job_id, workflow_id, account_name, run_iso)
        return run_iso
    except Exception as exc:
        logger.warning("Failed to schedule dynamic cooldown job: %s", exc)
        return None


def restore_persisted_cooldown_jobs() -> int:
    """Restore persisted one-shot cooldown jobs onto APScheduler after startup."""
    from backend import scheduler as sched_mod

    sched = getattr(sched_mod, "scheduler", None)
    if sched is None:
        return 0

    now = datetime.now(timezone.utc)
    restored = 0
    dirty = False
    with _COOLDOWN_LOCK:
        store = _load_cooldown_store_locked()
        keep: Dict[str, Dict[str, str]] = {}
        for job_id, item in store.items():
            wf_id = item.get("workflow_id") or ""
            acc = item.get("account_name") or ""
            raw_ts = item.get("run_at") or ""
            try:
                run_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                if run_dt.tzinfo is None:
                    run_dt = run_dt.replace(tzinfo=timezone.utc)
            except Exception:
                dirty = True
                continue
            if run_dt < now - timedelta(seconds=60):
                dirty = True
                continue
            effective_dt = run_dt if run_dt > now else (now + timedelta(seconds=5))
            try:
                from apscheduler.triggers.date import DateTrigger

                sched.add_job(
                    _build_cooldown_job_fn(job_id, wf_id, acc),
                    trigger=DateTrigger(run_date=effective_dt),
                    id=job_id,
                    replace_existing=True,
                )
                keep[job_id] = {
                    "workflow_id": wf_id,
                    "account_name": acc,
                    "run_at": effective_dt.isoformat(),
                }
                if effective_dt != run_dt:
                    dirty = True
                restored += 1
            except Exception as exc:
                logger.warning("Failed to restore cooldown job %s: %s", job_id, exc)
                keep[job_id] = item
        if dirty:
            _save_cooldown_store_locked(keep)
    return restored
