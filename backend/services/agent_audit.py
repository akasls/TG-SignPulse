"""Lightweight JSONL audit log for AI Agent REST API & MCP tool invocations.

Records timestamp, actor (token name/id or admin), channel (mcp/rest), action/tool,
target summary, success flag, and redacted error message — never stores secrets.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional

from backend.core.config import get_settings
from backend.core.logging_utils import redact_sensitive_text

_AUDIT_LOCK = Lock()
_MAX_AUDIT_ENTRIES = 500


def _audit_file_path() -> Path:
    base = get_settings().resolve_base_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base / "agent_audit.jsonl"


def record_agent_audit(
    *,
    channel: str,
    action: str,
    actor: str,
    scope: str,
    target: str = "",
    ok: bool = True,
    detail: str = "",
) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "channel": str(channel or "rest")[:16],
        "action": str(action or "")[:64],
        "actor": str(actor or "unknown")[:64],
        "scope": str(scope or "")[:16],
        "target": redact_sensitive_text(str(target or ""))[:120],
        "ok": bool(ok),
        "detail": redact_sensitive_text(str(detail or ""))[:200],
    }
    path = _audit_file_path()
    line = json.dumps(entry, ensure_ascii=False)
    with _AUDIT_LOCK:
        try:
            existing_lines: List[str] = []
            if path.exists():
                existing_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            existing_lines.append(line)
            if len(existing_lines) > _MAX_AUDIT_ENTRIES:
                existing_lines = existing_lines[-_MAX_AUDIT_ENTRIES:]
            path.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError:
            pass


def list_agent_audit_logs(limit: int = 50, channel: Optional[str] = None) -> List[Dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 50), 200))
    path = _audit_file_path()
    if not path.exists():
        return []
    with _AUDIT_LOCK:
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return []
    out: List[Dict[str, Any]] = []
    ch_filter = (channel or "").strip().lower()
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw)
        except Exception:
            continue
        if not isinstance(item, dict):
            continue
        if ch_filter and str(item.get("channel") or "").lower() != ch_filter:
            continue
        out.append(item)
        if len(out) >= safe_limit:
            break
    return out


def clear_agent_audit_logs() -> int:
    path = _audit_file_path()
    with _AUDIT_LOCK:
        if not path.exists():
            return 0
        try:
            count = len(path.read_text(encoding="utf-8", errors="ignore").splitlines())
            path.unlink(missing_ok=True)
            return count
        except OSError:
            return 0
