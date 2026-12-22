"""Loot / Voucher Vault CRUD, CSV export, and expiry check API routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.services.loot_vault import (
    add_loot_item,
    check_and_notify_expiring_loot,
    delete_loot_item,
    export_loot_csv,
    list_loot_items,
    parse_expiry_datetime,
    serialize_loot_item,
    update_loot_item,
)

router = APIRouter()


class LootItemCreate(BaseModel):
    value: str = Field(..., min_length=1, max_length=2000)
    category: str = Field("voucher", max_length=32)
    workflow_id: Optional[str] = Field(default=None, max_length=64)
    workflow_name: str = Field("", max_length=128)
    account_name: str = Field("", max_length=128)
    source_target: str = Field("", max_length=160)
    note: str = Field("", max_length=1000)
    expire_days: int = Field(0, ge=0, le=3650)
    expires_at: Optional[str] = Field(default=None, max_length=64)


class LootItemUpdate(BaseModel):
    status: Optional[str] = Field(default=None, max_length=16)
    category: Optional[str] = Field(default=None, max_length=32)
    note: Optional[str] = Field(default=None, max_length=1000)
    expires_at: Optional[str] = Field(default=None, max_length=64)
    clear_expires_at: bool = False


@router.get("")
def get_loot_list(
    loot_status: Optional[str] = Query(default=None, alias="status"),
    category: Optional[str] = Query(default=None),
    account_name: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=120),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    return list_loot_items(
        db,
        status=loot_status,
        category=category,
        account_name=account_name,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_loot_item(
    payload: LootItemCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        parsed_exp = parse_expiry_datetime(payload.expires_at) if payload.expires_at else None
        item = add_loot_item(
            db,
            value=payload.value,
            category=payload.category,
            workflow_id=payload.workflow_id,
            workflow_name=payload.workflow_name,
            account_name=payload.account_name,
            source_target=payload.source_target,
            note=payload.note,
            expire_days=payload.expire_days,
            expires_at=parsed_exp,
            dedup_hours=0,
        )
        db.commit()
        db.refresh(item)
        return serialize_loot_item(item)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/export.csv")
def download_loot_csv(
    loot_status: Optional[str] = Query(default=None, alias="status"),
    category: Optional[str] = Query(default=None),
    account_name: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=120),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    data = list_loot_items(
        db,
        status=loot_status,
        category=category,
        account_name=account_name,
        q=q,
        limit=1000,
        offset=0,
    )
    csv_text = "\ufeff" + export_loot_csv(data["items"])
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="tg-signpulse-loot-vault.csv"',
            "Cache-Control": "no-store, private",
        },
    )


@router.post("/check-expiry")
async def trigger_loot_expiry_check(
    within_hours: int = Query(24, ge=1, le=168),
    current_user=Depends(get_current_user),
):
    del current_user
    notified = await check_and_notify_expiring_loot(within_hours=within_hours)
    return {"ok": True, "notified": notified}


class LootRedeemRuleCreate(BaseModel):
    name: str = Field("", max_length=80)
    enabled: bool = True
    category_filter: str = Field("", max_length=32)
    source_workflow_id: Optional[str] = Field(default=None, max_length=64)
    value_regex: str = Field("", max_length=200)
    target_workflow_id: str = Field(..., min_length=1, max_length=64)
    account_mode: str = Field("same", max_length=24)
    auto_mark_used: bool = True


class LootRedeemRuleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    enabled: Optional[bool] = None
    category_filter: Optional[str] = Field(default=None, max_length=32)
    value_regex: Optional[str] = Field(default=None, max_length=200)
    target_workflow_id: Optional[str] = Field(default=None, max_length=64)
    account_mode: Optional[str] = Field(default=None, max_length=24)
    auto_mark_used: Optional[bool] = None


@router.get("/redeem-rules")
def get_loot_redeem_rules(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.loot_redeem import list_redeem_rules

    return {"items": list_redeem_rules(db)}


@router.post("/redeem-rules", status_code=status.HTTP_201_CREATED)
def add_loot_redeem_rule(
    payload: LootRedeemRuleCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.loot_redeem import create_redeem_rule, serialize_redeem_rule

    try:
        rule = create_redeem_rule(
            db,
            name=payload.name,
            enabled=payload.enabled,
            category_filter=payload.category_filter,
            source_workflow_id=payload.source_workflow_id,
            value_regex=payload.value_regex,
            target_workflow_id=payload.target_workflow_id,
            account_mode=payload.account_mode,
            auto_mark_used=payload.auto_mark_used,
        )
        return serialize_redeem_rule(rule)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/redeem-rules/{rule_id}")
def patch_loot_redeem_rule(
    rule_id: int,
    payload: LootRedeemRuleUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.loot_redeem import serialize_redeem_rule, update_redeem_rule

    try:
        updated = update_redeem_rule(
            db,
            rule_id,
            name=payload.name,
            enabled=payload.enabled,
            category_filter=payload.category_filter,
            value_regex=payload.value_regex,
            target_workflow_id=payload.target_workflow_id,
            account_mode=payload.account_mode,
            auto_mark_used=payload.auto_mark_used,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="自动核销规则不存在")
        return serialize_redeem_rule(updated)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/redeem-rules/{rule_id}")
def remove_loot_redeem_rule(
    rule_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.loot_redeem import delete_redeem_rule

    if not delete_redeem_rule(db, rule_id):
        raise HTTPException(status_code=404, detail="自动核销规则不存在")
    return {"ok": True, "id": rule_id}


@router.patch("/{item_id}")
def patch_loot_item(
    item_id: int,
    payload: LootItemUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        updated = update_loot_item(
            db,
            item_id,
            status=payload.status,
            category=payload.category,
            note=payload.note,
            expires_at=payload.expires_at,
            clear_expires_at=payload.clear_expires_at,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="战利品记录不存在")
        return serialize_loot_item(updated)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/{item_id}")
def remove_loot_item(
    item_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    ok = delete_loot_item(db, item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="战利品记录不存在")
    return {"ok": True, "id": item_id}
