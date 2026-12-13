"""Resilience guards (fatal session-auth abort, FloodWait extraction) & dual-branch routing."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

_FATAL_AUTH_MARKERS = (
    "AUTH_KEY_UNREGISTERED",
    "AUTH_KEY_INVALID",
    "AUTH_KEY_DUPLICATED",
    "SESSION_REVOKED",
    "SESSION_EXPIRED",
    "USER_DEACTIVATED",
    "USER_DEACTIVATED_BAN",
)

_FLOOD_WAIT_RE = re.compile(r"FLOOD_WAIT[_\s:=]+(\d+)", re.IGNORECASE)


def is_fatal_auth_error(exc: Any) -> bool:
    """Return True when Telegram signals the account session is permanently invalid/revoked."""
    if exc is None:
        return False
    combined = f"{type(exc).__name__} {str(exc)}".upper()
    return any(marker in combined for marker in _FATAL_AUTH_MARKERS)


def extract_flood_wait_seconds(exc: Any) -> Optional[int]:
    """Extract wait duration in seconds from a Telegram FloodWait exception or error string."""
    if exc is None:
        return None
    name_up = type(exc).__name__.upper()
    text = str(exc)
    text_up = text.upper()
    if "FLOOD" not in name_up and "FLOOD_WAIT" not in text_up:
        return None
    val = getattr(exc, "value", None)
    if val is not None:
        try:
            return max(1, int(val))
        except (TypeError, ValueError):
            pass
    m = _FLOOD_WAIT_RE.search(text)
    if m:
        try:
            return max(1, int(m.group(1)))
        except ValueError:
            pass
    return 5


def resolve_condition_branch_target(step: Dict[str, Any], matched: bool) -> str:
    """Return explicit target step ID for dual-branch condition routing, or '' if linear mode."""
    key = "true_step_id" if matched else "false_step_id"
    return str(step.get(key) or "").strip()


def has_explicit_branches(step: Dict[str, Any]) -> bool:
    return bool(str(step.get("true_step_id") or "").strip() or str(step.get("false_step_id") or "").strip())
