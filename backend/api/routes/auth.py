from __future__ import annotations

import hmac
import logging
import os
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core import auth as auth_core
from backend.core.auth import (
    authenticate_user,
    clear_totp_replay_state,
    consume_totp_recovery_code,
    create_access_token,
    encrypt_totp_secret,
    get_token_jti,
    issue_ws_ticket,
    list_active_sessions,
    oauth2_scheme,
    register_active_session,
    revoke_all_user_tokens,
    revoke_session_by_jti,
    revoke_token,
    verify_totp,
)
from backend.utils.secret_box import is_encrypted_secret
from backend.core.database import get_db
from backend.core.rate_limit import (
    compose_rate_limit_key,
    get_client_identifier,
    get_rate_limiter,
)
from backend.models.login_log import LoginLog
from backend.models.user import User
from backend.schemas.auth import LoginRequest, TokenResponse, UserOut

router = APIRouter()
logger = logging.getLogger("backend.auth")
rate_limiter = get_rate_limiter()

LOGIN_RATE_LIMIT_DETAIL = "Too many login attempts. Please try again later."
RESET_TOTP_RATE_LIMIT_DETAIL = (
    "Too many TOTP reset attempts. Please try again later."
)


def _resolve_request_ip(request: Request) -> str:
    """Resolve client IP safely (only trusting X-Forwarded-For/X-Real-IP from trusted proxy peers)."""
    resolved = get_client_identifier(request)
    if resolved and resolved != "unknown":
        return resolved
    if request.client and request.client.host:
        return request.client.host
    return ""


def _append_login_log(
    db: Session,
    *,
    username: str,
    request: Request,
    success: bool,
    detail: str,
) -> None:
    try:
        db.add(
            LoginLog(
                username=(username or "").strip() or "unknown",
                ip_address=_resolve_request_ip(request) or None,
                user_agent=(request.headers.get("user-agent", "") or "").strip()[:255] or None,
                detail=(detail or "").strip()[:255] or None,
                success=success,
            )
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("Failed to persist login log: %s", exc)


class ResetTOTPRequest(BaseModel):
    """重置 TOTP 请求"""

    username: str
    password: str
    emergency_key: Optional[str] = None


class ResetTOTPResponse(BaseModel):
    """重置 TOTP 响应"""

    success: bool
    message: str


class LoginMethodsResponse(BaseModel):
    telegram_login_enabled: bool = False
    passkey_enabled: bool = False
    preferred_login_method: str = "password"


class PasskeyItemResponse(BaseModel):
    id: int
    name: str
    device_name: str
    alg: int
    created_at: str
    last_used_at: Optional[str] = None


class PasskeyListResponse(BaseModel):
    passkeys: list[PasskeyItemResponse]


class PasskeyRegisterOptionsResponse(BaseModel):
    challenge_id: str
    publicKey: dict


class PasskeyRegisterVerifyBody(BaseModel):
    challenge_id: str = Field(..., pattern=r"^[0-9a-fA-F]{32}$")
    name: Optional[str] = Field(default="", max_length=80)
    id: str = Field(..., min_length=1, max_length=512)
    clientDataJSON: str = Field(..., min_length=1, max_length=8192)
    attestationObject: str = Field(..., min_length=1, max_length=32768)
    transports: Optional[list[str]] = None


class PasskeyLoginOptionsBody(BaseModel):
    username: Optional[str] = Field(default=None, max_length=100)


class PasskeyLoginVerifyBody(BaseModel):
    challenge_id: str = Field(..., pattern=r"^[0-9a-fA-F]{32}$")
    id: str = Field(..., min_length=1, max_length=512)
    clientDataJSON: str = Field(..., min_length=1, max_length=8192)
    authenticatorData: str = Field(..., min_length=1, max_length=8192)
    signature: str = Field(..., min_length=1, max_length=4096)
    temporary: bool = False


class TelegramLoginRequestBody(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    temporary: bool = True


class TelegramLoginRequestResponse(BaseModel):
    request_id: str
    poll_secret: str
    verify_code: str
    expires_in: int
    message: str


class TelegramLoginPollBody(BaseModel):
    request_id: str = Field(..., pattern=r"^[0-9a-fA-F]{32}$")
    poll_secret: str = Field(..., pattern=r"^[0-9a-fA-F]{64}$")


class TelegramLoginPollResponse(BaseModel):
    status: str
    remaining_seconds: int = 0
    access_token: Optional[str] = None
    token_type: Optional[str] = None


class TelegramLoginCancelResponse(BaseModel):
    success: bool = True


@router.get("/login-methods", response_model=LoginMethodsResponse)
def get_login_methods(db: Session = Depends(get_db)):
    """公开查询当前启用的免密登录能力（不含任何凭据）。"""
    from backend.models.passkey_credential import PasskeyCredential
    from backend.services.config import get_config_service
    from backend.services.tg_login import get_tg_login_service

    tg_enabled = get_tg_login_service().is_telegram_login_available()
    passkey_enabled = db.query(PasskeyCredential.id).first() is not None
    pref = str(get_config_service().get_global_settings().get("preferred_login_method") or "password").strip().lower()
    if pref == "telegram" and not tg_enabled:
        pref = "password"
    elif pref == "passkey" and not passkey_enabled:
        pref = "password"
    elif pref not in ("password", "passkey", "telegram"):
        pref = "password"
    return LoginMethodsResponse(
        telegram_login_enabled=tg_enabled,
        passkey_enabled=passkey_enabled,
        preferred_login_method=pref,
    )


@router.post("/passkey/login/options", response_model=PasskeyRegisterOptionsResponse)
def passkey_login_options(
    payload: Optional[PasskeyLoginOptionsBody] = None,
    request: Request = None,  # type: ignore[assignment]
    db: Session = Depends(get_db),
):
    from backend.services.passkey import get_passkey_service, resolve_webauthn_origin_and_rp_id

    rate_limiter.hit(
        scope="auth.passkey.options",
        key=_resolve_request_ip(request) or "unknown",
        max_attempts=20,
        window_seconds=300,
        block_seconds=300,
        detail=LOGIN_RATE_LIMIT_DETAIL,
    )
    try:
        origin, rp_id = resolve_webauthn_origin_and_rp_id(request)
        opts = get_passkey_service().create_authentication_options(
            db,
            username=payload.username if payload else None,
            origin=origin,
            rp_id=rp_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PasskeyRegisterOptionsResponse(**opts)


@router.post("/passkey/login/verify", response_model=TokenResponse)
def passkey_login_verify(
    payload: PasskeyLoginVerifyBody,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    from backend.services.config import get_config_service
    from backend.services.passkey import get_passkey_service
    from backend.services.tg_login import clamp_temp_session_minutes, parse_device_name

    ip_key = _resolve_request_ip(request) or "unknown"
    try:
        rate_limiter.hit(
            scope="auth.passkey.login",
            key=ip_key,
            max_attempts=10,
            window_seconds=300,
            block_seconds=600,
            detail=LOGIN_RATE_LIMIT_DETAIL,
        )
    except HTTPException:
        _append_login_log(db, username="passkey", request=request, success=False, detail="PASSKEY_RATE_LIMITED")
        raise

    try:
        user, _cred = get_passkey_service().verify_authentication(
            db,
            challenge_id=payload.challenge_id,
            credential_id=payload.id,
            client_data_b64=payload.clientDataJSON,
            authenticator_data_b64=payload.authenticatorData,
            signature_b64=payload.signature,
        )
    except ValueError as exc:
        _append_login_log(db, username="passkey", request=request, success=False, detail="PASSKEY_INVALID")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    rate_limiter.reset("auth.passkey.login", ip_key)
    config_settings = get_config_service().get_global_settings()
    is_temp = bool(payload.temporary)
    temp_minutes = clamp_temp_session_minutes(config_settings.get("telegram_login_temp_minutes"))
    access_token = create_access_token(
        data={"sub": user.username},
        expires_delta=timedelta(minutes=temp_minutes) if is_temp else None,
        password_hash=user.password_hash,
    )
    device_name = parse_device_name(request.headers.get("user-agent", ""))
    register_active_session(
        access_token,
        username=user.username,
        ip_address=ip_key,
        device_name=device_name,
        login_method="passkey",
        is_temporary=is_temp,
    )
    try:
        from backend.services.push_notifications import send_login_notification

        background_tasks.add_task(
            send_login_notification,
            config_settings,
            username=user.username,
            ip_address=ip_key,
            device_name=device_name,
            login_method="passkey",
            is_temporary=is_temp,
            temp_minutes=temp_minutes,
        )
    except Exception as exc:
        logger.warning("Failed to queue Passkey login notification: %s", exc)
    _append_login_log(
        db,
        username=user.username,
        request=request,
        success=True,
        detail="PASSKEY_LOGIN_SUCCESS_TEMP" if is_temp else "PASSKEY_LOGIN_SUCCESS",
    )
    return TokenResponse(access_token=access_token)


@router.get("/passkeys", response_model=PasskeyListResponse)
def list_user_passkeys(
    current_user: User = Depends(auth_core.get_current_user),
    db: Session = Depends(get_db),
):
    from backend.services.passkey import get_passkey_service

    rows = get_passkey_service().list_credentials(db, int(current_user.id))
    return PasskeyListResponse(
        passkeys=[
            PasskeyItemResponse(
                id=int(r.id),
                name=str(r.name),
                device_name=str(r.device_name),
                alg=int(r.alg),
                created_at=r.created_at.isoformat() if r.created_at else "",
                last_used_at=r.last_used_at.isoformat() if r.last_used_at else None,
            )
            for r in rows
        ]
    )


@router.post("/passkey/register/options", response_model=PasskeyRegisterOptionsResponse)
def passkey_register_options(
    request: Request,
    current_user: User = Depends(auth_core.get_current_user),
    db: Session = Depends(get_db),
):
    from backend.services.passkey import get_passkey_service, resolve_webauthn_origin_and_rp_id

    try:
        origin, rp_id = resolve_webauthn_origin_and_rp_id(request)
        opts = get_passkey_service().create_registration_options(
            db, current_user, origin=origin, rp_id=rp_id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PasskeyRegisterOptionsResponse(**opts)


@router.post("/passkey/register/verify", response_model=PasskeyItemResponse)
def passkey_register_verify(
    payload: PasskeyRegisterVerifyBody,
    request: Request,
    current_user: User = Depends(auth_core.get_current_user),
    db: Session = Depends(get_db),
):
    from backend.services.passkey import get_passkey_service
    from backend.services.tg_login import parse_device_name

    try:
        row = get_passkey_service().verify_and_save_registration(
            db,
            current_user,
            challenge_id=payload.challenge_id,
            name=str(payload.name or "").strip(),
            device_name=parse_device_name(request.headers.get("user-agent", "")),
            credential_id=payload.id,
            client_data_b64=payload.clientDataJSON,
            attestation_obj_b64=payload.attestationObject,
            transports=payload.transports,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return PasskeyItemResponse(
        id=int(row.id),
        name=str(row.name),
        device_name=str(row.device_name),
        alg=int(row.alg),
        created_at=row.created_at.isoformat() if row.created_at else "",
        last_used_at=row.last_used_at.isoformat() if row.last_used_at else None,
    )


@router.delete("/passkeys/{cred_id}")
def delete_user_passkey(
    cred_id: int,
    current_user: User = Depends(auth_core.get_current_user),
    db: Session = Depends(get_db),
):
    from backend.models.passkey_credential import PasskeyCredential
    from backend.services.config import get_config_service

    row = (
        db.query(PasskeyCredential)
        .filter(PasskeyCredential.id == int(cred_id), PasskeyCredential.user_id == int(current_user.id))
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Passkey 不存在")
    db.delete(row)
    db.commit()

    if db.query(PasskeyCredential.id).first() is None:
        cfg_svc = get_config_service()
        if str(cfg_svc.get_global_settings().get("preferred_login_method") or "password") == "passkey":
            cfg_svc.save_global_settings({"preferred_login_method": "password"})
    return {"success": True, "message": "Passkey 已删除"}


@router.post("/telegram/request", response_model=TelegramLoginRequestResponse)
async def telegram_login_request(
    payload: TelegramLoginRequestBody,
    request: Request,
    db: Session = Depends(get_db),
):
    from backend.services.tg_login import get_tg_login_service

    res = await get_tg_login_service().create_request(
        db,
        username=payload.username,
        ip=_resolve_request_ip(request) or "unknown",
        user_agent=request.headers.get("user-agent", "") or "",
        temporary=payload.temporary,
    )
    if res.get("rate_limited"):
        wait_min = max(1, (int(res.get("wait_seconds") or 60) + 59) // 60)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"请求过于频繁，请 {wait_min} 分钟后再试",
        )
    return TelegramLoginRequestResponse(
        request_id=str(res["request_id"]),
        poll_secret=str(res["poll_secret"]),
        verify_code=str(res["verify_code"]),
        expires_in=int(res["expires_in"]),
        message="若账号匹配且已开启 Telegram 审批登录，请在 Telegram 通知中点击对应数字确认",
    )


@router.post("/telegram/poll", response_model=TelegramLoginPollResponse)
async def telegram_login_poll(
    payload: TelegramLoginPollBody,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    from backend.services.config import get_config_service
    from backend.services.tg_login import clamp_temp_session_minutes, get_tg_login_service

    svc = get_tg_login_service()
    state = svc.poll_request(payload.request_id, payload.poll_secret)
    if not state.get("valid"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="登录请求不存在或已失效",
        )

    if state.get("status") == "pending" and state.get("is_real"):
        await svc.poll_callbacks_on_demand_if_needed(1.5)
        state = svc.poll_request(payload.request_id, payload.poll_secret)

    cur_status = str(state.get("status") or "expired")
    if cur_status == "rejected":
        _append_login_log(
            db,
            username=str(state.get("username") or "unknown"),
            request=request,
            success=False,
            detail="TG_LOGIN_REJECTED",
        )
        return TelegramLoginPollResponse(status="rejected", remaining_seconds=0)

    if cur_status == "approved" and state.get("user_id") is not None:
        user = db.query(User).filter(User.id == int(state["user_id"])).first()
        if not user:
            return TelegramLoginPollResponse(status="rejected", remaining_seconds=0)
        is_temp = bool(state.get("temporary"))
        config_settings = get_config_service().get_global_settings()
        temp_minutes = clamp_temp_session_minutes(
            config_settings.get("telegram_login_temp_minutes")
        )
        access_token = create_access_token(
            data={"sub": user.username},
            expires_delta=timedelta(minutes=temp_minutes) if is_temp else None,
            password_hash=user.password_hash,
        )
        ip_address = _resolve_request_ip(request)
        from backend.services.tg_login import parse_device_name

        device_name = parse_device_name(request.headers.get("user-agent", ""))
        register_active_session(
            access_token,
            username=user.username,
            ip_address=ip_address,
            device_name=device_name,
            login_method="telegram",
            is_temporary=is_temp,
        )
        try:
            from backend.services.push_notifications import send_login_notification

            background_tasks.add_task(
                send_login_notification,
                config_settings,
                username=user.username,
                ip_address=ip_address,
                device_name=device_name,
                login_method="telegram",
                is_temporary=is_temp,
                temp_minutes=temp_minutes,
            )
        except Exception as exc:
            logger.warning("Failed to queue TG login notification: %s", exc)
        _append_login_log(
            db,
            username=user.username,
            request=request,
            success=True,
            detail="TG_LOGIN_SUCCESS_TEMP" if is_temp else "TG_LOGIN_SUCCESS",
        )
        return TelegramLoginPollResponse(
            status="approved",
            remaining_seconds=0,
            access_token=access_token,
            token_type="bearer",
        )

    return TelegramLoginPollResponse(
        status=cur_status,
        remaining_seconds=int(state.get("remaining_seconds") or 0),
    )


@router.post("/telegram/cancel", response_model=TelegramLoginCancelResponse)
def telegram_login_cancel(payload: TelegramLoginPollBody):
    from backend.services.tg_login import get_tg_login_service

    get_tg_login_service().cancel_request(payload.request_id, payload.poll_secret)
    return TelegramLoginCancelResponse(success=True)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    login_key = compose_rate_limit_key(request, payload.username)
    username_key = (payload.username or "").strip().lower() or "unknown"
    try:
        rate_limiter.hit(
            scope="auth.login",
            key=login_key,
            max_attempts=5,
            window_seconds=300,
            block_seconds=900,
            detail=LOGIN_RATE_LIMIT_DETAIL,
        )
        rate_limiter.hit(
            scope="auth.login.user",
            key=username_key,
            max_attempts=12,
            window_seconds=900,
            block_seconds=900,
            detail=LOGIN_RATE_LIMIT_DETAIL,
        )
    except HTTPException:
        _append_login_log(
            db,
            username=payload.username,
            request=request,
            success=False,
            detail="RATE_LIMITED",
        )
        raise
    user = authenticate_user(db, payload.username, payload.password)
    if not user:
        _append_login_log(
            db,
            username=payload.username,
            request=request,
            success=False,
            detail="INVALID_USERNAME_OR_PASSWORD",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )
    used_recovery_code = False
    if user.totp_secret:
        totp_user_key = f"user:{user.id}"
        try:
            rate_limiter.check_blocked(
                scope="auth.login.totp",
                key=totp_user_key,
                detail=LOGIN_RATE_LIMIT_DETAIL,
            )
        except HTTPException:
            _append_login_log(
                db,
                username=user.username,
                request=request,
                success=False,
                detail="TOTP_RATE_LIMITED",
            )
            raise
        totp_ok = bool(
            payload.totp_code
            and verify_totp(
                user.totp_secret,
                payload.totp_code,
                replay_key=f"login:{user.id}",
            )
        )
        if not totp_ok and payload.totp_code:
            recovered, next_hashes = consume_totp_recovery_code(
                user.totp_recovery_codes, payload.totp_code
            )
            if recovered:
                totp_ok = True
                used_recovery_code = True
                user.totp_recovery_codes = next_hashes
        if not totp_ok:
            if payload.totp_code:
                try:
                    rate_limiter.hit(
                        scope="auth.login.totp",
                        key=totp_user_key,
                        max_attempts=6,
                        window_seconds=600,
                        block_seconds=900,
                        detail=LOGIN_RATE_LIMIT_DETAIL,
                    )
                except HTTPException:
                    _append_login_log(
                        db,
                        username=user.username,
                        request=request,
                        success=False,
                        detail="TOTP_RATE_LIMITED",
                    )
                    raise
            _append_login_log(
                db,
                username=user.username,
                request=request,
                success=False,
                detail="TOTP_REQUIRED_OR_INVALID",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="TOTP_REQUIRED_OR_INVALID",
            )
        rate_limiter.reset("auth.login.totp", totp_user_key)
        dirty_user = used_recovery_code
        if not is_encrypted_secret(user.totp_secret):
            user.totp_secret = encrypt_totp_secret(user.totp_secret)
            dirty_user = True
        if dirty_user:
            db.commit()
    rate_limiter.reset("auth.login", login_key)
    rate_limiter.reset("auth.login.user", username_key)
    from backend.services.config import get_config_service
    from backend.services.tg_login import clamp_temp_session_minutes, parse_device_name

    config_settings = get_config_service().get_global_settings()
    is_temp = bool(payload.temporary)
    temp_minutes = clamp_temp_session_minutes(config_settings.get("telegram_login_temp_minutes"))
    access_token = create_access_token(
        data={"sub": user.username},
        expires_delta=timedelta(minutes=temp_minutes) if is_temp else None,
        password_hash=user.password_hash,
    )
    ip_address = _resolve_request_ip(request)
    device_name = parse_device_name(request.headers.get("user-agent", ""))
    register_active_session(
        access_token,
        username=user.username,
        ip_address=ip_address,
        device_name=device_name,
        login_method="password",
        is_temporary=is_temp,
    )
    try:
        from backend.services.push_notifications import send_login_notification

        background_tasks.add_task(
            send_login_notification,
            config_settings,
            username=user.username,
            ip_address=ip_address,
            device_name=device_name,
            login_method="password",
            is_temporary=is_temp,
            temp_minutes=temp_minutes,
        )
    except Exception as exc:
        logger.warning("Failed to queue login notification: %s", exc)
    _append_login_log(
        db,
        username=user.username,
        request=request,
        success=True,
        detail="LOGIN_SUCCESS_RECOVERY_CODE" if used_recovery_code else "LOGIN_SUCCESS",
    )
    return TokenResponse(access_token=access_token)


class LogoutRequest(BaseModel):
    all_sessions: bool = False


class LogoutResponse(BaseModel):
    success: bool
    message: str


class WsTicketResponse(BaseModel):
    ticket: str
    expires_in: int = 30


@router.get("/me", response_model=UserOut)
def me(current_user: User = Depends(auth_core.get_current_user)):
    return current_user


@router.get("/sessions")
def get_active_sessions(
    token: str = Depends(oauth2_scheme),
    current_user: User = Depends(auth_core.get_current_user),
):
    return {
        "sessions": list_active_sessions(
            current_user.username, current_jti=get_token_jti(token)
        )
    }


@router.delete("/sessions/{jti}")
def revoke_single_session(
    jti: str,
    current_user: User = Depends(auth_core.get_current_user),
):
    import re as _re

    clean_jti = str(jti or "").strip().lower()
    if not _re.match(r"^[0-9a-f]{16,64}$", clean_jti):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的会话标识")
    if not revoke_session_by_jti(current_user.username, clean_jti):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在或已失效")
    return {"success": True, "message": "已强制踢下线该设备"}


@router.post("/logout", response_model=LogoutResponse)
def logout(
    payload: Optional[LogoutRequest] = None,
    token: str = Depends(oauth2_scheme),
    current_user: User = Depends(auth_core.get_current_user),
):
    """主动登出并在服务端即时吊销当前 JWT（或该用户的全部历史会话）。"""
    all_sessions = bool(payload and payload.all_sessions)
    if all_sessions:
        revoke_all_user_tokens(current_user.username)
        return LogoutResponse(success=True, message="已注销全部登录会话")
    revoke_token(token)
    return LogoutResponse(success=True, message="已安全退出登录")


@router.post("/ws-ticket", response_model=WsTicketResponse)
def create_ws_ticket(current_user: User = Depends(auth_core.get_current_user)):
    """签发 30 秒一次性 WebSocket 连接票据，避免 JWT 出现在 URL 与反代日志中。"""
    return WsTicketResponse(ticket=issue_ws_ticket(current_user.username), expires_in=30)


@router.post("/reset-totp", response_model=ResetTOTPResponse)
def reset_totp(
    request: ResetTOTPRequest,
    http_request: Request,
    db: Session = Depends(get_db),
):
    """
    应急重置 TOTP 两步验证。
    为了保障双因素认证安全，必须提供正确的密码以及服务端配置的应急密钥 APP_EMERGENCY_RESET_KEY。
    若未配置应急密钥，请在服务器终端使用命令行工具重置：python -m backend.cli reset-totp <username>
    """
    reset_key = compose_rate_limit_key(http_request, request.username)
    rate_limiter.hit(
        scope="auth.reset_totp",
        key=reset_key,
        max_attempts=5,
        window_seconds=600,
        block_seconds=1800,
        detail=RESET_TOTP_RATE_LIMIT_DETAIL,
    )

    configured_emergency_key = (os.getenv("APP_EMERGENCY_RESET_KEY") or "").strip()
    if not configured_emergency_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="出于安全考虑，未配置 APP_EMERGENCY_RESET_KEY 时禁止通过 API 重置两步验证。请登录服务器终端执行 CLI 命令: python -m backend.cli reset-totp <username>",
        )

    provided_emergency_key = (request.emergency_key or "").strip()
    if not provided_emergency_key or not hmac.compare_digest(
        provided_emergency_key, configured_emergency_key
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="应急重置密钥无效",
        )

    user = authenticate_user(db, request.username, request.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误"
        )

    had_totp_enabled = bool(user.totp_secret)
    user.totp_secret = None
    user.totp_recovery_codes = None
    db.commit()
    clear_totp_replay_state(user.id)
    revoke_all_user_tokens(user.username)
    try:
        from backend.api.routes.user import clear_pending_totp_secret

        clear_pending_totp_secret(user.id)
    except Exception:
        pass
    rate_limiter.reset("auth.reset_totp", reset_key)
    rate_limiter.reset("auth.login.totp", f"user:{user.id}")

    if not had_totp_enabled:
        return ResetTOTPResponse(
            success=True,
            message="该用户未启用两步验证，待确认设置已清理",
        )

    return ResetTOTPResponse(success=True, message="两步验证已安全重置，现在可以正常登录")
