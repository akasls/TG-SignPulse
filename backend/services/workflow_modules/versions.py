"""Lightweight workflow config snapshot & rollback storage (max 10 per workflow)."""

from __future__ import annotations

import copy
import json
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.core.config import get_settings
from backend.utils.names import validate_storage_name
from backend.utils.time import utc_now_iso
from tg_signer.utils import atomic_write_json

_VERSION_LOCK = threading.Lock()
_MAX_VERSIONS = 10

SNAPSHOT_FIELDS: tuple[str, ...] = (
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
    "steps",
    "edges",
)


def _versions_file(workflow_id: str, *, ensure_dir: bool = False) -> Path:
    safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
    base = Path(get_settings().resolve_base_dir()) / "workflow_versions"
    if ensure_dir:
        base.mkdir(parents=True, exist_ok=True)
    return base / f"{safe_id}.json"


def extract_workflow_snapshot(workflow: Dict[str, Any]) -> Dict[str, Any]:
    snap: Dict[str, Any] = {}
    for field in SNAPSHOT_FIELDS:
        if field in workflow:
            snap[field] = copy.deepcopy(workflow[field])
    return snap


def _canonical_json(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read_versions_unlocked(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [x for x in raw if isinstance(x, dict)]
        if isinstance(raw, dict) and isinstance(raw.get("versions"), list):
            return [x for x in raw["versions"] if isinstance(x, dict)]
    except Exception:
        return []
    return []


def summarize_workflow_diff(prev: Dict[str, Any], curr: Dict[str, Any]) -> str:
    changed: List[str] = []
    label_map = {
        "name": "名称",
        "steps": "步骤",
        "edges": "连线",
        "trigger_mode": "触发方式",
        "schedule_time": "时间",
        "daily_times": "多时段",
        "range_start": "起始时间",
        "range_end": "结束时间",
        "interval_minutes": "间隔",
        "account_names": "账号",
        "target_bots": "目标",
        "target_bot": "目标",
        "monitor_config": "监控规则",
    }
    for key, label in label_map.items():
        if prev.get(key) != curr.get(key) and label not in changed:
            changed.append(label)
    if not changed:
        return "配置调整"
    return "修改了 " + " / ".join(changed[:4])


def record_workflow_version(
    workflow: Dict[str, Any],
    *,
    reason: str = "update",
    summary: str = "",
) -> Optional[Dict[str, Any]]:
    wf_id = str(workflow.get("id") or "").strip()
    if not wf_id:
        return None
    snapshot = extract_workflow_snapshot(workflow)
    digest = _canonical_json(snapshot)
    path = _versions_file(wf_id, ensure_dir=True)
    with _VERSION_LOCK:
        existing = _read_versions_unlocked(path)
        if existing:
            latest_snap = existing[0].get("snapshot")
            if isinstance(latest_snap, dict) and _canonical_json(latest_snap) == digest:
                return None
        steps = list(snapshot.get("steps") or [])
        entry: Dict[str, Any] = {
            "version_id": f"v_{uuid.uuid4().hex[:10]}",
            "created_at": utc_now_iso(),
            "reason": str(reason or "update")[:32],
            "summary": str(summary or "")[:120],
            "name": str(snapshot.get("name") or ""),
            "trigger_mode": str(snapshot.get("trigger_mode") or "manual"),
            "steps_count": len(steps),
            "step_types": [str(s.get("type") or "") for s in steps[:12] if isinstance(s, dict)],
            "snapshot": snapshot,
        }
        updated = [entry, *existing][:_MAX_VERSIONS]
        atomic_write_json(path, {"versions": updated})
        return entry


def list_workflow_versions(workflow_id: str) -> List[Dict[str, Any]]:
    path = _versions_file(workflow_id, ensure_dir=False)
    with _VERSION_LOCK:
        rows = _read_versions_unlocked(path)
    out: List[Dict[str, Any]] = []
    for row in rows:
        out.append(
            {
                "version_id": str(row.get("version_id") or ""),
                "created_at": str(row.get("created_at") or ""),
                "reason": str(row.get("reason") or "update"),
                "summary": str(row.get("summary") or ""),
                "name": str(row.get("name") or ""),
                "trigger_mode": str(row.get("trigger_mode") or "manual"),
                "steps_count": int(row.get("steps_count") or 0),
                "step_types": list(row.get("step_types") or []),
            }
        )
    return out


def get_workflow_version(workflow_id: str, version_id: str) -> Optional[Dict[str, Any]]:
    safe_ver = validate_storage_name(version_id, field_name="version_id")
    path = _versions_file(workflow_id, ensure_dir=False)
    with _VERSION_LOCK:
        for row in _read_versions_unlocked(path):
            if str(row.get("version_id") or "") == safe_ver:
                return copy.deepcopy(row)
    return None


def delete_workflow_versions(workflow_id: str) -> None:
    try:
        path = _versions_file(workflow_id, ensure_dir=False)
        with _VERSION_LOCK:
            if path.exists():
                path.unlink()
    except Exception:
        pass
