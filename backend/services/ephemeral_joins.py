"""Ephemeral join hygiene service: auto-mute, archive, tracking, and scheduled leave."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.ephemeral_join import EphemeralJoin
from backend.utils.time import utc_now

logger = logging.getLogger("backend.ephemeral_joins")

ALLOWED_JOIN_STATUSES = ("active", "left", "kept", "failed")
_ALREADY_LEFT_MARKERS = (
    "USER_NOT_PARTICIPANT",
    "USERNOTPARTICIPANT",
    "CHANNEL_PRIVATE",
    "CHANNELPRIVATE",
    "PEER_ID_INVALID",
    "PEERIDINVALID",
    "CHAT_ID_INVALID",
    "CHATIDINVALID",
    "NOT_PARTICIPANT",
)


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _naive_utc_now() -> datetime:
    return _naive_utc(utc_now()) or datetime.now(timezone.utc).replace(tzinfo=None)


def _as_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def serialize_ephemeral_join(item: EphemeralJoin, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    ref_now = _naive_utc(now) or _naive_utc_now()
    leave_after = _naive_utc(item.leave_after_at)
    is_due = bool(item.status == "active" and leave_after is not None and leave_after <= ref_now)
    return {
        "id": int(item.id),
        "account_name": str(item.account_name or ""),
        "chat_id": str(item.chat_id or ""),
        "chat_title": str(item.chat_title or ""),
        "chat_username": str(item.chat_username or ""),
        "workflow_id": item.workflow_id or None,
        "workflow_name": str(item.workflow_name or ""),
        "status": str(item.status or "active"),
        "auto_muted": bool(item.auto_muted),
        "auto_archived": bool(item.auto_archived),
        "leave_after_at": _as_utc_iso(leave_after),
        "left_at": _as_utc_iso(item.left_at),
        "last_error": str(item.last_error or ""),
        "created_at": _as_utc_iso(item.created_at),
        "updated_at": _as_utc_iso(item.updated_at),
        "is_due": is_due,
    }


def upsert_ephemeral_join(
    db: Session,
    *,
    account_name: str,
    chat_id: Any,
    chat_title: str = "",
    chat_username: str = "",
    workflow_id: Optional[str] = None,
    workflow_name: str = "",
    keep_days: int = 7,
    auto_muted: bool = False,
    auto_archived: bool = False,
) -> EphemeralJoin:
    clean_acc = str(account_name or "").strip()[:128]
    clean_cid = str(chat_id or "").strip()[:64]
    if not clean_acc or not clean_cid:
        raise ValueError("account_name and chat_id are required")

    now = _naive_utc_now()
    try:
        days = max(0, min(int(keep_days or 0), 365))
    except (TypeError, ValueError):
        days = 7
    leave_after = (now + timedelta(days=days)) if days > 0 else None

    existing = (
        db.query(EphemeralJoin)
        .filter(
            EphemeralJoin.account_name == clean_acc,
            EphemeralJoin.chat_id == clean_cid,
            EphemeralJoin.status.in_(("active", "failed")),
        )
        .order_by(EphemeralJoin.id.desc())
        .first()
    )
    if existing is not None:
        existing.status = "active"
        if chat_title:
            existing.chat_title = str(chat_title).strip()[:160]
        if chat_username:
            existing.chat_username = str(chat_username).strip().lstrip("@")[:128]
        if workflow_id:
            existing.workflow_id = str(workflow_id).strip()[:64]
        if workflow_name:
            existing.workflow_name = str(workflow_name).strip()[:128]
        existing.auto_muted = bool(existing.auto_muted or auto_muted)
        existing.auto_archived = bool(existing.auto_archived or auto_archived)
        if leave_after is not None:
            existing.leave_after_at = leave_after
        existing.last_error = ""
        existing.updated_at = now
        db.flush()
        return existing

    row = EphemeralJoin(
        account_name=clean_acc,
        chat_id=clean_cid,
        chat_title=str(chat_title or "").strip()[:160],
        chat_username=str(chat_username or "").strip().lstrip("@")[:128],
        workflow_id=(str(workflow_id).strip()[:64] or None) if workflow_id else None,
        workflow_name=str(workflow_name or "").strip()[:128],
        status="active",
        auto_muted=bool(auto_muted),
        auto_archived=bool(auto_archived),
        leave_after_at=leave_after,
        last_error="",
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def record_ephemeral_join(
    *,
    account_name: str,
    chat_id: Any,
    chat_title: str = "",
    chat_username: str = "",
    workflow_id: str = "",
    workflow_name: str = "",
    keep_days: int = 7,
    auto_muted: bool = False,
    auto_archived: bool = False,
) -> Optional[Dict[str, Any]]:
    """Best-effort persist an ephemeral joined chat for later scheduled cleanup."""
    if not account_name or chat_id is None:
        return None
    session_local = get_session_local()
    db = session_local()
    try:
        item = upsert_ephemeral_join(
            db,
            account_name=account_name,
            chat_id=chat_id,
            chat_title=chat_title,
            chat_username=chat_username,
            workflow_id=workflow_id or None,
            workflow_name=workflow_name,
            keep_days=keep_days,
            auto_muted=auto_muted,
            auto_archived=auto_archived,
        )
        db.commit()
        db.refresh(item)
        return serialize_ephemeral_join(item)
    except Exception as exc:
        db.rollback()
        logger.warning("Failed to record ephemeral join (%s, %s): %s", account_name, chat_id, exc)
        return None
    finally:
        db.close()


def list_ephemeral_joins(
    db: Session,
    *,
    status: Optional[str] = None,
    account_name: Optional[str] = None,
    limit: int = 200,
) -> Dict[str, Any]:
    now = _naive_utc_now()
    agg = (
        db.query(
            func.count(EphemeralJoin.id),
            func.sum(case((EphemeralJoin.status == "active", 1), else_=0)),
            func.sum(
                case(
                    (
                        (EphemeralJoin.status == "active")
                        & EphemeralJoin.leave_after_at.isnot(None)
                        & (EphemeralJoin.leave_after_at <= now),
                        1,
                    ),
                    else_=0,
                )
            ),
            func.sum(case((EphemeralJoin.status == "left", 1), else_=0)),
            func.sum(case((EphemeralJoin.status == "kept", 1), else_=0)),
        )
        .one()
    )
    summary = {
        "total": int(agg[0] or 0),
        "active": int(agg[1] or 0),
        "due": int(agg[2] or 0),
        "left": int(agg[3] or 0),
        "kept": int(agg[4] or 0),
    }

    query = db.query(EphemeralJoin)
    clean_st = str(status or "").strip().lower()
    if clean_st == "due":
        query = query.filter(
            EphemeralJoin.status == "active",
            EphemeralJoin.leave_after_at.isnot(None),
            EphemeralJoin.leave_after_at <= now,
        )
    elif clean_st in ALLOWED_JOIN_STATUSES:
        query = query.filter(EphemeralJoin.status == clean_st)
    clean_acc = str(account_name or "").strip()
    if clean_acc:
        query = query.filter(EphemeralJoin.account_name == clean_acc)

    safe_limit = max(1, min(int(limit or 200), 1000))
    rows = (
        query.order_by(EphemeralJoin.created_at.desc(), EphemeralJoin.id.desc())
        .limit(safe_limit)
        .all()
    )
    return {
        "items": [serialize_ephemeral_join(r, now=now) for r in rows],
        "summary": summary,
    }


def keep_ephemeral_join(db: Session, item_id: int) -> Optional[EphemeralJoin]:
    item = db.query(EphemeralJoin).filter(EphemeralJoin.id == int(item_id)).first()
    if item is None:
        return None
    item.status = "kept"
    item.leave_after_at = None
    item.last_error = ""
    item.updated_at = _naive_utc_now()
    db.commit()
    db.refresh(item)
    return item


def delete_ephemeral_join(db: Session, item_id: int) -> bool:
    item = db.query(EphemeralJoin).filter(EphemeralJoin.id == int(item_id)).first()
    if item is None:
        return False
    db.delete(item)
    db.commit()
    return True


async def mute_and_archive_chat(
    client: Any,
    chat_id: Any,
    log_fn: Callable[[str], None],
    *,
    mute: bool = True,
    archive: bool = True,
) -> tuple[bool, bool]:
    """Best-effort mute notifications and archive a joined chat via Pyrogram raw RPC."""
    muted = False
    archived = False
    if (not mute and not archive) or client is None or chat_id is None:
        return muted, archived
    if not (hasattr(client, "invoke") and hasattr(client, "resolve_peer")):
        return muted, archived

    try:
        from pyrogram import raw

        peer = await client.resolve_peer(chat_id)
    except Exception as exc:
        logger.debug("mute_and_archive_chat resolve_peer skipped for %s: %s", chat_id, exc)
        return muted, archived

    if mute:
        try:
            await client.invoke(
                raw.functions.account.UpdateNotifySettings(
                    peer=raw.types.InputNotifyPeer(peer=peer),
                    settings=raw.types.InputPeerNotifySettings(
                        mute_until=2147483647,
                        show_previews=False,
                        silent=True,
                    ),
                )
            )
            muted = True
        except Exception as exc:
            logger.debug("Failed to mute chat %s: %s", chat_id, exc)

    if archive:
        try:
            await client.invoke(
                raw.functions.folders.EditPeerFolders(
                    folder_peers=[
                        raw.types.InputFolderPeer(
                            peer=peer,
                            folder_id=1,
                        )
                    ]
                )
            )
            archived = True
        except Exception as exc:
            logger.debug("Failed to archive chat %s: %s", chat_id, exc)

    if muted or archived:
        parts: List[str] = []
        if muted:
            parts.append("静音")
        if archived:
            parts.append("归档")
        log_fn(f"已自动{'/'.join(parts)}临时群组 (ID={chat_id})")
    return muted, archived


def _peer_for_leave(chat_id: str, chat_username: str) -> Any:
    raw_cid = str(chat_id or "").strip()
    if raw_cid:
        try:
            return int(raw_cid)
        except ValueError:
            return raw_cid
    if chat_username:
        return str(chat_username).strip().lstrip("@")
    return raw_cid


async def _default_open_client(account_name: str):
    """Build a short-lived Pyrogram client using existing workflow session/proxy resolution."""
    from backend.core.config import get_settings
    from backend.services.workflows import get_workflow_service
    from backend.utils.tg_session import (
        build_pyrogram_client,
        get_account_session_string,
        load_session_string_file,
    )

    settings = get_settings()
    session_dir = settings.resolve_session_dir()
    wf_svc = get_workflow_service()
    proxy = wf_svc._get_effective_proxy(account_name)
    session_str = get_account_session_string(account_name) or load_session_string_file(
        session_dir, account_name
    )
    return build_pyrogram_client(
        account_name=account_name,
        api_id=settings.tg_api_id,
        api_hash=settings.tg_api_hash,
        session_dir=session_dir,
        session_string=session_str,
        proxy=proxy,
    )


async def cleanup_due_ephemeral_joins(
    *,
    item_id: Optional[int] = None,
    account_name: Optional[str] = None,
    client_factory: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """Leave due temporary joined chats grouped by account."""
    now = _naive_utc_now()
    session_local = get_session_local()
    db = session_local()
    left_count = 0
    failed_count = 0
    checked_count = 0
    results: List[Dict[str, Any]] = []

    try:
        query = db.query(EphemeralJoin)
        if item_id is not None:
            query = query.filter(EphemeralJoin.id == int(item_id))
        else:
            query = query.filter(
                EphemeralJoin.status == "active",
                EphemeralJoin.leave_after_at.isnot(None),
                EphemeralJoin.leave_after_at <= now,
            )
            if account_name:
                query = query.filter(EphemeralJoin.account_name == str(account_name).strip())

        rows = query.order_by(EphemeralJoin.account_name.asc(), EphemeralJoin.id.asc()).all()
        if not rows:
            return {"checked": 0, "left": 0, "failed": 0, "items": []}

        checked_count = len(rows)
        grouped: Dict[str, List[EphemeralJoin]] = {}
        for r in rows:
            grouped.setdefault(str(r.account_name), []).append(r)

        factory = client_factory or _default_open_client
        for acc, acc_rows in grouped.items():
            client = None
            started_here = False
            try:
                client = factory(acc)
                if hasattr(client, "is_connected") and not client.is_connected and hasattr(client, "start"):
                    await client.start()
                    started_here = True
            except Exception as exc:
                err_msg = str(exc)[:300]
                for row in acc_rows:
                    row.status = "failed"
                    row.last_error = f"连接账号失败: {err_msg}"
                    row.updated_at = _naive_utc_now()
                    failed_count += 1
                    results.append(serialize_ephemeral_join(row, now=now))
                db.commit()
                continue

            try:
                for row in acc_rows:
                    peer = _peer_for_leave(str(row.chat_id or ""), str(row.chat_username or ""))
                    try:
                        await client.leave_chat(peer)
                        row.status = "left"
                        row.left_at = _naive_utc_now()
                        row.last_error = ""
                        row.updated_at = _naive_utc_now()
                        left_count += 1
                    except Exception as exc:
                        err_sig = f"{type(exc).__name__.upper()} {str(exc).upper()}"
                        if any(m in err_sig for m in _ALREADY_LEFT_MARKERS):
                            row.status = "left"
                            row.left_at = _naive_utc_now()
                            row.last_error = "已不在群组中，视为已清理"
                            row.updated_at = _naive_utc_now()
                            left_count += 1
                        else:
                            row.status = "failed"
                            row.last_error = str(exc)[:300]
                            row.updated_at = _naive_utc_now()
                            failed_count += 1
                    results.append(serialize_ephemeral_join(row, now=now))
                db.commit()
            finally:
                if started_here and client is not None and hasattr(client, "stop"):
                    try:
                        await client.stop()
                    except Exception:
                        pass

        return {
            "checked": checked_count,
            "left": left_count,
            "failed": failed_count,
            "items": results,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
