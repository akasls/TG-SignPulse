"""Alpha / Drop Discovery Radar REST API routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.models.alpha_drop import AlphaDrop
from backend.services.alpha_radar import (
    delete_alpha_drop,
    ingest_alpha_message,
    list_alpha_drops,
    serialize_alpha_drop,
    update_alpha_drop_status,
)

router = APIRouter()


class AlphaIngestRequest(BaseModel):
    text: str = Field(..., min_length=4, max_length=4000)
    source_chat: str = Field("manual", max_length=128)
    source_url: str = Field("", max_length=500)


class AlphaDropPatch(BaseModel):
    status: str = Field(..., max_length=24)


@router.get("/drops")
def get_alpha_drops(
    drop_status: Optional[str] = Query(default=None, alias="status"),
    min_score: int = Query(0, ge=0, le=10),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    return {"items": list_alpha_drops(db, status=drop_status, min_score=min_score, limit=limit)}


@router.post("/ingest", status_code=status.HTTP_201_CREATED)
async def manual_ingest_alpha(
    payload: AlphaIngestRequest,
    current_user=Depends(get_current_user),
):
    del current_user
    from backend.services.workflows import get_workflow_service

    ai_tools = get_workflow_service()._get_ai_tools()
    res = await ingest_alpha_message(
        text=payload.text,
        source_chat=payload.source_chat,
        source_url=payload.source_url,
        min_score=1,
        push_min_score=11,
        ai_tools=ai_tools,
        force=True,
    )
    if res is None:
        raise HTTPException(status_code=409, detail="该线报内容已存在（重复去重）")
    return res


@router.patch("/drops/{drop_id}")
def patch_alpha_drop(
    drop_id: int,
    payload: AlphaDropPatch,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    try:
        row = update_alpha_drop_status(db, drop_id, payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="线报记录不存在")
    return serialize_alpha_drop(row)


@router.delete("/drops/{drop_id}")
def remove_alpha_drop(
    drop_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    if not delete_alpha_drop(db, drop_id):
        raise HTTPException(status_code=404, detail="线报记录不存在")
    return {"ok": True, "id": drop_id}


@router.post("/drops/{drop_id}/draft-workflow")
async def draft_workflow_from_drop(
    drop_id: int,
    save: bool = Query(default=True),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    del current_user
    row = db.query(AlphaDrop).filter(AlphaDrop.id == int(drop_id)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="线报记录不存在")
    info = serialize_alpha_drop(row)
    links = " ".join(info["bot_links"][:3])
    prompt = f"每天定时给 {links or info['title']} 自动签到并领取奖励：{info['summary'][:200]}"
    from backend.services.workflows import get_workflow_service

    wf_service = get_workflow_service()
    draft_res = await wf_service.generate_workflow_draft(prompt, preferred_category="scheduled")
    draft_obj = (
        draft_res.get("draft")
        if isinstance(draft_res, dict) and isinstance(draft_res.get("draft"), dict)
        else draft_res
    )
    saved_wf = None
    if save and isinstance(draft_obj, dict):
        import logging

        try:
            saved_wf = wf_service.create_workflow(
                name=str(draft_obj.get("name") or info["title"] or f"Alpha #{row.id}").strip()[:120],
                description=str(draft_obj.get("description") or info["summary"][:200] or ""),
                category=draft_obj.get("category") or "scheduled",
                account_names=draft_obj.get("account_names") or ["*"],
                account_interval=str(draft_obj.get("account_interval") or "2-5"),
                target_bot=str(draft_obj.get("target_bot") or (info["bot_links"][0] if info["bot_links"] else "")),
                target_bots=draft_obj.get("target_bots") or (info["bot_links"][:3] if info["bot_links"] else None),
                target_interval=str(draft_obj.get("target_interval") or "2-5"),
                continue_on_target_error=bool(draft_obj.get("continue_on_target_error", True)),
                auto_start_target=bool(draft_obj.get("auto_start_target", False)),
                steps=list(draft_obj.get("steps") or []),
                edges=draft_obj.get("edges"),
                trigger_mode=str(draft_obj.get("trigger_mode") or "range"),
                schedule_time=str(draft_obj.get("schedule_time") or "08:00"),
                daily_times=draft_obj.get("daily_times"),
                range_start=str(draft_obj.get("range_start") or "08:00"),
                range_end=str(draft_obj.get("range_end") or "09:30"),
                interval_minutes=int(draft_obj.get("interval_minutes") or 60),
                quiet_hours=str(draft_obj.get("quiet_hours") or ""),
                schedule_days=draft_obj.get("schedule_days") or [],
                retry_failed_after_minutes=int(draft_obj.get("retry_failed_after_minutes") or 0),
                max_consecutive_failures=int(draft_obj.get("max_consecutive_failures") or 0),
                webhook_enabled=False,
                monitor_config=draft_obj.get("monitor_config"),
                enabled=False,
                pinned=False,
            )
        except Exception as exc:
            logging.getLogger("backend.alpha_radar").warning(
                "Failed to persist alpha draft workflow for drop %s: %s", drop_id, exc
            )
            saved_wf = None
    row.status = "drafted"
    db.commit()
    return {
        "drop": serialize_alpha_drop(row),
        "draft": draft_obj,
        "workflow": saved_wf,
        "mode": draft_res.get("mode") if isinstance(draft_res, dict) else "local",
        "summary": draft_res.get("summary") if isinstance(draft_res, dict) else "",
    }
