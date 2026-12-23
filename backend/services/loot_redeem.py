"""Loot Vault auto-redeem rule service and background workflow trigger."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.loot_redeem_rule import LootRedeemRule
from backend.utils.time import utc_now
from backend.utils.url_safety import validate_safe_regex

logger = logging.getLogger("backend.loot_redeem")

ALLOWED_ACCOUNT_MODES = ("same", "workflow_default")

_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()
_REDEEM_QUEUES: Dict[str, asyncio.Queue[Dict[str, Any]]] = {}
_REDEEM_WORKERS: Dict[str, asyncio.Task[Any]] = {}


def _spawn_bg_task(coro: Any, label: str) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)

    def _on_done(done_task: asyncio.Task[Any]) -> None:
        _BACKGROUND_TASKS.discard(done_task)
        if done_task.cancelled():
            return
        exc = done_task.exception()
        if exc is not None:
            logger.warning("Background task %s failed: %s", label, exc)

    task.add_done_callback(_on_done)
    return task


async def _wait_for_workflow_idle(target_wf_id: str, wf_service: Any, *, timeout: float = 180.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(1.0, timeout)
    while loop.time() < deadline:
        active_task = getattr(wf_service, "_active_tasks", {}).get(target_wf_id)
        if active_task is not None and not active_task.done():
            try:
                remaining = max(0.1, deadline - loop.time())
                await asyncio.wait_for(asyncio.shield(active_task), timeout=min(remaining, 10.0))
            except asyncio.TimeoutError:
                continue
            except Exception:
                return
            continue
        if not wf_service.is_workflow_running(target_wf_id):
            return
        await asyncio.sleep(0.25)


async def _drain_redeem_queue(target_id: str) -> None:
    queue = _REDEEM_QUEUES.get(target_id)
    if queue is None:
        _REDEEM_WORKERS.pop(target_id, None)
        return
    try:
        while True:
            try:
                job = queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            wf_service = job["wf_service"]
            loot_id = int(job["loot_id"])
            rule_id = int(job["rule_id"])
            try:
                await _wait_for_workflow_idle(target_id, wf_service)
                if wf_service.get_workflow(target_id) is None:
                    continue
                await wf_service.start_workflow_run(
                    target_id,
                    account_names=job["acc_list"],
                    extra_vars=job["extra_vars"],
                    is_auto_retry=True,
                )
                await _wait_for_workflow_idle(target_id, wf_service)
                if job["auto_mark_used"] and loot_id > 0:
                    await _mark_loot_used_after_task(loot_id, target_id, wf_service)
            except Exception as exc:
                logger.warning("Queued auto-redeem rule #%s -> %s failed: %s", rule_id, target_id, exc)
            finally:
                queue.task_done()
    finally:
        if queue.empty():
            _REDEEM_QUEUES.pop(target_id, None)
        _REDEEM_WORKERS.pop(target_id, None)


def _naive_utc_now() -> datetime:
    dt = utc_now()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def serialize_redeem_rule(rule: LootRedeemRule) -> Dict[str, Any]:
    return {
        "id": int(rule.id),
        "name": str(rule.name or ""),
        "enabled": bool(rule.enabled),
        "category_filter": str(rule.category_filter or ""),
        "source_workflow_id": rule.source_workflow_id or None,
        "value_regex": str(rule.value_regex or ""),
        "target_workflow_id": str(rule.target_workflow_id or ""),
        "account_mode": str(rule.account_mode or "same"),
        "auto_mark_used": bool(rule.auto_mark_used),
    }


def list_redeem_rules(db: Session) -> List[Dict[str, Any]]:
    rows = db.query(LootRedeemRule).order_by(LootRedeemRule.id.desc()).all()
    return [serialize_redeem_rule(r) for r in rows]


def create_redeem_rule(
    db: Session,
    *,
    name: str = "",
    enabled: bool = True,
    category_filter: str = "",
    source_workflow_id: Optional[str] = None,
    value_regex: str = "",
    target_workflow_id: str,
    account_mode: str = "same",
    auto_mark_used: bool = True,
) -> LootRedeemRule:
    clean_target = str(target_workflow_id or "").strip()[:64]
    if not clean_target:
        raise ValueError("必须指定目标核销工作流 ID")
    clean_regex = str(value_regex or "").strip()[:200]
    if clean_regex:
        validate_safe_regex(clean_regex)
    clean_src = (str(source_workflow_id).strip()[:64] or None) if source_workflow_id else None
    if clean_src and clean_src == clean_target:
        raise ValueError("来源工作流与核销工作流不能相同（避免循环触发）")
    mode = str(account_mode or "same").strip().lower()
    if mode not in ALLOWED_ACCOUNT_MODES:
        mode = "same"
    now = _naive_utc_now()
    rule = LootRedeemRule(
        name=str(name or "").strip()[:80] or f"核销 → {clean_target}",
        enabled=bool(enabled),
        category_filter=str(category_filter or "").strip().lower()[:32],
        source_workflow_id=clean_src,
        value_regex=clean_regex,
        target_workflow_id=clean_target,
        account_mode=mode,
        auto_mark_used=bool(auto_mark_used),
        created_at=now,
        updated_at=now,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def update_redeem_rule(
    db: Session,
    rule_id: int,
    *,
    name: Optional[str] = None,
    enabled: Optional[bool] = None,
    category_filter: Optional[str] = None,
    value_regex: Optional[str] = None,
    target_workflow_id: Optional[str] = None,
    account_mode: Optional[str] = None,
    auto_mark_used: Optional[bool] = None,
) -> Optional[LootRedeemRule]:
    rule = db.query(LootRedeemRule).filter(LootRedeemRule.id == int(rule_id)).first()
    if rule is None:
        return None
    if name is not None:
        rule.name = str(name).strip()[:80]
    if enabled is not None:
        rule.enabled = bool(enabled)
    if category_filter is not None:
        rule.category_filter = str(category_filter).strip().lower()[:32]
    if value_regex is not None:
        clean_rx = str(value_regex).strip()[:200]
        if clean_rx:
            validate_safe_regex(clean_rx)
        rule.value_regex = clean_rx
    if target_workflow_id is not None:
        clean_t = str(target_workflow_id).strip()[:64]
        if not clean_t:
            raise ValueError("目标核销工作流 ID 不能为空")
        rule.target_workflow_id = clean_t
    if account_mode is not None:
        m = str(account_mode).strip().lower()
        if m in ALLOWED_ACCOUNT_MODES:
            rule.account_mode = m
    if auto_mark_used is not None:
        rule.auto_mark_used = bool(auto_mark_used)
    rule.updated_at = _naive_utc_now()
    db.commit()
    db.refresh(rule)
    return rule


def delete_redeem_rule(db: Session, rule_id: int) -> bool:
    rule = db.query(LootRedeemRule).filter(LootRedeemRule.id == int(rule_id)).first()
    if rule is None:
        return False
    db.delete(rule)
    db.commit()
    return True


def match_redeem_rules(db: Session, loot_dict: Dict[str, Any]) -> List[LootRedeemRule]:
    """Return enabled auto-redeem rules matching the newly captured loot item."""
    val = str(loot_dict.get("value") or "")
    cat = str(loot_dict.get("category") or "").strip().lower()
    src_wf = str(loot_dict.get("workflow_id") or "").strip()
    if not val:
        return []

    rules = db.query(LootRedeemRule).filter(LootRedeemRule.enabled.is_(True)).all()
    matched: List[LootRedeemRule] = []
    for r in rules:
        if src_wf and r.target_workflow_id == src_wf:
            continue
        if r.category_filter and r.category_filter.lower() != cat:
            continue
        if r.source_workflow_id and r.source_workflow_id != src_wf:
            continue
        if r.value_regex:
            try:
                if not re.search(r.value_regex, val, flags=re.I):
                    continue
            except re.error:
                continue
        matched.append(r)
    return matched


async def _mark_loot_used_after_task(loot_id: int, target_wf_id: str, wf_service: Any) -> None:
    try:
        task = getattr(wf_service, "_active_tasks", {}).get(target_wf_id)
        if task is not None:
            await task
        hist = wf_service.get_history(target_wf_id, limit=1)
        succeeded = bool(hist and isinstance(hist[0], dict) and hist[0].get("success"))
        if succeeded:
            from backend.services.loot_vault import update_loot_item

            db = get_session_local()()
            try:
                update_loot_item(db, loot_id, status="used")
            finally:
                db.close()
    except Exception as exc:
        logger.debug("Auto-mark loot #%s used skipped: %s", loot_id, exc)


async def trigger_auto_redeem_for_loot(
    loot_dict: Dict[str, Any],
    *,
    wf_service: Optional[Any] = None,
) -> int:
    """Trigger matching auto-redeem workflows for a captured loot item."""
    if not isinstance(loot_dict, dict):
        return 0
    if str(loot_dict.get("status") or "unused") != "unused":
        return 0
    db = get_session_local()()
    try:
        rules = match_redeem_rules(db, loot_dict)
    finally:
        db.close()

    if not rules:
        return 0

    if wf_service is None:
        from backend.services.workflows import get_workflow_service

        wf_service = get_workflow_service()

    loot_id = int(loot_dict.get("id") or 0)
    loot_acc = str(loot_dict.get("account_name") or "").strip()
    extra_vars = {
        "loot.id": str(loot_id or ""),
        "loot.value": str(loot_dict.get("value") or ""),
        "loot.category": str(loot_dict.get("category") or ""),
        "loot.note": str(loot_dict.get("note") or ""),
    }

    triggered = 0
    for rule in rules:
        target_id = str(rule.target_workflow_id or "").strip()
        if not target_id or wf_service.get_workflow(target_id) is None:
            continue
        acc_list = [loot_acc] if (rule.account_mode == "same" and loot_acc) else None
        if wf_service.is_workflow_running(target_id) or (
            target_id in _REDEEM_QUEUES and not _REDEEM_QUEUES[target_id].empty()
        ):
            queue = _REDEEM_QUEUES.setdefault(target_id, asyncio.Queue())
            queue.put_nowait(
                {
                    "loot_id": loot_id,
                    "rule_id": int(rule.id),
                    "target_id": target_id,
                    "acc_list": acc_list,
                    "extra_vars": dict(extra_vars),
                    "auto_mark_used": bool(rule.auto_mark_used),
                    "wf_service": wf_service,
                }
            )
            worker = _REDEEM_WORKERS.get(target_id)
            if worker is None or worker.done():
                _REDEEM_WORKERS[target_id] = _spawn_bg_task(
                    _drain_redeem_queue(target_id),
                    f"redeem-queue:{target_id}",
                )
            triggered += 1
            continue
        try:
            await wf_service.start_workflow_run(
                target_id,
                account_names=acc_list,
                extra_vars=extra_vars,
                is_auto_retry=True,
            )
            triggered += 1
            if rule.auto_mark_used and loot_id > 0:
                _spawn_bg_task(
                    _mark_loot_used_after_task(loot_id, target_id, wf_service),
                    f"redeem-mark-used:{loot_id}",
                )
        except Exception as exc:
            logger.warning("Auto-redeem rule #%s -> %s failed: %s", rule.id, target_id, exc)
    return triggered


_REDEEM_RETRY_COUNTS: Dict[int, int] = {}
_MAX_RETRY_TRACK_ENTRIES = 500


async def retry_unredeemed_loot_items(
    *,
    max_attempts: int = 3,
    limit: int = 20,
    wf_service: Optional[Any] = None,
) -> Dict[str, int]:
    """Retry auto-redeem rules for unused non-expired loot items up to `max_attempts` each."""
    from backend.models.loot_item import LootItem
    from backend.services.loot_vault import serialize_loot_item

    safe_max = max(1, min(int(max_attempts or 3), 10))
    now = _naive_utc_now()
    db = get_session_local()()
    candidates: List[Dict[str, Any]] = []
    try:
        rows = (
            db.query(LootItem)
            .filter(
                LootItem.status == "unused",
                (LootItem.expires_at.is_(None)) | (LootItem.expires_at > now),
            )
            .order_by(LootItem.expires_at.asc().nullslast(), LootItem.id.asc())
            .limit(max(1, min(int(limit or 20), 100)))
            .all()
        )
        for row in rows:
            lid = int(row.id)
            if _REDEEM_RETRY_COUNTS.get(lid, 0) >= safe_max:
                continue
            serialized = serialize_loot_item(row, now=now)
            if match_redeem_rules(db, serialized):
                candidates.append(serialized)
    finally:
        db.close()

    if len(_REDEEM_RETRY_COUNTS) > _MAX_RETRY_TRACK_ENTRIES:
        excess = len(_REDEEM_RETRY_COUNTS) - _MAX_RETRY_TRACK_ENTRIES
        for old_id in list(_REDEEM_RETRY_COUNTS.keys())[:excess]:
            _REDEEM_RETRY_COUNTS.pop(old_id, None)

    triggered_total = 0
    for item in candidates:
        lid = int(item.get("id") or 0)
        _REDEEM_RETRY_COUNTS[lid] = _REDEEM_RETRY_COUNTS.get(lid, 0) + 1
        cnt = await trigger_auto_redeem_for_loot(item, wf_service=wf_service)
        triggered_total += cnt
    return {"checked": len(candidates), "triggered": triggered_total}
