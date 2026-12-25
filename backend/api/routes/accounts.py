"""
账号管理 API 路由（重构版）
基于原项目逻辑，使用手机号登录
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.auth import get_current_user
from backend.core.database import get_db
from backend.core.logging_utils import redact_sensitive_text
from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter
from backend.models.user import User
from backend.services.telegram import get_telegram_service
from backend.utils.names import validate_storage_name
from backend.utils.task_logs import extract_last_target_message

router = APIRouter()
logger = logging.getLogger("backend.qr_login")
rate_limiter = get_rate_limiter()


def _apply_rate_limit(
    scope: str,
    request: Request,
    detail: str,
    *parts: str,
    max_attempts: int,
    window_seconds: int,
    block_seconds: int,
) -> str:
    key = compose_rate_limit_key(request, *parts)
    rate_limiter.hit(
        scope=scope,
        key=key,
        max_attempts=max_attempts,
        window_seconds=window_seconds,
        block_seconds=block_seconds,
        detail=detail,
    )
    return key


# ============ Schemas ============


class LoginStartRequest(BaseModel):
    """开始登录请求"""

    account_name: str = Field(..., min_length=1, max_length=64)
    phone_number: str = Field(..., min_length=1, max_length=32)
    proxy: Optional[str] = Field(default=None, max_length=512)


class LoginStartResponse(BaseModel):
    """开始登录响应"""

    phone_code_hash: str
    phone_number: str
    account_name: str
    message: str = "验证码已发送到您的手机"


class LoginVerifyRequest(BaseModel):
    """验证登录请求"""

    account_name: str = Field(..., min_length=1, max_length=64)
    phone_number: str = Field(..., min_length=1, max_length=32)
    phone_code: str = Field(..., min_length=1, max_length=32)
    phone_code_hash: str = Field(..., min_length=1, max_length=128)
    password: Optional[str] = Field(default=None, max_length=256)  # 2FA 密码
    proxy: Optional[str] = Field(default=None, max_length=512)


class LoginVerifyResponse(BaseModel):
    """验证登录响应"""

    success: bool
    user_id: Optional[int] = None
    first_name: Optional[str] = None
    username: Optional[str] = None
    message: str


class QrLoginStartRequest(BaseModel):
    """扫码登录请求"""

    account_name: str = Field(..., min_length=1, max_length=64)
    proxy: Optional[str] = Field(default=None, max_length=512)


class QrLoginStartResponse(BaseModel):
    """扫码登录开始响应"""

    login_id: str
    qr_uri: str
    qr_image: Optional[str] = None
    expires_at: str


class AccountInfo(BaseModel):
    """账号信息"""

    name: str
    session_file: str
    exists: bool
    size: int
    remark: Optional[str] = None
    proxy: Optional[str] = None
    tags: list[str] = []
    vars: dict[str, str] = {}
    status: str = "connected"
    status_message: Optional[str] = None
    status_code: Optional[str] = None
    status_checked_at: Optional[str] = None
    needs_relogin: bool = False
    spambot_status: Optional[str] = None
    spambot_message: Optional[str] = None
    spambot_checked_at: Optional[str] = None
    consecutive_failures: int = 0
    is_quarantined: bool = False
    quarantined_until: Optional[str] = None
    quarantine_reason: Optional[str] = None


class QrLoginStatusResponse(BaseModel):
    """扫码登录状态响应"""

    status: str
    expires_at: Optional[str] = None
    message: Optional[str] = None
    account: Optional[AccountInfo] = None
    user_id: Optional[int] = None
    first_name: Optional[str] = None
    username: Optional[str] = None


class QrLoginCancelRequest(BaseModel):
    """扫码登录取消请求"""

    login_id: str = Field(..., min_length=1, max_length=128)


class QrLoginCancelResponse(BaseModel):
    """扫码登录取消响应"""

    success: bool
    message: str


class QrLoginPasswordRequest(BaseModel):
    """扫码登录 2FA 密码请求"""

    login_id: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class QrLoginPasswordResponse(BaseModel):
    """扫码登录 2FA 密码响应"""

    success: bool
    message: str
    account: Optional[AccountInfo] = None
    user_id: Optional[int] = None
    first_name: Optional[str] = None
    username: Optional[str] = None


class AccountListResponse(BaseModel):
    """账号列表响应"""

    accounts: list[AccountInfo]
    total: int


class DeleteAccountResponse(BaseModel):
    """删除账号响应"""

    success: bool
    message: str


class AccountUpdateRequest(BaseModel):
    new_account_name: Optional[str] = Field(default=None, max_length=64)
    """更新账号备注/代理/标签"""

    remark: Optional[str] = Field(default=None, max_length=200)
    proxy: Optional[str] = Field(default=None, max_length=512)
    tags: Optional[list[str]] = Field(default=None, max_length=30)


class AccountBatchTagsRequest(BaseModel):
    account_names: list[str] = Field(..., max_length=200)
    tags: list[str] = Field(..., max_length=30)
    mode: str = Field("add", max_length=16)  # add | set | remove


class AccountBatchProxyRequest(BaseModel):
    account_names: list[str] = Field(..., max_length=200)
    proxy: Optional[str] = Field(default=None, max_length=512)


class AccountDiagnosticItem(BaseModel):
    account_name: str
    bound_workflows: int = 0
    recent_runs: int = 0
    recent_success: int = 0
    recent_failed: int = 0
    success_rate: Optional[int] = None
    has_proxy: bool = False
    proxy_label: str = ""
    proxy_health_score: Optional[int] = None
    proxy_degraded: bool = False
    session_size_kb: float = 0.0
    warnings: list[str] = []


class AccountUpdateResponse(BaseModel):
    """更新账号响应"""

    success: bool
    message: str
    account: Optional[AccountInfo] = None


class AccountStatusCheckRequest(BaseModel):
    """批量账号状态检测请求"""

    account_names: Optional[list[str]] = Field(default=None, max_length=200)
    timeout_seconds: float = Field(default=6.0, ge=1.0, le=30.0)


class AccountStatusItem(BaseModel):
    """账号状态检测结果"""

    account_name: str
    ok: bool
    status: str
    message: str = ""
    code: Optional[str] = None
    checked_at: Optional[str] = None
    needs_relogin: bool = False
    spambot_status: Optional[str] = None
    spambot_message: Optional[str] = None
    spambot_checked_at: Optional[str] = None
    consecutive_failures: int = 0
    is_quarantined: bool = False
    quarantined_until: Optional[str] = None
    quarantine_reason: Optional[str] = None
    user_id: Optional[int] = None


class AccountStatusCheckResponse(BaseModel):
    """批量账号状态检测响应"""

    results: list[AccountStatusItem]


class SessionStringExportResponse(BaseModel):
    account_name: str
    session_string: str


class SessionStringImportRequest(BaseModel):
    account_name: str = Field(..., min_length=1, max_length=64)
    session_string: str = Field(..., min_length=1, max_length=8192)
    remark: Optional[str] = Field(default=None, max_length=200)
    proxy: Optional[str] = Field(default=None, max_length=512)
    overwrite: bool = False


class SessionStringImportResponse(BaseModel):
    success: bool
    message: str
    account: AccountInfo


# ============ API Routes ============


@router.post("/login/start", response_model=LoginStartResponse)
async def start_account_login(
    request: LoginStartRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    """
    开始账号登录流程（发送验证码）

    1. 用户输入账号名和手机号
    2. 系统发送验证码到手机
    3. 返回 phone_code_hash 用于后续验证
    """
    try:
        limit_key = _apply_rate_limit(
            "accounts.login.start",
            http_request,
            "Too many account login code requests. Please try again later.",
            request.account_name,
            request.phone_number,
            max_attempts=6,
            window_seconds=600,
            block_seconds=900,
        )
        result = await get_telegram_service().start_login(
            account_name=request.account_name,
            phone_number=request.phone_number,
            proxy=request.proxy,
        )

        return LoginStartResponse(**result)

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"发送验证码失败: {redact_sensitive_text(str(e))}",
        )


@router.post("/login/verify", response_model=LoginVerifyResponse)
async def verify_account_login(
    request: LoginVerifyRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    """
    验证账号登录（输入验证码和可选的2FA密码）

    1. 用户输入验证码
    2. 如果启用了2FA，还需要输入2FA密码
    3. 验证成功后，生成 session 文件
    """
    try:
        limit_key = _apply_rate_limit(
            "accounts.login.verify",
            http_request,
            "Too many account login verification attempts. Please try again later.",
            request.account_name,
            request.phone_number,
            max_attempts=8,
            window_seconds=600,
            block_seconds=900,
        )
        result = await get_telegram_service().verify_login(
            account_name=request.account_name,
            phone_number=request.phone_number,
            phone_code=request.phone_code,
            phone_code_hash=request.phone_code_hash,
            password=request.password,
            proxy=request.proxy,
        )
        rate_limiter.reset("accounts.login.verify", limit_key)

        return LoginVerifyResponse(
            success=True,
            user_id=result.get("user_id"),
            first_name=result.get("first_name"),
            username=result.get("username"),
            message="登录成功",
        )

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"登录验证失败: {redact_sensitive_text(str(e))}",
        )


def _render_qr_png_data_uri(qr_uri: str) -> Optional[str]:
    """Render QR PNG off the event loop to avoid blocking concurrent requests."""
    try:
        import base64
        from io import BytesIO

        import qrcode

        qr = qrcode.QRCode(version=1, box_size=8, border=2)
        qr.add_data(qr_uri)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception:
        return None


@router.post("/qr/start", response_model=QrLoginStartResponse)
async def start_qr_login(
    request: QrLoginStartRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    """开始扫码登录流程"""
    try:
        limit_key = _apply_rate_limit(
            "accounts.qr.start",
            http_request,
            "Too many QR login requests. Please try again later.",
            request.account_name,
            max_attempts=8,
            window_seconds=600,
            block_seconds=900,
        )
        result = await get_telegram_service().start_qr_login(
            account_name=request.account_name, proxy=request.proxy
        )

        qr_image = await asyncio.to_thread(_render_qr_png_data_uri, result["qr_uri"])

        return QrLoginStartResponse(
            login_id=result["login_id"],
            qr_uri=result["qr_uri"],
            qr_image=qr_image,
            expires_at=result["expires_at"],
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"开始扫码登录失败: {redact_sensitive_text(str(e))}",
        )


@router.get("/qr/status", response_model=QrLoginStatusResponse)
async def get_qr_login_status(
    login_id: str = Query(..., min_length=1, max_length=128),
    current_user: User = Depends(get_current_user),
):
    """获取扫码登录状态"""
    try:
        result = await get_telegram_service().get_qr_login_status(login_id)
        account = result.get("account")
        if account:
            account = AccountInfo(**account)
        return QrLoginStatusResponse(
            status=result.get("status"),
            expires_at=result.get("expires_at"),
            message=result.get("message"),
            account=account,
            user_id=result.get("user_id"),
            first_name=result.get("first_name"),
            username=result.get("username"),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取扫码状态失败: {redact_sensitive_text(str(e))}",
        )


@router.post("/qr/password", response_model=QrLoginPasswordResponse)
async def submit_qr_login_password(
    request: QrLoginPasswordRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    """提交扫码登录 2FA 密码"""
    try:
        limit_key = _apply_rate_limit(
            "accounts.qr.password",
            http_request,
            "Too many QR password attempts. Please try again later.",
            request.login_id,
            max_attempts=5,
            window_seconds=600,
            block_seconds=900,
        )
        result = await get_telegram_service().submit_qr_password(
            request.login_id, request.password
        )
        rate_limiter.reset("accounts.qr.password", limit_key)
        account = result.get("account")
        if account:
            account = AccountInfo(**account)
        return QrLoginPasswordResponse(
            success=True,
            message=result.get("message", "登录成功"),
            account=account,
            user_id=result.get("user_id"),
            first_name=result.get("first_name"),
            username=result.get("username"),
        )
    except ValueError as e:
        logger.warning(
            "qr_password_failed login_id=%s error=%s",
            redact_sensitive_text(str(request.login_id))[:64],
            redact_sensitive_text(str(e)),
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"提交 2FA 密码失败: {redact_sensitive_text(str(e))}",
        )


@router.post("/qr/cancel", response_model=QrLoginCancelResponse)
async def cancel_qr_login(
    request: QrLoginCancelRequest, current_user: User = Depends(get_current_user)
):
    """取消扫码登录"""
    try:
        success = await get_telegram_service().cancel_qr_login(request.login_id)
        return QrLoginCancelResponse(
            success=success,
            message="已取消" if success else "登录已失效",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"取消扫码登录失败: {redact_sensitive_text(str(e))}",
        )


@router.get("", response_model=AccountListResponse)
def list_accounts(current_user: User = Depends(get_current_user)):
    """
    获取所有账号列表

    返回所有 session 文件对应的账号
    """
    try:
        accounts = get_telegram_service().list_accounts()

        return AccountListResponse(
            accounts=[AccountInfo(**acc) for acc in accounts], total=len(accounts)
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"获取账号列表失败: {redact_sensitive_text(str(e))}",
        )


@router.post("/status/check", response_model=AccountStatusCheckResponse)
async def check_accounts_status(
    request: AccountStatusCheckRequest, current_user: User = Depends(get_current_user)
):
    """
    批量检测账号状态。

    说明：
    - 默认按当前账号列表检测；
    - 顺序检测并做轻微节流，避免刷新页面时触发请求洪峰。
    """
    service = get_telegram_service()
    try:
        if request.account_names:
            names = []
            seen = set()
            for name in request.account_names:
                normalized = (name or "").strip()
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)
                names.append(normalized)
        else:
            raw_accounts = await asyncio.to_thread(service.list_accounts)
            names = [item.get("name", "") for item in raw_accounts]
            names = [n for n in names if n]

        timeout_seconds = max(1.0, min(float(request.timeout_seconds or 8.0), 20.0))
        concurrency = min(3, max(1, len(names)))
        sem = asyncio.Semaphore(concurrency)

        async def _check_one(idx: int, name: str) -> AccountStatusItem:
            if idx > 0:
                # Light stagger to avoid instantaneous Telegram connection bursts
                await asyncio.sleep(min(idx, concurrency) * 0.05)
            async with sem:
                try:
                    item = await service.check_account_status(
                        name, timeout_seconds=timeout_seconds
                    )
                except Exception as exc:
                    item = {
                        "account_name": name,
                        "ok": False,
                        "status": "error",
                        "message": redact_sensitive_text(str(exc)) or "status check failed",
                        "code": "STATUS_CHECK_FAILED",
                        "checked_at": None,
                        "needs_relogin": False,
                    }
                return AccountStatusItem(**item)

        results = list(
            await asyncio.gather(*(_check_one(idx, name) for idx, name in enumerate(names)))
        )

        return AccountStatusCheckResponse(results=results)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"账号状态检测失败: {redact_sensitive_text(str(e))}",
        )


@router.get("/logs/recent", response_model=list[dict])
def get_recent_account_logs(
    limit: int = 50, current_user: User = Depends(get_current_user)
):
    from backend.services.sign_tasks import get_sign_task_service

    if limit < 1:
        limit = 1
    if limit > 200:
        limit = 200

    history = get_sign_task_service().get_recent_history_logs(limit=limit)
    try:
        from backend.services.workflows import get_workflow_service

        wf_history = get_workflow_service().get_unified_history_logs(
            limit=limit,
            include_flow_logs=False,
        )
        history = sorted(
            [*history, *wf_history],
            key=lambda item: str(item.get("time") or ""),
            reverse=True,
        )[:limit]
    except Exception:
        pass
    logs: list[dict] = []
    for idx, item in enumerate(history):
        task_name = item.get("task_name", "Unknown Task")
        success = bool(item.get("success", False))
        logs.append(
            {
                "id": idx + 1,
                "account_name": item.get("account_name", ""),
                "task_name": task_name,
                "message": redact_sensitive_text(
                    str(item.get("message") or ("Task succeeded" if success else "Task failed"))
                ),
                "summary": f"Task: {task_name} {'success' if success else 'failed'}",
                "bot_message": redact_sensitive_text(_extract_last_bot_message(item)) or None,
                "success": success,
                "created_at": item.get("time", ""),
            }
        )
    return logs


@router.get("/vars/export")
def export_account_vars_batch(current_user: User = Depends(get_current_user)):
    """批量导出所有账号的自定义变量（account_name,k=v,...）"""
    del current_user
    from backend.utils.tg_session import get_account_profile, list_account_names

    items = []
    lines = []
    for acc in list_account_names():
        vmap = dict(get_account_profile(acc).get("vars") or {})
        items.append({"account_name": acc, "vars": vmap})
        if vmap:
            pairs = ",".join(f"{k}={v}" for k, v in sorted(vmap.items()))
            lines.append(f"{acc},{pairs}")
    return {"items": items, "text": "\n".join(lines)}


class BatchAccountVarsImportRequest(BaseModel):
    raw_text: str = Field(..., min_length=1, max_length=65536)
    overwrite: bool = True


@router.post("/vars/batch-import")
def import_account_vars_batch(
    payload: BatchAccountVarsImportRequest,
    current_user: User = Depends(get_current_user),
):
    """批量导入账号自定义变量（每行格式: account_name,key=value[,key2=value2]）"""
    del current_user
    from backend.utils.tg_session import get_account_profile, set_account_profile
    from backend.utils.url_safety import sanitize_var_name

    lines = [
        ln.strip()
        for ln in str(payload.raw_text or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    pending_updates: dict[str, dict[str, str]] = {}
    errors: list[str] = []
    skipped = 0

    for idx, line in enumerate(lines[:500], start=1):
        norm = line.replace("，", ",")
        if "," not in norm:
            if ":" in norm and "=" in norm:
                acc_raw, rest = norm.split(":", 1)
            else:
                errors.append(f"第 {idx} 行格式错误（缺少逗号分隔）")
                continue
        else:
            acc_raw, rest = norm.split(",", 1)

        try:
            acc_name = validate_storage_name(acc_raw.strip(), field_name="account_name")
        except ValueError as exc:
            errors.append(f"第 {idx} 行账号名无效: {exc}")
            continue

        pairs = [p.strip() for p in rest.split(",") if p.strip()]
        valid_pairs = 0
        for pair in pairs:
            if "=" not in pair:
                errors.append(f"第 {idx} 行缺少 '=': {pair[:40]}")
                continue
            k_raw, v_raw = pair.split("=", 1)
            k_clean = sanitize_var_name(k_raw.strip(), default="")
            if not k_clean:
                errors.append(f"第 {idx} 行变量名无效: {k_raw[:30]}")
                continue
            pending_updates.setdefault(acc_name, {})[k_clean] = v_raw.strip()[:500]
            valid_pairs += 1
        if valid_pairs == 0:
            skipped += 1

    updated_accounts = 0
    updated_vars = 0
    for acc_name, new_kv in pending_updates.items():
        existing = dict(get_account_profile(acc_name).get("vars") or {})
        changed = False
        for k, v in new_kv.items():
            if not payload.overwrite and k in existing and str(existing[k]).strip():
                skipped += 1
                continue
            existing[k] = v
            updated_vars += 1
            changed = True
        if changed:
            set_account_profile(acc_name, vars=existing)
            updated_accounts += 1

    return {
        "updated_accounts": updated_accounts,
        "updated_vars": updated_vars,
        "skipped": skipped,
        "errors": errors[:20],
    }


class BatchUnquarantineRequest(BaseModel):
    account_names: list[str] = Field(default_factory=list, max_length=500)


@router.post("/batch-unquarantine")
def batch_unquarantine_accounts(
    payload: BatchUnquarantineRequest,
    current_user: User = Depends(get_current_user),
):
    """批量解除账号熔断隔离（留空则解除所有当前处于隔离状态的账号）"""
    del current_user
    from backend.utils.tg_session import (
        clear_account_quarantine,
        is_account_quarantined,
        list_account_names,
    )

    released: list[str] = []
    if payload.account_names:
        seen_names: set[str] = set()
        for raw in payload.account_names:
            try:
                name = validate_storage_name(str(raw or "").strip(), field_name="account_name")
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"无效账号名: {redact_sensitive_text(str(exc))}",
                )
            if name in seen_names:
                continue
            seen_names.add(name)
            clear_account_quarantine(name)
            released.append(name)
    else:
        for name in list_account_names():
            quarantined, _, _ = is_account_quarantined(name)
            if quarantined:
                clear_account_quarantine(name)
                released.append(name)

    return {"released": len(released), "accounts": released}


class BatchSessionImportRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=200000)
    overwrite: bool = False
    auto_assign_proxy: bool = False


@router.post("/import-sessions-batch")
def import_account_sessions_batch(
    request: BatchSessionImportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量导入多行 Pyrogram Session String：账号名 | SessionString | 可选代理 | 可选#标签 | 可选备注"""
    del current_user
    import re
    from backend.services.proxy_pool import auto_assign_proxies
    from backend.utils.tg_session import set_account_profile

    lines = [
        ln.strip()
        for ln in str(request.text or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        raise HTTPException(status_code=400, detail="未检测到有效的导入行")

    svc = get_telegram_service()
    imported: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    for line_no, raw_line in enumerate(lines[:100], start=1):
        sep = "|" if "|" in raw_line else ("\t" if "\t" in raw_line else None)
        if sep is None:
            errors.append(f"第 {line_no} 行格式无效（需使用 | 或 Tab 分隔账号名与 Session）")
            continue
        parts = [p.strip() for p in raw_line.split(sep)]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            errors.append(f"第 {line_no} 行缺少账号名或 Session")
            continue

        acc_name = parts[0]
        sess_str = parts[1]
        proxy_val: Optional[str] = None
        tags: list[str] = []
        remark_val: Optional[str] = None

        for extra in parts[2:]:
            if not extra:
                continue
            if extra.startswith("#") or ("," in extra and all(t.strip().startswith("#") for t in extra.split(",") if t.strip())):
                for raw_tg in re.split(r"[,，\s]+", extra):
                    clean_tg = raw_tg.strip().lstrip("#")[:24]
                    if clean_tg and clean_tg not in tags:
                        tags.append(clean_tg)
            elif "://" in extra and proxy_val is None:
                proxy_val = extra
            elif remark_val is None:
                remark_val = extra

        try:
            svc.import_account_session_string(
                account_name=acc_name,
                session_string=sess_str,
                remark=remark_val,
                proxy=proxy_val,
                overwrite=request.overwrite,
            )
            if tags:
                try:
                    set_account_profile(acc_name, tags=tags)
                except Exception:
                    pass
            imported.append(acc_name)
        except ValueError as exc:
            err_txt = str(exc)
            if "已存在" in err_txt or "exists" in err_txt.lower():
                skipped.append(acc_name)
            else:
                errors.append(f"第 {line_no} 行 ({acc_name}) 导入失败: {redact_sensitive_text(err_txt)[:80]}")
        except Exception:
            errors.append(f"第 {line_no} 行 ({acc_name}) 导入失败：Session 无效或存储错误")

    proxy_assigned_count = 0
    proxy_note = ""
    if request.auto_assign_proxy and imported:
        try:
            pa = auto_assign_proxies(db, account_names=imported)
            proxy_assigned_count = int(pa.get("assigned_count", 0))
        except ValueError as exc:
            proxy_note = redact_sensitive_text(str(exc))

    return {
        "imported_count": len(imported),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "imported": imported,
        "skipped": skipped,
        "errors": errors[:20],
        "proxy_assigned_count": proxy_assigned_count,
        "proxy_note": proxy_note,
    }


@router.post("/import-session", response_model=SessionStringImportResponse)
def import_account_session(
    request: SessionStringImportRequest,
    current_user: User = Depends(get_current_user),
):
    """通过 Pyrogram Session String 直接导入账号"""
    del current_user
    try:
        acc = get_telegram_service().import_account_session_string(
            account_name=request.account_name,
            session_string=request.session_string,
            remark=request.remark,
            proxy=request.proxy,
            overwrite=request.overwrite,
        )
        return SessionStringImportResponse(
            success=True,
            message="账号导入成功",
            account=AccountInfo(**acc),
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"导入账号失败: {redact_sensitive_text(str(e))}",
        )


@router.get("/{account_name}/session-string", response_model=SessionStringExportResponse)
def export_account_session(
    account_name: str,
    current_user: User = Depends(get_current_user),
):
    """出于安全策略，永久禁止通过 API 导出账号 Session String"""
    del account_name, current_user
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="出于安全策略，系统已禁止导出账号凭据信息",
    )


@router.delete("/{account_name}", response_model=DeleteAccountResponse)
async def delete_account(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """
    删除账号（删除 session 文件）

    注意：删除后无法恢复，需要重新登录
    """
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
        success = await get_telegram_service().delete_account(account_name)

        if success:
            return DeleteAccountResponse(
                success=True, message=f"账号 {account_name} 已删除"
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"账号 {account_name} 不存在",
            )

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"删除账号失败: {redact_sensitive_text(str(e))}",
        )


@router.get("/{account_name}/exists")
def check_account_exists(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """检查账号是否存在"""
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    exists = get_telegram_service().account_exists(account_name)
    return {"exists": exists, "account_name": account_name}


@router.post("/{account_name}/spambot-check")
async def trigger_account_spambot_check(
    account_name: str,
    http_request: Request,
    current_user: User = Depends(get_current_user),
):
    """向 @SpamBot 探测账号双向限制状态并保存结果"""
    del current_user
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    _apply_rate_limit(
        "accounts.spambot_check",
        http_request,
        "SpamBot 检测过于频繁，请稍后再试",
        account_name,
        max_attempts=6,
        window_seconds=300,
        block_seconds=300,
    )
    from backend.services.anti_ban import check_account_spambot

    return await check_account_spambot(account_name)


@router.post("/{account_name}/unquarantine")
def unquarantine_account(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """手动解除账号自动熔断隔离并清零连续失败计数"""
    del current_user
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))
    from backend.utils.tg_session import clear_account_quarantine

    clear_account_quarantine(account_name)
    return {"ok": True, "account_name": account_name}


def _lookup_avatar_cache(
    avatar_cache_dir: Path, account_name: str, ttl_seconds: int = 604800
) -> tuple[str, Path, Path]:
    """Check local avatar cache synchronously (intended for asyncio.to_thread)."""
    import time

    base_dir = avatar_cache_dir.resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    cache_file = (base_dir / f"{account_name}.jpg").resolve()
    no_avatar_marker = (base_dir / f"{account_name}.no_avatar").resolve()
    if cache_file.parent != base_dir or no_avatar_marker.parent != base_dir:
        raise ValueError("Invalid avatar cache path")
    now = time.time()

    if no_avatar_marker.exists():
        if now - no_avatar_marker.stat().st_mtime < ttl_seconds:
            return "no_avatar", cache_file, no_avatar_marker
        no_avatar_marker.unlink(missing_ok=True)

    if cache_file.exists():
        if now - cache_file.stat().st_mtime < ttl_seconds:
            return "hit", cache_file, no_avatar_marker

    return "miss", cache_file, no_avatar_marker


def _persist_avatar_cache(cache_file: Path, no_avatar_marker: Path, avatar_bytes: Optional[bytes]) -> bool:
    if avatar_bytes:
        cache_file.write_bytes(avatar_bytes)
        no_avatar_marker.unlink(missing_ok=True)
        return True
    no_avatar_marker.write_text("")
    return False


@router.get("/{account_name}/avatar")
async def get_account_avatar(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """获取账号 Telegram 头像（带本地缓存）"""
    from fastapi.responses import FileResponse, Response
    from backend.core.config import get_settings

    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    service = get_telegram_service()
    if not await asyncio.to_thread(service.account_exists, account_name):
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    settings = get_settings()
    avatar_cache_dir = settings.resolve_workdir() / "avatars"
    avatar_headers = {"Cache-Control": "private, max-age=3600"}

    cache_state, cache_file, no_avatar_marker = await asyncio.to_thread(
        _lookup_avatar_cache, avatar_cache_dir, account_name
    )
    if cache_state == "no_avatar":
        return Response(status_code=status.HTTP_204_NO_CONTENT, headers=avatar_headers)
    if cache_state == "hit":
        return FileResponse(cache_file, media_type="image/jpeg", headers=avatar_headers)

    # 尝试下载头像
    try:
        avatar_bytes = await service.download_account_avatar(account_name)
        if avatar_bytes:
            await asyncio.to_thread(_persist_avatar_cache, cache_file, no_avatar_marker, avatar_bytes)
            return Response(
                content=avatar_bytes,
                media_type="image/jpeg",
                headers=avatar_headers,
            )
        await asyncio.to_thread(_persist_avatar_cache, cache_file, no_avatar_marker, None)
    except Exception:
        if await asyncio.to_thread(cache_file.exists):
            return FileResponse(cache_file, media_type="image/jpeg", headers=avatar_headers)
        await asyncio.to_thread(_persist_avatar_cache, cache_file, no_avatar_marker, None)

    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=avatar_headers)


@router.patch("/{account_name}", response_model=AccountUpdateResponse)
async def update_account(
    account_name: str,
    request: AccountUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    """
    更新账号备注/代理（不影响登录状态）
    """
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
        if request.new_account_name:
            validate_storage_name(request.new_account_name, field_name="new_account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    service = get_telegram_service()
    accounts = await asyncio.to_thread(service.list_accounts, True)
    current_account = next(
        (
            acc
            for acc in accounts
            if str(acc.get("name") or "").strip().lower() == account_name.strip().lower()
        ),
        None,
    )
    if not current_account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Account {account_name} not found",
        )

    try:
        if request.proxy is not None and request.proxy.strip():
            from urllib.parse import urlparse

            try:
                parsed_px = urlparse(request.proxy.strip())
                px_scheme = (parsed_px.scheme or "").lower()
                if px_scheme not in ("http", "https", "socks5", "socks5h", "socks4") or not parsed_px.hostname:
                    raise ValueError("代理格式无效，仅支持 http / https / socks5 / socks4://host:port")
            except ValueError as px_err:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="代理格式无效，仅支持 http / https / socks5 / socks4://host:port",
                ) from px_err
        from backend.utils.tg_session import set_account_profile

        actual_account_name = str(current_account.get("name") or account_name).strip()
        target_account_name = (
            request.new_account_name.strip()
            if isinstance(request.new_account_name, str) and request.new_account_name.strip()
            else actual_account_name
        )
        renamed = target_account_name != actual_account_name
        if renamed:
            target_account_name = await service.rename_account(
                actual_account_name,
                target_account_name,
            )

        await asyncio.to_thread(
            set_account_profile,
            target_account_name,
            remark=request.remark,
            proxy=request.proxy,
            tags=request.tags,
        )

        if renamed:
            from backend.scheduler import sync_jobs

            await sync_jobs()

        try:
            from backend.services.keyword_monitor import get_keyword_monitor_service

            await get_keyword_monitor_service().restart_from_tasks()
        except Exception:
            pass

        refreshed_accounts = await asyncio.to_thread(service.list_accounts, True)
        updated = next(
            (
                acc
                for acc in refreshed_accounts
                if acc.get("name") == target_account_name
            ),
            None,
        )
        if not updated:
            raise ValueError("账号信息更新后未找到对应账号")

        return AccountUpdateResponse(
            success=True,
            message="Account updated",
            account=AccountInfo(**updated),
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=redact_sensitive_text(str(e)),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"更新账号信息失败: {redact_sensitive_text(str(e))}",
        )

class AccountLogItem(BaseModel):
    """账号日志项"""

    id: int
    account_name: str
    task_name: str
    message: str
    summary: Optional[str] = None
    bot_message: Optional[str] = None
    success: bool
    created_at: str


def _extract_last_bot_message(item: dict) -> str:
    stored = str(item.get("last_target_message") or "").strip()
    if stored:
        return stored
    return extract_last_target_message(item.get("flow_logs"))


class ClearAccountLogsResponse(BaseModel):
    """清理账号日志响应"""

    success: bool
    cleared: int
    message: str
    code: Optional[str] = None


class AccountVarsRequest(BaseModel):
    vars: dict[str, str] = Field(default_factory=dict)


@router.get("/{account_name}/vars")
def get_account_custom_vars(
    account_name: str,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.utils.tg_session import get_account_vars

    try:
        safe_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc
    return {"account_name": safe_name, "vars": get_account_vars(safe_name)}


@router.put("/{account_name}/vars")
def update_account_custom_vars(
    account_name: str,
    payload: AccountVarsRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.utils.tg_session import get_account_vars, set_account_profile

    try:
        safe_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(exc))) from exc
    if not get_telegram_service().account_exists(safe_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Account {safe_name} not found",
        )
    if len(payload.vars) > 100 or any(
        len(str(k)) > 64 or len(str(v)) > 1000 for k, v in payload.vars.items()
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="自定义变量数量或长度超出限制（最多 100 项，键<=64，值<=1000）",
        )
    set_account_profile(safe_name, vars=payload.vars)
    get_telegram_service().list_accounts(force_refresh=True)
    return {"ok": True, "account_name": safe_name, "vars": get_account_vars(safe_name)}


@router.post("/batch-tags")
def batch_update_account_tags(
    payload: AccountBatchTagsRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.utils.tg_session import (
        get_account_profile,
        normalize_account_tags,
        set_account_profile,
    )

    mode = str(payload.mode or "add").strip().lower()
    if mode not in ("add", "set", "remove"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="INVALID_TAG_MODE")

    incoming = normalize_account_tags(payload.tags)
    service = get_telegram_service()
    existing_names = {a.get("name") for a in service.list_accounts(force_refresh=True)}
    updated_count = 0
    for raw_name in payload.account_names or []:
        try:
            acc_name = validate_storage_name(raw_name, field_name="account_name")
        except ValueError:
            continue
        if acc_name not in existing_names:
            continue
        cur = get_account_profile(acc_name).get("tags") or []
        if mode == "set":
            next_tags = incoming
        elif mode == "remove":
            rem_low = {t.lower() for t in incoming}
            next_tags = [t for t in cur if t.lower() not in rem_low]
        else:
            next_tags = normalize_account_tags([*cur, *incoming])
        set_account_profile(acc_name, tags=next_tags)
        updated_count += 1

    service.list_accounts(force_refresh=True)
    return {"ok": True, "updated": updated_count}


@router.post("/batch-proxy")
def batch_update_account_proxy(
    payload: AccountBatchProxyRequest,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from urllib.parse import urlparse
    from backend.utils.tg_session import set_account_profile

    clean_proxy = (payload.proxy or "").strip() or None
    if clean_proxy:
        try:
            parsed = urlparse(clean_proxy)
            scheme = (parsed.scheme or "").lower()
            host = parsed.hostname
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="代理格式无效，仅支持 http / https / socks5 / socks4://host:port",
            ) from exc
        if scheme not in ("http", "https", "socks5", "socks5h", "socks4") or not host:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="代理格式无效，仅支持 http / https / socks5 / socks4://host:port",
            )

    service = get_telegram_service()
    existing_names = {a.get("name") for a in service.list_accounts(force_refresh=True)}
    updated_count = 0
    for raw_name in payload.account_names or []:
        try:
            acc_name = validate_storage_name(raw_name, field_name="account_name")
        except ValueError:
            continue
        if acc_name not in existing_names:
            continue
        set_account_profile(acc_name, proxy=clean_proxy or "")
        updated_count += 1

    service.list_accounts(force_refresh=True)
    return {"ok": True, "updated": updated_count}


@router.get("/diagnostics", response_model=dict[str, AccountDiagnosticItem])
def get_accounts_diagnostics(current_user: User = Depends(get_current_user)):
    """Lightweight zero-network per-account diagnostics (bound tasks, 7-day success rate, proxy, session size)."""
    del current_user
    from datetime import datetime, timedelta
    from urllib.parse import urlparse
    from backend.services.sign_tasks import get_sign_task_service
    from backend.services.workflows import get_workflow_service

    service = get_telegram_service()
    accounts = service.list_accounts()
    workflows = []
    try:
        workflows = get_workflow_service().list_workflows()
    except Exception:
        workflows = []

    cutoff_iso = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    recent_logs: list[dict] = []
    try:
        recent_logs.extend(
            get_workflow_service().get_unified_history_logs(
                limit=600, include_flow_logs=False
            )
            or []
        )
    except Exception:
        pass
    try:
        recent_logs.extend(get_sign_task_service().get_filtered_history_logs(limit=600) or [])
    except Exception:
        pass

    runs_by_acc: dict[str, dict[str, int]] = {}
    for entry in recent_logs:
        acc = str(entry.get("account_name") or "").strip()
        ts = str(entry.get("time") or "")[:10]
        if not acc or (ts and ts < cutoff_iso):
            continue
        bucket = runs_by_acc.setdefault(acc, {"ok": 0, "fail": 0})
        if bool(entry.get("success", False)):
            bucket["ok"] += 1
        else:
            bucket["fail"] += 1

    # Pre-index enabled workflow bindings once to avoid repeated parsing per account
    parsed_wf_bindings: list[tuple[bool, set[str], set[str]]] = []
    for wf in workflows:
        if wf.get("enabled") is False:
            continue
        has_wildcard = False
        direct_names: set[str] = set()
        tag_names: set[str] = set()
        for b in wf.get("account_names") or []:
            bs = str(b or "").strip()
            if not bs:
                continue
            if bs == "*":
                has_wildcard = True
                break
            if bs.lower().startswith("@tag:"):
                tag = bs[5:].strip().lower()
                if tag:
                    tag_names.add(tag)
            else:
                direct_names.add(bs)
        parsed_wf_bindings.append((has_wildcard, direct_names, tag_names))

    sess_dir = getattr(service, "session_dir", None) or getattr(service, "sessions_dir", None)
    sess_dir_path = Path(sess_dir) if sess_dir is not None else None

    proxy_health_map: dict[str, tuple[int, bool]] = {}
    try:
        from backend.core.database import get_session_local
        from backend.models.proxy_node import ProxyNode
        from backend.services.proxy_pool import compute_proxy_health, decrypt_proxy_url

        _pdb = get_session_local()()
        try:
            for pnode in _pdb.query(ProxyNode).all():
                dec = decrypt_proxy_url(str(pnode.url or ""))
                if not dec:
                    continue
                hscore, _srate, hdeg = compute_proxy_health(pnode)
                proxy_health_map[dec] = (hscore, bool(hdeg or not pnode.enabled))
        finally:
            _pdb.close()
    except Exception:
        pass

    result: dict[str, AccountDiagnosticItem] = {}
    for acc in accounts:
        name = str(acc.get("name") or "")
        if not name:
            continue
        acc_tags_low = {str(t).strip().lower() for t in (acc.get("tags") or []) if str(t).strip()}

        # Count bound workflows (direct, wildcard "*", or @tag:<tag>)
        bound = 0
        for has_wildcard, direct_names, tag_names in parsed_wf_bindings:
            if has_wildcard or name in direct_names or (tag_names and not acc_tags_low.isdisjoint(tag_names)):
                bound += 1

        stats = runs_by_acc.get(name) or {"ok": 0, "fail": 0}
        total_runs = stats["ok"] + stats["fail"]
        rate = int(round((stats["ok"] / total_runs) * 100)) if total_runs > 0 else None

        raw_proxy = str(acc.get("proxy") or "").strip()
        proxy_label = ""
        if raw_proxy:
            try:
                p = urlparse(raw_proxy)
                proxy_label = f"{p.scheme}://{p.hostname}:{p.port}" if p.port else f"{p.scheme}://{p.hostname}"
            except Exception:
                proxy_label = "proxy"

        size_kb = 0.0
        raw_size = acc.get("size")
        if isinstance(raw_size, (int, float)) and raw_size > 0:
            size_kb = round(float(raw_size) / 1024.0, 1)
        elif sess_dir_path is not None:
            try:
                sess_path = sess_dir_path / f"{name}.session"
                if not sess_path.exists():
                    sess_path = sess_dir_path / f"{name}.session_string"
                if sess_path.exists():
                    size_kb = round(sess_path.stat().st_size / 1024.0, 1)
            except Exception:
                pass

        proxy_health_score: Optional[int] = None
        proxy_degraded = False
        if raw_proxy and raw_proxy in proxy_health_map:
            proxy_health_score, proxy_degraded = proxy_health_map[raw_proxy]

        warnings: list[str] = []
        if acc.get("needs_relogin") or acc.get("status") == "invalid":
            warnings.append("登录已失效需重登")
        if total_runs >= 3 and rate is not None and rate < 60:
            warnings.append(f"近 7 天成功率偏低 ({rate}%)")
        if bound == 0:
            warnings.append("暂未绑定启用任务")
        if proxy_degraded:
            warnings.append("proxy_degraded")

        result[name] = AccountDiagnosticItem(
            account_name=name,
            bound_workflows=bound,
            recent_runs=total_runs,
            recent_success=stats["ok"],
            recent_failed=stats["fail"],
            success_rate=rate,
            has_proxy=bool(raw_proxy),
            proxy_label=proxy_label,
            proxy_health_score=proxy_health_score,
            proxy_degraded=proxy_degraded,
            session_size_kb=size_kb,
            warnings=warnings,
        )

    return result


@router.post("/logs/clear", response_model=ClearAccountLogsResponse)
def clear_recent_account_logs(current_user: User = Depends(get_current_user)):
    """清理全部最近任务执行日志"""
    try:
        from backend.services.sign_tasks import get_sign_task_service

        result = get_sign_task_service().clear_all_history_logs()
        cleared = int(result.get("removed_entries", 0))
        try:
            from backend.services.workflows import get_workflow_service

            cleared += get_workflow_service().clear_all_history_logs()
        except Exception:
            pass
        return ClearAccountLogsResponse(
            success=True,
            cleared=cleared,
            message="All logs cleared",
            code="LOGS_CLEARED",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="CLEAR_LOGS_FAILED",
        )


@router.get("/{account_name}/logs", response_model=list[AccountLogItem])
def get_account_logs(
    account_name: str, limit: int = 100, current_user: User = Depends(get_current_user)
):
    """获取账号的任务执行历史日志"""
    from backend.services.sign_tasks import get_sign_task_service

    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    if limit < 1:
        limit = 1
    if limit > 200:
        limit = 200

    history = get_sign_task_service().get_account_history_logs(account_name)
    try:
        from backend.services.workflows import get_workflow_service

        wf_history = get_workflow_service().get_unified_history_logs(
            account_name=account_name,
            limit=limit,
            include_flow_logs=False,
        )
        if wf_history:
            history = sorted(
                [*history, *wf_history],
                key=lambda item: str(item.get("time") or ""),
                reverse=True,
            )
    except Exception:
        pass

    logs = []
    for i, item in enumerate(history[:limit]):
        logs.append(
            AccountLogItem(
                id=i + 1,
                account_name=account_name,
                task_name=item.get("task_name", "未知任务"),
                message=redact_sensitive_text(
                    str(item.get("message") or ("执行成功" if item.get("success") else "执行失败"))
                ),
                success=item.get("success", False),
                created_at=item.get("time", ""),
            )
        )

    for idx, item in enumerate(history[:limit]):
        if idx >= len(logs):
            break
        task_name = logs[idx].task_name or "Unknown Task"
        success = bool(logs[idx].success)
        logs[idx].summary = f"Task: {task_name} {'success' if success else 'failed'}"
        logs[idx].bot_message = redact_sensitive_text(_extract_last_bot_message(item)) or None

    return logs


@router.post("/{account_name}/logs/clear", response_model=ClearAccountLogsResponse)
def clear_account_logs(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """清理账号的历史日志"""
    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    if not get_telegram_service().account_exists(account_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="ACCOUNT_NOT_FOUND",
        )
    try:
        from backend.services.sign_tasks import get_sign_task_service

        result = get_sign_task_service().clear_account_history_logs(account_name)
        return ClearAccountLogsResponse(
            success=True,
            cleared=result.get("removed_entries", 0),
            message="Logs cleared",
            code="LOGS_CLEARED",
        )
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="CLEAR_LOGS_FAILED",
        )


@router.get("/{account_name}/logs/export")
def export_account_logs(
    account_name: str, current_user: User = Depends(get_current_user)
):
    """导出账号日志为 txt 文件"""
    import re
    from fastapi.responses import Response

    from backend.services.sign_tasks import get_sign_task_service

    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=redact_sensitive_text(str(e)))

    history = get_sign_task_service().get_account_history_logs(account_name)
    try:
        from backend.services.workflows import get_workflow_service

        wf_history = get_workflow_service().get_unified_history_logs(
            account_name=account_name,
            limit=500,
            include_flow_logs=False,
        )
        if wf_history:
            history = sorted(
                [*history, *wf_history],
                key=lambda item: str(item.get("time") or ""),
                reverse=True,
            )
    except Exception:
        pass

    lines = [f"Account Logs for: {account_name}\n", "=" * 40 + "\n\n"]
    for item in history[:1000]:
        time_str = str(item.get("time") or "").replace("T", " ")[:19]
        run_status = "SUCCESS" if item.get("success") else "FAILED"
        lines.append(f"[{time_str}] Task: {item.get('task_name')} | Status: {run_status}\n")
        if item.get("message"):
            lines.append(f"Message: {item.get('message')}\n")
        lines.append("-" * 20 + "\n")
    content = redact_sensitive_text("".join(lines))

    safe_name = re.sub(r"[^a-zA-Z0-9_\-\.]", "_", account_name) or "account"
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}_logs.txt"'
        },
    )


@router.get("/{account_name}/chats")
async def get_account_chats_route(
    account_name: str,
    force_refresh: bool = False,
    current_user: User = Depends(get_current_user),
):
    del current_user
    from backend.services.sign_tasks import get_sign_task_service

    try:
        account_name = validate_storage_name(account_name, field_name="account_name")
        return await get_sign_task_service().get_account_chats(
            account_name,
            force_refresh=force_refresh,
        )
    except ValueError as e:
        detail = str(e)
        if (
            "登录已失效" in detail
            or "session_string" in detail
            or "Session 文件不存在" in detail
        ):
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"detail": detail, "code": "ACCOUNT_SESSION_INVALID"},
            )
        raise HTTPException(status_code=400, detail=detail)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"获取对话列表失败: {redact_sensitive_text(str(e))}")
