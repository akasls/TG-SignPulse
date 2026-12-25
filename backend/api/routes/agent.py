"""AI Agent Open REST API (/api/agent/*), Token Management, and MCP Streamable HTTP (/mcp)."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user, verify_token as verify_admin_jwt
from backend.core.database import get_db
from backend.core.logging_utils import redact_sensitive_text
from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter
from backend.models.user import User
from backend.services.agent_audit import (
    clear_agent_audit_logs,
    list_agent_audit_logs,
    record_agent_audit,
)
from backend.services.agent_ops import (
    op_apply_workflow_heal,
    op_batch_unquarantine_accounts,
    op_batch_update_account_tags,
    op_check_proxy_pool,
    op_cleanup_ephemeral_joins,
    op_create_workflow,
    op_delete_workflow,
    op_diagnose_workflow,
    op_dry_run_workflow,
    op_get_daily_briefing,
    op_get_overview,
    op_get_points_ledger,
    op_get_recent_logs,
    op_get_workflow,
    op_get_workflow_history,
    op_get_workflow_run_status,
    op_list_accounts,
    op_list_alpha_drops,
    op_list_ephemeral_joins,
    op_list_loot_items,
    op_list_proxy_pool,
    op_list_workflows,
    op_propose_workflow_heal,
    op_retry_failed_accounts,
    op_run_workflow,
    op_stop_workflow,
    op_toggle_workflow,
    op_trigger_account_warmup,
    op_trigger_daily_catchup,
    op_update_workflow,
    op_validate_workflow,
)
from backend.services.api_tokens import (
    TOKEN_PREFIX,
    VALID_SCOPES,
    get_agent_token_service,
    scope_allows,
)
from backend.services.mcp_server import (
    _exceeds_json_depth,
    _sanitize_session_id,
    handle_mcp_jsonrpc,
)
from tg_signer import __version__ as APP_VERSION

router = APIRouter()
mcp_router = APIRouter()


class AgentAuthContext(BaseModel):
    auth_type: str  # "api_token" | "admin_jwt"
    scope: str
    token_id: Optional[str] = None
    subject: str = ""


def _extract_raw_credential(request: Request) -> Optional[str]:
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        candidate = auth_header[7:].strip()
        if candidate:
            return candidate
    api_key = (request.headers.get("x-api-key") or "").strip()
    if api_key:
        return api_key
    return None


def _authenticate_agent_request(
    request: Request,
    db: Session,
    required_scope: str = "read",
) -> AgentAuthContext:
    raw = _extract_raw_credential(request)
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key. Pass `Authorization: Bearer tgsp_...` or `X-API-Key: tgsp_...`.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    limiter = get_rate_limiter()
    fail_key = compose_rate_limit_key(request, "agent")
    limiter.check_blocked(
        scope="agent.auth_fail",
        key=fail_key,
        detail="API 密钥认证失败次数过多，请稍后重试",
    )

    # 1. Scoped Agent API Token (tgsp_...)
    if raw.startswith(TOKEN_PREFIX):
        tok = get_agent_token_service().verify_token(raw)
        if not tok:
            limiter.hit(
                scope="agent.auth_fail",
                key=fail_key,
                max_attempts=15,
                window_seconds=300,
                block_seconds=900,
                detail="API 密钥认证失败次数过多，请稍后重试",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired API token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        limiter.reset("agent.auth_fail", fail_key)
        granted = str(tok.get("scope") or "read")
        if not scope_allows(granted, required_scope):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient token scope: requires `{required_scope}`, granted `{granted}`",
            )
        return AgentAuthContext(
            auth_type="api_token",
            scope=granted,
            token_id=str(tok.get("id") or ""),
            subject=str(tok.get("name") or ""),
        )

    # 2. Interactive Admin JWT fallback (grants full agent scope)
    admin_user = verify_admin_jwt(raw, db)
    if admin_user is not None:
        limiter.reset("agent.auth_fail", fail_key)
        return AgentAuthContext(
            auth_type="admin_jwt",
            scope="write",
            subject=admin_user.username,
        )

    limiter.hit(
        scope="agent.auth_fail",
        key=fail_key,
        max_attempts=15,
        window_seconds=300,
        block_seconds=900,
        detail="API 密钥认证失败次数过多，请稍后重试",
    )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def require_agent_scope(required_scope: str = "read"):
    def _dep(request: Request, db: Session = Depends(get_db)) -> AgentAuthContext:
        return _authenticate_agent_request(request, db, required_scope=required_scope)

    return _dep


# ==================== Admin-Only API Token Management (Web JWT Required) ====================


class CreateAgentTokenRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="Token display name")
    scope: str = Field("control", description="read | control | write")
    expires_days: int = Field(0, ge=0, le=3650, description="0=never expire, or days until expiration")


class AgentTokenInfo(BaseModel):
    id: str
    name: str
    prefix: str
    scope: str
    created_at: str
    last_used_at: Optional[str] = None
    expires_at: Optional[str] = None
    expired: bool = False


class CreateAgentTokenResponse(AgentTokenInfo):
    token: str


@router.get("/tokens", response_model=List[AgentTokenInfo])
def list_agent_tokens(current_user: User = Depends(get_current_user)):
    del current_user
    return [AgentTokenInfo(**it) for it in get_agent_token_service().list_tokens()]


@router.post("/tokens", response_model=CreateAgentTokenResponse, status_code=status.HTTP_201_CREATED)
def create_agent_token(
    payload: CreateAgentTokenRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    if payload.scope.strip().lower() not in VALID_SCOPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid scope. Allowed: {', '.join(VALID_SCOPES)}",
        )
    try:
        created = get_agent_token_service().create_token(
            name=payload.name,
            scope=payload.scope,
            expires_days=payload.expires_days,
        )
        return CreateAgentTokenResponse(**created)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc


@router.delete("/tokens/{token_id}")
def revoke_agent_token(
    token_id: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    ok = get_agent_token_service().revoke_token(token_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API 密钥不存在")
    return {"ok": True, "id": token_id}


@router.get("/audit-logs")
def get_agent_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    channel: Optional[str] = Query(default=None, max_length=32),
    current_user: User = Depends(get_current_user),
):
    del current_user
    return list_agent_audit_logs(limit=limit, channel=channel)


@router.post("/audit-logs/clear")
def clear_agent_audit(current_user: User = Depends(get_current_user)):
    del current_user
    return {"ok": True, "cleared": clear_agent_audit_logs()}


# ==================== Agent Open REST API (/api/agent/*) ====================


class AgentRunRequest(BaseModel):
    account_names: Optional[List[str]] = Field(default=None, max_length=200)


class AgentToggleRequest(BaseModel):
    enabled: bool


class AgentDiagnoseRequest(BaseModel):
    include_dry_run: bool = False
    sample_reply: str = Field("", max_length=4000)


@router.get("/overview")
def agent_overview(_ctx: AgentAuthContext = Depends(require_agent_scope("read"))):
    return op_get_overview()


@router.get("/briefing")
def agent_daily_briefing(_ctx: AgentAuthContext = Depends(require_agent_scope("read"))):
    return op_get_daily_briefing()


@router.get("/workflows")
def agent_list_workflows(
    query: str = Query("", max_length=200),
    enabled: Optional[bool] = None,
    trigger_mode: Optional[str] = Query(default=None, max_length=32),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_list_workflows(query=query, enabled=enabled, trigger_mode=trigger_mode)


@router.get("/workflows/{workflow}")
def agent_get_workflow(
    workflow: str,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    try:
        return op_get_workflow(workflow)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.get("/workflows/{workflow}/status")
def agent_workflow_status(
    workflow: str,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    try:
        return op_get_workflow_run_status(workflow)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.get("/workflows/{workflow}/history")
def agent_workflow_history(
    workflow: str,
    limit: int = Query(10, ge=1, le=50),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    try:
        return op_get_workflow_history(workflow, limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


class AgentDryRunRequest(BaseModel):
    sample_reply: str = Field("", max_length=4000)
    account_name: str = Field("", max_length=64)


@router.get("/workflows/{workflow}/validate")
def agent_validate_workflow(
    workflow: str,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    try:
        return op_validate_workflow(workflow)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.post("/workflows/{workflow}/dry-run")
def agent_dry_run_workflow(
    workflow: str,
    payload: Optional[AgentDryRunRequest] = Body(default=None),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    req = payload or AgentDryRunRequest()
    try:
        return op_dry_run_workflow(
            workflow,
            sample_reply=req.sample_reply,
            account_name=req.account_name,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.post("/workflows/{workflow}/run")
async def agent_run_workflow(
    workflow: str,
    payload: Optional[AgentRunRequest] = Body(default=None),
    ctx: AgentAuthContext = Depends(require_agent_scope("control")),
):
    if payload and payload.account_names is not None:
        if any(not isinstance(a, str) or len(a.strip()) > 64 for a in payload.account_names):
            raise HTTPException(status_code=422, detail="account_names 项长度不能超过 64 字符")
    try:
        res = await op_run_workflow(
            workflow,
            account_names=payload.account_names if payload else None,
        )
        record_agent_audit(channel="rest", action="run_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="run_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="run_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/workflows/{workflow}/stop")
async def agent_stop_workflow(
    workflow: str,
    ctx: AgentAuthContext = Depends(require_agent_scope("control")),
):
    try:
        res = await op_stop_workflow(workflow)
        record_agent_audit(channel="rest", action="stop_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="stop_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="stop_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/workflows/{workflow}/retry-failed")
async def agent_retry_failed(
    workflow: str,
    ctx: AgentAuthContext = Depends(require_agent_scope("control")),
):
    try:
        res = await op_retry_failed_accounts(workflow)
        record_agent_audit(channel="rest", action="retry_failed_accounts", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="retry_failed_accounts", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="retry_failed_accounts", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/workflows/{workflow}/toggle")
async def agent_toggle_workflow(
    workflow: str,
    payload: AgentToggleRequest,
    ctx: AgentAuthContext = Depends(require_agent_scope("control")),
):
    try:
        res = await op_toggle_workflow(workflow, enabled=payload.enabled)
        record_agent_audit(channel="rest", action="toggle_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True, detail=f"enabled={payload.enabled}")
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="toggle_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="toggle_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/workflows/{workflow}/diagnose")
def agent_diagnose_workflow(
    workflow: str,
    payload: Optional[AgentDiagnoseRequest] = Body(default=None),
    ctx: AgentAuthContext = Depends(require_agent_scope("control")),
):
    req = payload or AgentDiagnoseRequest()
    try:
        res = op_diagnose_workflow(
            workflow,
            include_dry_run=req.include_dry_run,
            sample_reply=req.sample_reply,
        )
        record_agent_audit(channel="rest", action="diagnose_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.post("/workflows", status_code=status.HTTP_201_CREATED)
async def agent_create_workflow(
    payload: Dict[str, Any] = Body(...),
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    if _exceeds_json_depth(payload):
        raise HTTPException(status_code=422, detail="Payload JSON nesting depth exceeds limit")
    target_name = str(payload.get("name") or "") if isinstance(payload, dict) else ""
    try:
        res = await op_create_workflow(payload)
        record_agent_audit(channel="rest", action="create_workflow", actor=ctx.subject, scope=ctx.scope, target=res.get("id") or target_name, ok=True)
        return res
    except (ValueError, TypeError) as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="create_workflow", actor=ctx.subject, scope=ctx.scope, target=target_name, ok=False, detail=safe_err)
        raise HTTPException(status_code=422, detail=safe_err) from exc


@router.patch("/workflows/{workflow}")
async def agent_update_workflow(
    workflow: str,
    payload: Dict[str, Any] = Body(...),
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    if _exceeds_json_depth(payload):
        raise HTTPException(status_code=422, detail="Payload JSON nesting depth exceeds limit")
    try:
        res = await op_update_workflow(workflow, payload)
        record_agent_audit(channel="rest", action="update_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="update_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except (ValueError, TypeError) as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="update_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=422, detail=safe_err) from exc


@router.delete("/workflows/{workflow}")
async def agent_delete_workflow(
    workflow: str,
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    try:
        res = await op_delete_workflow(workflow)
        record_agent_audit(channel="rest", action="delete_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=True)
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="delete_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(channel="rest", action="delete_workflow", actor=ctx.subject, scope=ctx.scope, target=workflow, ok=False, detail=safe_err)
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.get("/accounts")
def agent_list_accounts(_ctx: AgentAuthContext = Depends(require_agent_scope("read"))):
    return op_list_accounts()


@router.get("/logs")
def agent_recent_logs(
    limit: int = Query(30, ge=1, le=200),
    account_name: Optional[str] = None,
    success: Optional[bool] = None,
    date: Optional[str] = None,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_get_recent_logs(
        limit=limit,
        account_name=account_name,
        success=success,
        date=date,
    )


@router.get("/ledger")
def agent_points_ledger(
    account_name: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_get_points_ledger(account_name=account_name, limit=limit)


class AgentApplyHealRequest(BaseModel):
    steps: List[Dict[str, Any]] = Field(..., min_length=1, max_length=100)


@router.get("/loot")
def agent_list_loot_items(
    loot_status: Optional[str] = Query(default=None, alias="status"),
    category: Optional[str] = None,
    account_name: Optional[str] = None,
    q: Optional[str] = Query(default=None, max_length=100),
    limit: int = Query(50, ge=1, le=200),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_list_loot_items(
        status=loot_status,
        category=category,
        account_name=account_name,
        q=q,
        limit=limit,
    )


@router.get("/hygiene/joins")
def agent_list_ephemeral_joins(
    join_status: Optional[str] = Query(default=None, alias="status"),
    account_name: Optional[str] = None,
    limit: int = Query(100, ge=1, le=200),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_list_ephemeral_joins(status=join_status, account_name=account_name, limit=limit)


@router.post("/hygiene/cleanup")
async def agent_cleanup_ephemeral_joins(
    account_name: Optional[str] = Query(default=None),
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    try:
        res = await op_cleanup_ephemeral_joins(account_name=account_name)
        record_agent_audit(
            channel="rest",
            action="cleanup_ephemeral_joins",
            actor=ctx.subject,
            scope=ctx.scope,
            target=account_name or "all",
            ok=True,
        )
        return res
    except Exception as exc:
        record_agent_audit(
            channel="rest",
            action="cleanup_ephemeral_joins",
            actor=ctx.subject,
            scope=ctx.scope,
            target=account_name or "all",
            ok=False,
            detail=redact_sensitive_text(str(exc)),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/proxies")
def agent_list_proxy_pool(_ctx: AgentAuthContext = Depends(require_agent_scope("read"))):
    return op_list_proxy_pool()


@router.post("/proxies/check")
async def agent_check_proxy_pool(ctx: AgentAuthContext = Depends(require_agent_scope("write"))):
    try:
        res = await op_check_proxy_pool()
        record_agent_audit(
            channel="rest",
            action="check_proxy_pool",
            actor=ctx.subject,
            scope=ctx.scope,
            target="pool",
            ok=True,
        )
        return res
    except Exception as exc:
        record_agent_audit(
            channel="rest",
            action="check_proxy_pool",
            actor=ctx.subject,
            scope=ctx.scope,
            target="pool",
            ok=False,
            detail=redact_sensitive_text(str(exc)),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.get("/alpha/drops")
def agent_list_alpha_drops(
    drop_status: Optional[str] = Query(default=None, alias="status"),
    min_score: int = Query(0, ge=0, le=10),
    limit: int = Query(50, ge=1, le=200),
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    return op_list_alpha_drops(status=drop_status, min_score=min_score, limit=limit)


@router.post("/workflows/{workflow}/heal/propose")
async def agent_propose_workflow_heal(
    workflow: str,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    try:
        return await op_propose_workflow_heal(workflow)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(str(exc))) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(str(exc))) from exc


@router.post("/workflows/{workflow}/heal/apply")
async def agent_apply_workflow_heal(
    workflow: str,
    payload: AgentApplyHealRequest,
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    if _exceeds_json_depth(payload.steps):
        raise HTTPException(status_code=422, detail="Payload JSON nesting depth exceeds limit")
    try:
        res = await op_apply_workflow_heal(workflow, payload.steps)
        record_agent_audit(
            channel="rest",
            action="apply_workflow_heal",
            actor=ctx.subject,
            scope=ctx.scope,
            target=workflow,
            ok=True,
        )
        return res
    except LookupError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(
            channel="rest",
            action="apply_workflow_heal",
            actor=ctx.subject,
            scope=ctx.scope,
            target=workflow,
            ok=False,
            detail=safe_err,
        )
        raise HTTPException(status_code=404, detail=safe_err) from exc
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(
            channel="rest",
            action="apply_workflow_heal",
            actor=ctx.subject,
            scope=ctx.scope,
            target=workflow,
            ok=False,
            detail=safe_err,
        )
        raise HTTPException(status_code=400, detail=safe_err) from exc


class AgentBatchUnquarantineRequest(BaseModel):
    account_names: List[str] = Field(default_factory=list, max_length=200)


class AgentBatchTagsRequest(BaseModel):
    account_names: List[str] = Field(..., min_length=1, max_length=200)
    tags: List[str] = Field(..., max_length=30)
    mode: str = Field("add", max_length=16, description="add | set | remove")


@router.post("/accounts/unquarantine")
def agent_batch_unquarantine_accounts(
    payload: Optional[AgentBatchUnquarantineRequest] = Body(default=None),
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    req = payload or AgentBatchUnquarantineRequest()
    try:
        res = op_batch_unquarantine_accounts(req.account_names or None)
        record_agent_audit(
            channel="rest",
            action="unquarantine_accounts",
            actor=ctx.subject,
            scope=ctx.scope,
            target=",".join(req.account_names) or "all",
            ok=True,
        )
        return res
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(
            channel="rest",
            action="unquarantine_accounts",
            actor=ctx.subject,
            scope=ctx.scope,
            target=",".join(req.account_names) or "all",
            ok=False,
            detail=safe_err,
        )
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/accounts/batch-tags")
def agent_batch_update_account_tags(
    payload: AgentBatchTagsRequest,
    ctx: AgentAuthContext = Depends(require_agent_scope("write")),
):
    if any(not isinstance(a, str) or len(a.strip()) > 64 for a in payload.account_names):
        raise HTTPException(status_code=422, detail="account_names 项长度不能超过 64 字符")
    if any(not isinstance(t, str) or len(t) > 64 for t in payload.tags):
        raise HTTPException(status_code=422, detail="tags 项长度不能超过 64 字符")
    try:
        res = op_batch_update_account_tags(payload.account_names, payload.tags, mode=payload.mode)
        record_agent_audit(
            channel="rest",
            action="batch_update_account_tags",
            actor=ctx.subject,
            scope=ctx.scope,
            target=",".join(payload.account_names[:5]),
            ok=True,
        )
        return res
    except ValueError as exc:
        safe_err = redact_sensitive_text(str(exc))
        record_agent_audit(
            channel="rest",
            action="batch_update_account_tags",
            actor=ctx.subject,
            scope=ctx.scope,
            target=",".join(payload.account_names[:5]),
            ok=False,
            detail=safe_err,
        )
        raise HTTPException(status_code=400, detail=safe_err) from exc


@router.post("/warmup/run")
async def agent_trigger_account_warmup(ctx: AgentAuthContext = Depends(require_agent_scope("write"))):
    try:
        res = await op_trigger_account_warmup()
        record_agent_audit(
            channel="rest",
            action="trigger_account_warmup",
            actor=ctx.subject,
            scope=ctx.scope,
            target="warmup",
            ok=True,
        )
        return res
    except Exception as exc:
        record_agent_audit(
            channel="rest",
            action="trigger_account_warmup",
            actor=ctx.subject,
            scope=ctx.scope,
            target="warmup",
            ok=False,
            detail=redact_sensitive_text(str(exc)),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@router.post("/catchup/run")
async def agent_trigger_daily_catchup(ctx: AgentAuthContext = Depends(require_agent_scope("write"))):
    try:
        res = await op_trigger_daily_catchup()
        record_agent_audit(
            channel="rest",
            action="trigger_daily_catchup",
            actor=ctx.subject,
            scope=ctx.scope,
            target="daily_catchup",
            ok=True,
        )
        return res
    except Exception as exc:
        record_agent_audit(
            channel="rest",
            action="trigger_daily_catchup",
            actor=ctx.subject,
            scope=ctx.scope,
            target="daily_catchup",
            ok=False,
            detail=redact_sensitive_text(str(exc)),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc


def _build_agent_openapi_schema(base_url: str) -> Dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "TG-SignPulse AI Agent API",
            "version": APP_VERSION,
            "description": (
                "Scoped Open API for AI agents (Dify, GPT Actions, n8n, custom bots) "
                "to inspect runtime status, query logs, and control Telegram automation workflows."
            ),
        },
        "servers": [{"url": base_url.rstrip("/")}],
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "tgsp_..."},
                "ApiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
            }
        },
        "security": [{"BearerAuth": []}, {"ApiKeyHeader": []}],
        "paths": {
            "/api/agent/overview": {
                "get": {
                    "operationId": "getSystemOverview",
                    "summary": "Get system runtime overview, running tasks, failures, and expired accounts",
                    "responses": {"200": {"description": "System overview JSON"}},
                }
            },
            "/api/agent/briefing": {
                "get": {
                    "operationId": "getDailyBriefing",
                    "summary": "One-shot daily operational briefing: today's success rate, failures, expired accounts, and upcoming queue",
                    "responses": {"200": {"description": "Daily briefing JSON"}},
                }
            },
            "/api/agent/workflows": {
                "get": {
                    "operationId": "listWorkflows",
                    "summary": "List automation workflows",
                    "parameters": [
                        {"name": "query", "in": "query", "schema": {"type": "string"}},
                        {"name": "enabled", "in": "query", "schema": {"type": "boolean"}},
                        {"name": "trigger_mode", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "Workflows array"}},
                },
                "post": {
                    "operationId": "createWorkflow",
                    "summary": "Create a workflow (requires write scope)",
                    "responses": {"201": {"description": "Created workflow"}},
                },
            },
            "/api/agent/workflows/{workflow}": {
                "get": {
                    "operationId": "getWorkflow",
                    "summary": "Get full workflow definition and live run status (by ID or name)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Workflow details"}},
                },
                "patch": {
                    "operationId": "updateWorkflow",
                    "summary": "Update workflow fields (requires write scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Updated workflow"}},
                },
                "delete": {
                    "operationId": "deleteWorkflow",
                    "summary": "Delete workflow (requires write scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Deleted"}},
                },
            },
            "/api/agent/workflows/{workflow}/status": {
                "get": {
                    "operationId": "getWorkflowRunStatus",
                    "summary": "Get live run status and recent log lines",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Run status"}},
                }
            },
            "/api/agent/workflows/{workflow}/history": {
                "get": {
                    "operationId": "getWorkflowHistory",
                    "summary": "Get execution history for a workflow",
                    "parameters": [
                        {"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 10}},
                    ],
                    "responses": {"200": {"description": "History records"}},
                }
            },
            "/api/agent/workflows/{workflow}/run": {
                "post": {
                    "operationId": "runWorkflow",
                    "summary": "Start running a workflow (requires control scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Run started"}},
                }
            },
            "/api/agent/workflows/{workflow}/stop": {
                "post": {
                    "operationId": "stopWorkflow",
                    "summary": "Stop a running workflow (requires control scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Stop requested"}},
                }
            },
            "/api/agent/workflows/{workflow}/retry-failed": {
                "post": {
                    "operationId": "retryFailedAccounts",
                    "summary": "Retry only failed accounts from the last run (requires control scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Retry started"}},
                }
            },
            "/api/agent/workflows/{workflow}/toggle": {
                "post": {
                    "operationId": "toggleWorkflow",
                    "summary": "Enable or pause a workflow (requires control scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Toggled"}},
                }
            },
            "/api/agent/workflows/{workflow}/validate": {
                "get": {
                    "operationId": "validateWorkflow",
                    "summary": "Read-only static configuration health check for a workflow",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Validation result"}},
                }
            },
            "/api/agent/workflows/{workflow}/dry-run": {
                "post": {
                    "operationId": "dryRunWorkflow",
                    "summary": "Side-effect-free simulation trace of workflow steps and branches",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Dry-run trace"}},
                }
            },
            "/api/agent/workflows/{workflow}/diagnose": {
                "post": {
                    "operationId": "diagnoseWorkflow",
                    "summary": "Health check, failure diagnosis, and optional dry-run (requires control scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Diagnostic report"}},
                }
            },
            "/api/agent/accounts": {
                "get": {
                    "operationId": "listAccounts",
                    "summary": "List Telegram accounts health summary (no session secrets)",
                    "responses": {"200": {"description": "Accounts list"}},
                }
            },
            "/api/agent/logs": {
                "get": {
                    "operationId": "getRecentLogs",
                    "summary": "Query recent task execution logs",
                    "parameters": [
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 30}},
                        {"name": "account_name", "in": "query", "schema": {"type": "string"}},
                        {"name": "success", "in": "query", "schema": {"type": "boolean"}},
                        {"name": "date", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "Logs array"}},
                }
            },
            "/api/agent/ledger": {
                "get": {
                    "operationId": "getPointsLedger",
                    "summary": "Get extracted points/balance check-in ledger",
                    "parameters": [
                        {"name": "account_name", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 50}},
                    ],
                    "responses": {"200": {"description": "Ledger array"}},
                }
            },
            "/api/agent/loot": {
                "get": {
                    "operationId": "listLootItems",
                    "summary": "List captured loot/voucher items and status summary",
                    "parameters": [
                        {"name": "status", "in": "query", "schema": {"type": "string"}},
                        {"name": "category", "in": "query", "schema": {"type": "string"}},
                        {"name": "account_name", "in": "query", "schema": {"type": "string"}},
                        {"name": "q", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 50}},
                    ],
                    "responses": {"200": {"description": "Loot items & summary"}},
                }
            },
            "/api/agent/hygiene/joins": {
                "get": {
                    "operationId": "listEphemeralJoins",
                    "summary": "List temporary joined groups and due-leave summary",
                    "parameters": [
                        {"name": "status", "in": "query", "schema": {"type": "string"}},
                        {"name": "account_name", "in": "query", "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 100}},
                    ],
                    "responses": {"200": {"description": "Ephemeral joins & summary"}},
                }
            },
            "/api/agent/hygiene/cleanup": {
                "post": {
                    "operationId": "cleanupEphemeralJoins",
                    "summary": "Leave due temporary joined groups (requires write scope)",
                    "parameters": [{"name": "account_name", "in": "query", "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Cleanup result"}},
                }
            },
            "/api/agent/proxies": {
                "get": {
                    "operationId": "listProxyPool",
                    "summary": "List redacted proxy pool health status",
                    "responses": {"200": {"description": "Proxy pool summary"}},
                }
            },
            "/api/agent/proxies/check": {
                "post": {
                    "operationId": "checkProxyPool",
                    "summary": "Run health check on enabled proxy pool nodes (requires write scope)",
                    "responses": {"200": {"description": "Proxy check result"}},
                }
            },
            "/api/agent/alpha/drops": {
                "get": {
                    "operationId": "listAlphaDrops",
                    "summary": "List Alpha drop discovery radar entries",
                    "parameters": [
                        {"name": "status", "in": "query", "schema": {"type": "string"}},
                        {"name": "min_score", "in": "query", "schema": {"type": "integer", "default": 0}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "default": 50}},
                    ],
                    "responses": {"200": {"description": "Alpha drops"}},
                }
            },
            "/api/agent/workflows/{workflow}/heal/propose": {
                "post": {
                    "operationId": "proposeWorkflowHeal",
                    "summary": "Generate self-heal step diff proposal from failure snapshot",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Heal proposal"}},
                }
            },
            "/api/agent/workflows/{workflow}/heal/apply": {
                "post": {
                    "operationId": "applyWorkflowHeal",
                    "summary": "Apply proposed self-heal steps to a workflow (requires write scope)",
                    "parameters": [{"name": "workflow", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "Updated workflow"}},
                }
            },
            "/api/agent/catchup/run": {
                "post": {
                    "operationId": "triggerDailyCatchup",
                    "summary": "Trigger daily missed check-in catch-up sweep (requires write scope)",
                    "responses": {"200": {"description": "Catch-up sweep result"}},
                }
            },
            "/api/agent/accounts/unquarantine": {
                "post": {
                    "operationId": "unquarantineAccounts",
                    "summary": "Release specified or all quarantined accounts (requires write scope)",
                    "responses": {"200": {"description": "Released accounts summary"}},
                }
            },
            "/api/agent/accounts/batch-tags": {
                "post": {
                    "operationId": "batchUpdateAccountTags",
                    "summary": "Batch add/set/remove tags for accounts (requires write scope)",
                    "responses": {"200": {"description": "Updated count"}},
                }
            },
            "/api/agent/warmup/run": {
                "post": {
                    "operationId": "triggerAccountWarmup",
                    "summary": "Trigger anti-dormancy account warmup sweep (requires write scope)",
                    "responses": {"200": {"description": "Warmup sweep summary"}},
                }
            },
        },
    }


@router.get("/openapi.json")
def agent_openapi_schema(
    request: Request,
    _ctx: AgentAuthContext = Depends(require_agent_scope("read")),
):
    base_url = str(request.base_url).rstrip("/")
    return _build_agent_openapi_schema(base_url)


# ==================== Native MCP Streamable HTTP Endpoint (/mcp & /api/agent/mcp) ====================


async def _handle_mcp_post(request: Request, db: Session) -> Response:
    ctx = _authenticate_agent_request(request, db, required_scope="read")
    raw_body = await request.body()
    if len(raw_body) > 512 * 1024:
        return JSONResponse(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request too large"}},
        )
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: invalid JSON"}},
        )

    session_id = _sanitize_session_id(request.headers.get("mcp-session-id"))
    result, extra_headers = await handle_mcp_jsonrpc(
        payload,
        granted_scope=ctx.scope,
        incoming_session_id=session_id,
        actor=ctx.subject,
    )
    if result is None:
        return Response(status_code=status.HTTP_202_ACCEPTED, headers=extra_headers)
    return JSONResponse(content=result, headers=extra_headers)


@router.post("/mcp")
async def agent_mcp_post_alias(request: Request, db: Session = Depends(get_db)):
    return await _handle_mcp_post(request, db)


@mcp_router.post("/mcp")
async def mcp_streamable_post(request: Request, db: Session = Depends(get_db)):
    return await _handle_mcp_post(request, db)


@mcp_router.get("/mcp")
async def mcp_streamable_get(request: Request, db: Session = Depends(get_db)):
    _authenticate_agent_request(request, db, required_scope="read")
    return Response(
        status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
        headers={"Allow": "POST, DELETE"},
    )


@mcp_router.delete("/mcp")
async def mcp_streamable_delete(request: Request, db: Session = Depends(get_db)):
    _authenticate_agent_request(request, db, required_scope="read")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
