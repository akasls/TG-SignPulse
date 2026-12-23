"""Loot / Voucher Vault service with deduplication, CSV export, and expiry reminders."""

from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.loot_item import LootItem
from backend.utils.time import utc_now

logger = logging.getLogger("backend.loot_vault")

_BACKGROUND_TASKS: set[Any] = set()

ALLOWED_LOOT_CATEGORIES = ("voucher", "code", "link", "reward", "other")
ALLOWED_LOOT_STATUSES = ("unused", "used", "expired")
_MAX_VALUE_LEN = 2000
_MAX_NOTE_LEN = 1000
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def normalize_loot_category(raw: Any) -> str:
    val = str(raw or "voucher").strip().lower()
    return val if val in ALLOWED_LOOT_CATEGORIES else "voucher"


def normalize_loot_status(raw: Any) -> str:
    val = str(raw or "unused").strip().lower()
    return val if val in ALLOWED_LOOT_STATUSES else "unused"


def parse_expiry_datetime(raw: Any) -> Optional[datetime]:
    """Parse ISO date/datetime string into naive UTC datetime."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        if raw.tzinfo is not None:
            return raw.astimezone(timezone.utc).replace(tzinfo=None)
        return raw
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        dt = datetime.fromisoformat(f"{text}T23:59:59")
        return dt
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _as_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _naive_utc_now() -> datetime:
    return _naive_utc(utc_now()) or datetime.now(timezone.utc).replace(tzinfo=None)


_EXPLICIT_EXPIRY_DATE_RE = re.compile(
    r"(?:有效期[至到]?|截止[至到]?|到期[时间日]?|过期[时间日]?|expires?(?:\s+on|\s+at)?|valid\s+(?:until|thru|through))\s*[:：]?\s*"
    r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?",
    flags=re.I,
)
_REL_ZH_EXPIRY_RE = re.compile(
    r"(\d{1,3})\s*(小时|天|日)\s*(?:内有效|内兑换|内领取|内使用|后过期)",
)
_REL_EN_EXPIRY_RE = re.compile(
    r"(?:valid\s+for|expires?\s+in)\s+(\d{1,3})\s*(hours?|hrs?|h|days?|d)\b",
    flags=re.I,
)


def extract_expiry_from_text(text: str, *, now: Optional[datetime] = None) -> Optional[datetime]:
    """Extract an expiry datetime (naive UTC) from common Chinese/English voucher phrasing."""
    raw = str(text or "").strip()
    if not raw:
        return None
    ref = _naive_utc(now) or _naive_utc_now()

    m_date = _EXPLICIT_EXPIRY_DATE_RE.search(raw)
    if m_date:
        try:
            y, mo, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
            hh = int(m_date.group(4)) if m_date.group(4) is not None else 23
            mm = int(m_date.group(5)) if m_date.group(5) is not None else 59
            ss = 0 if m_date.group(4) is not None else 59
            return datetime(y, mo, d, min(23, hh), min(59, mm), ss)
        except ValueError:
            pass

    m_zh = _REL_ZH_EXPIRY_RE.search(raw)
    if m_zh:
        qty = int(m_zh.group(1))
        unit = m_zh.group(2)
        if qty > 0:
            if unit == "小时":
                return ref + timedelta(hours=min(qty, 24 * 365))
            return ref + timedelta(days=min(qty, 3650))

    m_en = _REL_EN_EXPIRY_RE.search(raw)
    if m_en:
        qty = int(m_en.group(1))
        unit = m_en.group(2).lower()
        if qty > 0:
            if unit.startswith("h"):
                return ref + timedelta(hours=min(qty, 24 * 365))
            return ref + timedelta(days=min(qty, 3650))

    return None


def serialize_loot_item(item: LootItem, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    ref_now = _naive_utc(now) or _naive_utc_now()
    expires_at = _naive_utc(item.expires_at)
    is_expired = bool(expires_at is not None and expires_at <= ref_now)
    expiring_soon = bool(
        item.status == "unused"
        and expires_at is not None
        and ref_now < expires_at <= (ref_now + timedelta(hours=24))
    )
    return {
        "id": int(item.id),
        "workflow_id": item.workflow_id or None,
        "workflow_name": str(item.workflow_name or ""),
        "account_name": str(item.account_name or ""),
        "source_target": str(item.source_target or ""),
        "category": str(item.category or "voucher"),
        "value": str(item.value or ""),
        "note": str(item.note or ""),
        "status": str(item.status or "unused"),
        "expires_at": _as_utc_iso(expires_at),
        "reminded_at": _as_utc_iso(item.reminded_at),
        "created_at": _as_utc_iso(item.created_at),
        "updated_at": _as_utc_iso(item.updated_at),
        "is_expired": is_expired,
        "expiring_soon": expiring_soon,
    }


def add_loot_item(
    db: Session,
    *,
    value: str,
    category: str = "voucher",
    workflow_id: Optional[str] = None,
    workflow_name: str = "",
    account_name: str = "",
    source_target: str = "",
    note: str = "",
    expire_days: int = 0,
    expires_at: Optional[datetime] = None,
    dedup_hours: int = 24,
) -> LootItem:
    clean_value = str(value or "").strip()
    if not clean_value:
        raise ValueError("凭证/战利品内容不能为空")
    clean_value = clean_value[:_MAX_VALUE_LEN]
    clean_cat = normalize_loot_category(category)
    clean_wf_id = (str(workflow_id).strip()[:64] or None) if workflow_id else None
    clean_wf_name = str(workflow_name or "").strip()[:128]
    clean_acc = str(account_name or "").strip()[:128]
    clean_source = str(source_target or "").strip()[:160]
    clean_note = str(note or "").strip()[:_MAX_NOTE_LEN]

    now = _naive_utc_now()
    resolved_expiry: Optional[datetime] = None
    if expires_at is not None:
        resolved_expiry = parse_expiry_datetime(expires_at)
    else:
        try:
            days = int(expire_days or 0)
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            resolved_expiry = now + timedelta(days=min(days, 3650))
        else:
            resolved_expiry = extract_expiry_from_text(f"{clean_note} {clean_value}", now=now)

    if dedup_hours > 0:
        cutoff = now - timedelta(hours=int(dedup_hours))
        q = db.query(LootItem).filter(
            LootItem.status == "unused",
            LootItem.account_name == clean_acc,
            LootItem.value == clean_value,
            LootItem.created_at >= cutoff,
        )
        if clean_wf_id is None:
            q = q.filter(LootItem.workflow_id.is_(None))
        else:
            q = q.filter(LootItem.workflow_id == clean_wf_id)
        existing = q.order_by(LootItem.id.desc()).first()
        if existing is not None:
            return existing

    item = LootItem(
        workflow_id=clean_wf_id,
        workflow_name=clean_wf_name,
        account_name=clean_acc,
        source_target=clean_source,
        category=clean_cat,
        value=clean_value,
        note=clean_note,
        status="unused",
        expires_at=resolved_expiry,
        created_at=now,
        updated_at=now,
    )
    db.add(item)
    db.flush()
    return item


def record_loot_from_workflow(
    *,
    value: str,
    category: str = "voucher",
    workflow_id: str = "",
    workflow_name: str = "",
    account_name: str = "",
    source_target: str = "",
    note: str = "",
    expire_days: int = 0,
) -> Optional[Dict[str, Any]]:
    """Persist an extracted voucher/reward safely from a workflow step."""
    clean_value = str(value or "").strip()
    if not clean_value:
        return None
    session_local = get_session_local()
    db = session_local()
    try:
        item = add_loot_item(
            db,
            value=clean_value,
            category=category,
            workflow_id=workflow_id or None,
            workflow_name=workflow_name,
            account_name=account_name,
            source_target=source_target,
            note=note,
            expire_days=expire_days,
            dedup_hours=24,
        )
        db.commit()
        db.refresh(item)
        serialized = serialize_loot_item(item)
        try:
            import asyncio

            loop = asyncio.get_running_loop()
            from backend.services.loot_redeem import trigger_auto_redeem_for_loot

            bg_task = loop.create_task(trigger_auto_redeem_for_loot(serialized))
            _BACKGROUND_TASKS.add(bg_task)

            def _on_redeem_done(t: Any) -> None:
                _BACKGROUND_TASKS.discard(t)
                if not t.cancelled():
                    exc = t.exception()
                    if exc is not None:
                        logger.warning("Auto-redeem background task failed: %s", exc)

            bg_task.add_done_callback(_on_redeem_done)
        except RuntimeError:
            pass
        except Exception as redeem_exc:
            logger.debug("Auto-redeem scheduling skipped: %s", redeem_exc)
        return serialized
    except Exception as exc:
        db.rollback()
        logger.warning("Failed to record loot item from workflow %s: %s", workflow_id, exc)
        return None
    finally:
        db.close()


def _expire_overdue_items(db: Session, now: datetime) -> int:
    overdue = (
        db.query(LootItem)
        .filter(
            LootItem.status == "unused",
            LootItem.expires_at.isnot(None),
            LootItem.expires_at <= now,
        )
        .all()
    )
    if not overdue:
        return 0
    for item in overdue:
        item.status = "expired"
        item.updated_at = now
    db.commit()
    return len(overdue)


def list_loot_items(
    db: Session,
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    account_name: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
) -> Dict[str, Any]:
    now = _naive_utc_now()
    _expire_overdue_items(db, now)

    soon_cutoff = now + timedelta(hours=24)
    agg = (
        db.query(
            func.count(LootItem.id),
            func.sum(case((LootItem.status == "unused", 1), else_=0)),
            func.sum(case((LootItem.status == "used", 1), else_=0)),
            func.sum(case((LootItem.status == "expired", 1), else_=0)),
            func.sum(
                case(
                    (
                        (LootItem.status == "unused")
                        & LootItem.expires_at.isnot(None)
                        & (LootItem.expires_at > now)
                        & (LootItem.expires_at <= soon_cutoff),
                        1,
                    ),
                    else_=0,
                )
            ),
        )
        .one()
    )
    summary = {
        "total": int(agg[0] or 0),
        "unused": int(agg[1] or 0),
        "used": int(agg[2] or 0),
        "expired": int(agg[3] or 0),
        "expiring_soon": int(agg[4] or 0),
    }

    query = db.query(LootItem)
    clean_status = str(status or "").strip().lower()
    if clean_status in ALLOWED_LOOT_STATUSES:
        query = query.filter(LootItem.status == clean_status)
    clean_cat = str(category or "").strip().lower()
    if clean_cat in ALLOWED_LOOT_CATEGORIES:
        query = query.filter(LootItem.category == clean_cat)
    clean_acc = str(account_name or "").strip()
    if clean_acc:
        query = query.filter(LootItem.account_name == clean_acc)
    clean_q = str(q or "").strip()
    if clean_q:
        pattern = f"%{clean_q}%"
        query = query.filter(
            or_(
                LootItem.value.ilike(pattern),
                LootItem.note.ilike(pattern),
                LootItem.workflow_name.ilike(pattern),
                LootItem.source_target.ilike(pattern),
            )
        )

    safe_limit = max(1, min(int(limit or 200), 1000))
    safe_offset = max(0, int(offset or 0))
    rows = (
        query.order_by(LootItem.created_at.desc(), LootItem.id.desc())
        .offset(safe_offset)
        .limit(safe_limit)
        .all()
    )
    return {
        "items": [serialize_loot_item(row, now=now) for row in rows],
        "summary": summary,
    }


def update_loot_item(
    db: Session,
    item_id: int,
    *,
    status: Optional[str] = None,
    category: Optional[str] = None,
    note: Optional[str] = None,
    expires_at: Optional[Any] = None,
    clear_expires_at: bool = False,
) -> Optional[LootItem]:
    item = db.query(LootItem).filter(LootItem.id == int(item_id)).first()
    if item is None:
        return None
    if status is not None:
        val = str(status).strip().lower()
        if val not in ALLOWED_LOOT_STATUSES:
            raise ValueError("不支持的状态，仅支持 unused / used / expired")
        item.status = val
    if category is not None:
        val = str(category).strip().lower()
        if val not in ALLOWED_LOOT_CATEGORIES:
            raise ValueError("不支持的分类")
        item.category = val
    if note is not None:
        item.note = str(note).strip()[:_MAX_NOTE_LEN]
    if clear_expires_at:
        item.expires_at = None
        item.reminded_at = None
    elif expires_at is not None:
        parsed = parse_expiry_datetime(expires_at)
        item.expires_at = parsed
        item.reminded_at = None
    item.updated_at = _naive_utc_now()
    db.commit()
    db.refresh(item)
    return item


def delete_loot_item(db: Session, item_id: int) -> bool:
    item = db.query(LootItem).filter(LootItem.id == int(item_id)).first()
    if item is None:
        return False
    db.delete(item)
    db.commit()
    return True


def _sanitize_csv_cell(value: Any) -> str:
    text = str(value if value is not None else "")
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return f"'{text}"
    return text


def export_loot_csv(items: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ID",
            "Category",
            "Status",
            "Value",
            "Account",
            "Workflow",
            "Source",
            "Note",
            "Expires At (UTC)",
            "Created At (UTC)",
        ]
    )
    for item in items:
        writer.writerow(
            [
                item.get("id", ""),
                _sanitize_csv_cell(item.get("category", "")),
                _sanitize_csv_cell(item.get("status", "")),
                _sanitize_csv_cell(item.get("value", "")),
                _sanitize_csv_cell(item.get("account_name", "")),
                _sanitize_csv_cell(item.get("workflow_name", "")),
                _sanitize_csv_cell(item.get("source_target", "")),
                _sanitize_csv_cell(item.get("note", "")),
                _sanitize_csv_cell(item.get("expires_at") or ""),
                _sanitize_csv_cell(item.get("created_at") or ""),
            ]
        )
    return buf.getvalue()


async def check_and_notify_expiring_loot(*, within_hours: int = 24) -> int:
    """Send a single batched reminder for unused loot items expiring within `within_hours`."""
    from backend.services.config import get_config_service
    from backend.services.push_notifications import send_system_notification

    now = _naive_utc_now()
    horizon = now + timedelta(hours=max(1, int(within_hours or 24)))
    try:
        gcfg = get_config_service().get_global_settings() or {}
        if gcfg.get("loot_auto_redeem_retry_enabled", True):
            from backend.services.loot_redeem import retry_unredeemed_loot_items

            await retry_unredeemed_loot_items(max_attempts=3)
    except Exception as retry_exc:
        logger.debug("Hourly auto-redeem retry skipped: %s", retry_exc)
    session_local = get_session_local()
    db = session_local()
    try:
        _expire_overdue_items(db, now)
        expiring = (
            db.query(LootItem)
            .filter(
                LootItem.status == "unused",
                LootItem.reminded_at.is_(None),
                LootItem.expires_at.isnot(None),
                LootItem.expires_at > now,
                LootItem.expires_at <= horizon,
            )
            .order_by(LootItem.expires_at.asc())
            .all()
        )
        if not expiring:
            return 0

        lines = [f"以下 {len(expiring)} 项卡密/战利品将在 {within_hours} 小时内过期："]
        for it in expiring[:10]:
            val_preview = str(it.value or "")
            if len(val_preview) > 48:
                val_preview = val_preview[:45] + "..."
            exp_str = it.expires_at.strftime("%Y-%m-%d %H:%M UTC") if it.expires_at else ""
            src = it.workflow_name or it.account_name or it.category
            lines.append(f"- [{it.category}] {val_preview} ({src}, 到期 {exp_str})")
        if len(expiring) > 10:
            lines.append(f"... 以及另外 {len(expiring) - 10} 项")

        settings = get_config_service().get_global_settings()
        try:
            await send_system_notification(
                settings,
                title=f"战利品库过期提醒 ({len(expiring)} 项)",
                body="\n".join(lines),
            )
        except Exception as exc:
            logger.debug("Loot expiry reminder skipped (notification unavailable): %s", exc)
            return 0

        for it in expiring:
            it.reminded_at = now
            it.updated_at = now
        db.commit()
        return len(expiring)
    except Exception as exc:
        db.rollback()
        logger.warning("Failed to check expiring loot items: %s", exc)
        return 0
    finally:
        db.close()
