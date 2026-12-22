"""Ephemeral join hygiene API routes (list, cleanup, keep, leave now, delete)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.services.ephemeral_joins import (
    cleanup_due_ephemeral_joins,
    delete_ephemeral_join,
    keep_ephemeral_join,
    list_ephemeral_joins,
    serialize_ephemeral_join,
)

router = APIRouter()


@router.get("/joins")
def get_ephemeral_joins(
    join_status: Optional[str] = Query(default=None, alias="status"),
    account_name: Optional[str] = Query(default=None),
    limit: int = Query(200, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    return list_ephemeral_joins(
        db,
        status=join_status,
        account_name=account_name,
        limit=limit,
    )


@router.post("/joins/cleanup")
async def run_ephemeral_joins_cleanup(
    account_name: Optional[str] = Query(default=None),
    current_user=Depends(get_current_user),
):
    del current_user
    return await cleanup_due_ephemeral_joins(account_name=account_name)


@router.post("/joins/{item_id}/keep")
def mark_ephemeral_join_kept(
    item_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    updated = keep_ephemeral_join(db, item_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="临时加群记录不存在")
    return serialize_ephemeral_join(updated)


@router.post("/joins/{item_id}/leave")
async def leave_ephemeral_join_now(
    item_id: int,
    current_user=Depends(get_current_user),
):
    del current_user
    res = await cleanup_due_ephemeral_joins(item_id=item_id)
    if res["checked"] == 0:
        raise HTTPException(status_code=404, detail="临时加群记录不存在")
    return res


@router.delete("/joins/{item_id}")
def remove_ephemeral_join(
    item_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    if not delete_ephemeral_join(db, item_id):
        raise HTTPException(status_code=404, detail="临时加群记录不存在")
    return {"ok": True, "id": item_id}
