"""Dedicated Proxy Pool CRUD, bulk import, health check, and auto-assignment API routes."""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.services.proxy_pool import (
    _count_assigned_accounts,
    add_proxy_node,
    auto_assign_proxies,
    bulk_import_proxies,
    check_all_proxies,
    check_proxy_node,
    clear_assigned_proxies,
    delete_proxy_node,
    list_proxy_nodes,
    reassign_degraded_proxies,
    serialize_proxy_node,
    update_proxy_node,
)

router = APIRouter()


class ProxyNodeCreate(BaseModel):
    url: str = Field(..., min_length=4, max_length=512)
    name: str = Field("", max_length=80)
    enabled: bool = True


class ProxyBulkImport(BaseModel):
    text: str = Field(..., min_length=1, max_length=50000)


class ProxyAutoAssign(BaseModel):
    account_names: Optional[List[str]] = None


class ProxyNodeUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    enabled: Optional[bool] = None


@router.get("")
def get_proxy_pool(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    return list_proxy_nodes(db)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_proxy_node(
    payload: ProxyNodeCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        node = add_proxy_node(db, url=payload.url, name=payload.name, enabled=payload.enabled)
        return serialize_proxy_node(node, assigned_map=_count_assigned_accounts())
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/import")
def import_proxies(
    payload: ProxyBulkImport,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    return bulk_import_proxies(db, payload.text)


@router.post("/check-all")
async def trigger_check_all_proxies(
    current_user=Depends(get_current_user),
):
    del current_user
    return await check_all_proxies()


@router.post("/auto-assign")
def trigger_auto_assign_proxies(
    payload: ProxyAutoAssign,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        return auto_assign_proxies(db, account_names=payload.account_names)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/clear-assign")
def trigger_clear_assigned_proxies(
    payload: ProxyAutoAssign,
    current_user=Depends(get_current_user),
):
    del current_user
    return clear_assigned_proxies(account_names=payload.account_names)


@router.post("/reassign-degraded")
def trigger_reassign_degraded_proxies(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        return reassign_degraded_proxies(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{node_id}/check")
async def trigger_check_single_proxy(
    node_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    res = await check_proxy_node(db, node_id)
    if res is None:
        raise HTTPException(status_code=404, detail="代理节点不存在")
    return res


@router.patch("/{node_id}")
def patch_proxy_node(
    node_id: int,
    payload: ProxyNodeUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    node = update_proxy_node(db, node_id, name=payload.name, enabled=payload.enabled)
    if node is None:
        raise HTTPException(status_code=404, detail="代理节点不存在")
    return serialize_proxy_node(node, assigned_map=_count_assigned_accounts())


@router.delete("/{node_id}")
def remove_proxy_node(
    node_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    if not delete_proxy_node(db, node_id):
        raise HTTPException(status_code=404, detail="代理节点不存在")
    return {"ok": True, "id": node_id}
