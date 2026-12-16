"""Resilience guards (fatal session-auth abort, FloodWait extraction) & dual-branch routing."""

from __future__ import annotations

import random
import re
from typing import Any, Dict, List, Optional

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


def workflow_has_branching(steps: List[Dict[str, Any]], edges: Optional[List[Dict[str, Any]]] = None) -> bool:
    """Return True when the workflow contains any dual-branch condition or forked graph edges."""
    if any(str(s.get("type") or "") == "condition" and has_explicit_branches(s) for s in steps):
        return True
    if not edges:
        return False
    out_counts: Dict[str, int] = {}
    for e in edges:
        if not isinstance(e, dict):
            continue
        if str(e.get("branch") or "").strip().lower() in ("true", "false"):
            return True
        src = str(e.get("source") or "").strip()
        if src:
            out_counts[src] = out_counts.get(src, 0) + 1
            if out_counts[src] > 1:
                return True
    return False


def resolve_next_cursor(
    step: Dict[str, Any],
    cursor: int,
    steps: List[Dict[str, Any]],
    step_index_by_id: Dict[str, int],
    edges: Optional[List[Dict[str, Any]]] = None,
    jump_id: Optional[str] = None,
) -> Optional[int]:
    """Compute the next step cursor for linear or branched DAG workflows.

    - When a condition step sets ``jump_id``, jumps directly to that target (or stops if missing/disabled).
    - When the workflow has branching and edges, follows the outgoing edge from the current step so
      branch leaves terminate cleanly instead of falling through into sibling branches.
    - For pure linear workflows without branching, falls back to ``cursor + 1`` for backward compatibility.
    """
    if jump_id:
        if jump_id in step_index_by_id:
            return step_index_by_id[jump_id]
        # Target step may be disabled; traverse outgoing edges from jump_id to find next enabled step
        if edges:
            outgoing: Dict[str, List[str]] = {}
            for e in edges:
                if not isinstance(e, dict):
                    continue
                src = str(e.get("source") or "").strip()
                tgt = str(e.get("target") or "").strip()
                if src and tgt:
                    outgoing.setdefault(src, []).append(tgt)
            visited = {jump_id}
            queue = list(outgoing.get(jump_id, []))
            while queue:
                nxt = queue.pop(0)
                if nxt in visited:
                    continue
                visited.add(nxt)
                if nxt in step_index_by_id:
                    return step_index_by_id[nxt]
                queue.extend(outgoing.get(nxt, []))
        return None

    if edges and workflow_has_branching(steps, edges):
        outgoing: Dict[str, List[str]] = {}
        for e in edges:
            if not isinstance(e, dict):
                continue
            src = str(e.get("source") or "").strip()
            tgt = str(e.get("target") or "").strip()
            if src and tgt:
                outgoing.setdefault(src, []).append(tgt)

        cur_id = str(step.get("id") or "").strip()
        visited = {cur_id}
        queue = list(outgoing.get(cur_id, []))
        while queue:
            nxt = queue.pop(0)
            if nxt in visited:
                continue
            visited.add(nxt)
            if nxt in step_index_by_id:
                return step_index_by_id[nxt]
            # Target step may be disabled; continue walking its outgoing edges
            queue.extend(outgoing.get(nxt, []))
        return None

    nxt_cursor = cursor + 1
    return nxt_cursor if 0 <= nxt_cursor < len(steps) else None


def detect_workflow_cycle(
    steps: List[Dict[str, Any]], edges: Optional[List[Dict[str, Any]]] = None
) -> Optional[List[str]]:
    """Detect any directed cycle across workflow edges and condition branch jumps."""
    valid_ids = {str(s.get("id") or "").strip() for s in steps if s.get("id")}
    if not valid_ids:
        return None

    adj: Dict[str, List[str]] = {sid: [] for sid in valid_ids}
    for e in edges or []:
        if not isinstance(e, dict):
            continue
        src = str(e.get("source") or "").strip()
        tgt = str(e.get("target") or "").strip()
        if src in valid_ids and tgt in valid_ids and tgt not in adj[src]:
            adj[src].append(tgt)

    for s in steps:
        if str(s.get("type") or "") != "condition":
            continue
        sid = str(s.get("id") or "").strip()
        if sid not in valid_ids:
            continue
        for key in ("true_step_id", "false_step_id"):
            tgt = str(s.get(key) or "").strip()
            if tgt in valid_ids and tgt not in adj[sid]:
                adj[sid].append(tgt)

    color: Dict[str, int] = {}
    stack: List[str] = []

    def _dfs(node: str) -> Optional[List[str]]:
        color[node] = 1
        stack.append(node)
        for nxt in adj.get(node, []):
            state = color.get(nxt, 0)
            if state == 1:
                idx = stack.index(nxt)
                return stack[idx:] + [nxt]
            if state == 0:
                found = _dfs(nxt)
                if found:
                    return found
        stack.pop()
        color[node] = 2
        return None

    for sid in sorted(valid_ids):
        if color.get(sid, 0) == 0:
            cycle = _dfs(sid)
            if cycle:
                return cycle
    return None


def compute_retry_backoff_seconds(
    attempt: int, *, base: float = 1.5, cap: float = 12.0
) -> float:
    """Compute exponential retry backoff with small random jitter."""
    delay = min(base * (2 ** max(0, int(attempt))), cap)
    return round(delay + random.uniform(0.0, 0.4), 2)
