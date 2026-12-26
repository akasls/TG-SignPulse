from __future__ import annotations

import io
import time
from dataclasses import dataclass
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

import pyotp
from backend.core.auth import (
    clear_totp_replay_state,
    consume_totp_recovery_code,
    count_totp_recovery_codes,
    create_access_token,
    encrypt_totp_secret,
    generate_totp_recovery_codes,
    get_current_user,
    revoke_all_user_tokens,
    verify_totp,
)
from backend.core.database import get_db
from backend.core.rate_limit import compose_rate_limit_key, get_rate_limiter
from backend.core.security import hash_password, verify_password
from backend.models.user import User

try:
    import qrcode
except Exception:  # pragma: no cover - optional dependency fallback
    qrcode = None

router = APIRouter()
rate_limiter = get_rate_limiter()

_FALLBACK_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
from threading import Lock

_PENDING_TOTP_TTL_SECONDS = 10 * 60
_MAX_PENDING_TOTP = 1024
_pending_totp_lock = Lock()


@dataclass
class PendingTOTPSecret:
    secret: str
    created_at: float


_pending_totp_secrets: dict[int, PendingTOTPSecret] = {}


def _cleanup_expired_pending_totp_secrets(now: Optional[float] = None) -> None:
    current = time.monotonic() if now is None else now
    with _pending_totp_lock:
        expired_user_ids = [
            user_id
            for user_id, entry in _pending_totp_secrets.items()
            if current - entry.created_at >= _PENDING_TOTP_TTL_SECONDS
        ]
        for user_id in expired_user_ids:
            _pending_totp_secrets.pop(user_id, None)


def _set_pending_totp_secret(user_id: int, secret: str) -> None:
    _cleanup_expired_pending_totp_secrets()
    with _pending_totp_lock:
        if len(_pending_totp_secrets) >= _MAX_PENDING_TOTP and user_id not in _pending_totp_secrets:
            overflow = len(_pending_totp_secrets) - _MAX_PENDING_TOTP + 1
            oldest = sorted(
                _pending_totp_secrets.items(), key=lambda kv: kv[1].created_at
            )[:overflow]
            for uid, _ in oldest:
                _pending_totp_secrets.pop(uid, None)
        _pending_totp_secrets[user_id] = PendingTOTPSecret(
            secret=secret,
            created_at=time.monotonic(),
        )


def get_pending_totp_secret(user_id: int) -> Optional[str]:
    _cleanup_expired_pending_totp_secrets()
    with _pending_totp_lock:
        entry = _pending_totp_secrets.get(user_id)
        if entry is None:
            return None
        return entry.secret


def clear_pending_totp_secret(user_id: int) -> None:
    with _pending_totp_lock:
        _pending_totp_secrets.pop(user_id, None)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class ChangePasswordResponse(BaseModel):
    success: bool
    message: str
    access_token: Optional[str] = None


class ChangeUsernameRequest(BaseModel):
    new_username: str
    password: str


class ChangeUsernameResponse(BaseModel):
    success: bool
    message: str
    access_token: Optional[str] = None


class EnableTOTPRequest(BaseModel):
    totp_code: str


class EnableTOTPResponse(BaseModel):
    success: bool
    message: str
    recovery_codes: list[str] = []
    access_token: Optional[str] = None


class DisableTOTPRequest(BaseModel):
    totp_code: str


class DisableTOTPResponse(BaseModel):
    success: bool
    message: str
    access_token: Optional[str] = None


class TOTPStatusResponse(BaseModel):
    enabled: bool
    secret: Optional[str] = None
    recovery_codes_remaining: int = 0


@router.put("/password", response_model=ChangePasswordResponse)
def change_password(
    request: ChangePasswordRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.password",
        key=limit_key,
        max_attempts=8,
        window_seconds=600,
        block_seconds=900,
        detail="修改密码尝试过于频繁，请稍后再试",
    )
    if not verify_password(request.old_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="旧密码错误",
        )

    new_pwd = str(request.new_password or "")
    if len(new_pwd) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码长度至少为 8 个字符",
        )
    if len(new_pwd.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码长度不能超过 72 字节",
        )
    if new_pwd.isdigit() or new_pwd.lower() in {
        "password",
        "password123",
        "12345678",
        "123456789",
        "admin123",
        "admin1234",
        "qwerty123",
        "letmein1",
    } or new_pwd.lower() == current_user.username.lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码过于简单，请混合字母与数字且不要与用户名相同",
        )

    current_user.password_hash = hash_password(request.new_password)
    db.commit()
    rate_limiter.reset("user.password", limit_key)
    revoke_all_user_tokens(current_user.username)

    from backend.services.users import remove_bootstrap_password_file

    remove_bootstrap_password_file()

    new_token = create_access_token(
        data={"sub": current_user.username},
        password_hash=current_user.password_hash,
    )
    return ChangePasswordResponse(
        success=True,
        message="密码修改成功",
        access_token=new_token,
    )


@router.put("/username", response_model=ChangeUsernameResponse)
def change_username(
    request: ChangeUsernameRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.username",
        key=limit_key,
        max_attempts=8,
        window_seconds=600,
        block_seconds=900,
        detail="修改用户名尝试过于频繁，请稍后再试",
    )
    if not verify_password(request.password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="密码错误",
        )

    new_username = request.new_username.strip()
    if len(new_username) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名长度至少为 3 个字符",
        )
    if len(new_username) > 50:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="用户名长度最多为 50 个字符",
        )

    existing_user = db.query(User).filter(User.username == new_username).first()
    if existing_user and existing_user.id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该用户名已被使用",
        )

    old_username = current_user.username
    current_user.username = new_username
    db.commit()
    rate_limiter.reset("user.username", limit_key)
    revoke_all_user_tokens(old_username)

    new_token = create_access_token(
        data={"sub": new_username},
        password_hash=current_user.password_hash,
    )
    return ChangeUsernameResponse(
        success=True,
        message="用户名修改成功",
        access_token=new_token,
    )


@router.get("/totp/status", response_model=TOTPStatusResponse)
def get_totp_status(current_user: User = Depends(get_current_user)):
    return TOTPStatusResponse(
        enabled=bool(current_user.totp_secret),
        secret=None,
        recovery_codes_remaining=count_totp_recovery_codes(
            current_user.totp_recovery_codes
        ),
    )


@router.post("/totp/setup", response_model=TOTPStatusResponse)
def setup_totp(current_user: User = Depends(get_current_user)):
    if current_user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA 已启用，如需重新设置请先禁用",
        )

    secret = pyotp.random_base32()
    _set_pending_totp_secret(current_user.id, secret)
    return TOTPStatusResponse(enabled=False, secret=secret)


@router.get("/totp/qrcode")
def get_totp_qrcode(
    current_user: User = Depends(get_current_user),
):
    if current_user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="2FA 已启用，出于安全原因不再展示配置二维码",
        )
    secret = get_pending_totp_secret(current_user.id)
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请先调用 /totp/setup 设置 2FA",
        )

    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=current_user.username, issuer_name="tg-signer")

    if qrcode is None:
        img_io = io.BytesIO(_FALLBACK_PNG)
    else:
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(uri)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img_io = io.BytesIO()
        img.save(img_io, "PNG")
        img_io.seek(0)

    return StreamingResponse(
        img_io,
        media_type="image/png",
        headers={"Cache-Control": "no-store, private", "Pragma": "no-cache"},
    )


@router.post("/totp/enable", response_model=EnableTOTPResponse)
def enable_totp(
    request: EnableTOTPRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.totp.enable",
        key=limit_key,
        max_attempts=8,
        window_seconds=600,
        block_seconds=900,
        detail="验证码校验过于频繁，请稍后再试",
    )
    pending_secret = get_pending_totp_secret(current_user.id)
    if not pending_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA 设置已过期，请重新执行 setup",
        )

    if not verify_totp(
        pending_secret,
        request.totp_code,
        replay_key=f"enable:{current_user.id}",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证码错误",
        )

    recovery_codes, recovery_hashes_json = generate_totp_recovery_codes(8)
    current_user.totp_secret = encrypt_totp_secret(pending_secret)
    current_user.totp_recovery_codes = recovery_hashes_json
    db.commit()
    clear_pending_totp_secret(current_user.id)
    clear_totp_replay_state(current_user.id)
    rate_limiter.reset("user.totp.enable", limit_key)
    revoke_all_user_tokens(current_user.username)
    new_token = create_access_token(
        data={"sub": current_user.username},
        password_hash=current_user.password_hash,
    )

    return EnableTOTPResponse(
        success=True,
        message="两步验证已启用",
        recovery_codes=recovery_codes,
        access_token=new_token,
    )


@router.post("/totp/cancel", response_model=DisableTOTPResponse)
def cancel_totp_setup(current_user: User = Depends(get_current_user)):
    clear_pending_totp_secret(current_user.id)
    return DisableTOTPResponse(success=True, message="2FA 设置已取消")


@router.post("/totp/disable", response_model=DisableTOTPResponse)
def disable_totp(
    request: DisableTOTPRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.totp.disable",
        key=limit_key,
        max_attempts=8,
        window_seconds=600,
        block_seconds=900,
        detail="验证码校验过于频繁，请稍后再试",
    )
    if not current_user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA 未启用",
        )

    if not verify_totp(
        current_user.totp_secret,
        request.totp_code,
        replay_key=f"disable:{current_user.id}",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证码错误",
        )

    current_user.totp_secret = None
    current_user.totp_recovery_codes = None
    db.commit()
    clear_pending_totp_secret(current_user.id)
    clear_totp_replay_state(current_user.id)
    rate_limiter.reset("user.totp.disable", limit_key)
    revoke_all_user_tokens(current_user.username)
    new_token = create_access_token(
        data={"sub": current_user.username},
        password_hash=current_user.password_hash,
    )
    return DisableTOTPResponse(
        success=True,
        message="两步验证已关闭",
        access_token=new_token,
    )

class ResetUserTOTPRequest(BaseModel):
    password: str
    totp_code: Optional[str] = None
    recovery_code: Optional[str] = None


@router.post("/totp/reset", response_model=DisableTOTPResponse)
def reset_totp(
    request: ResetUserTOTPRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.totp.reset",
        key=limit_key,
        max_attempts=8,
        window_seconds=600,
        block_seconds=900,
        detail="2FA 重置尝试过于频繁，请稍后再试",
    )
    if not verify_password(request.password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="密码错误",
        )
    if current_user.totp_secret:
        totp_ok = False
        code_input = (request.totp_code or "").strip()
        rec_input = (request.recovery_code or "").strip()
        if code_input:
            totp_ok = verify_totp(
                current_user.totp_secret,
                code_input,
                replay_key=f"disable:{current_user.id}",
            )
        if not totp_ok and rec_input:
            matched, _remaining = consume_totp_recovery_code(
                current_user.totp_recovery_codes, rec_input
            )
            totp_ok = matched
        if not totp_ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="重置两步验证需提供有效的动态验证码或恢复码",
            )
    current_user.totp_secret = None
    current_user.totp_recovery_codes = None
    db.commit()
    clear_pending_totp_secret(current_user.id)
    clear_totp_replay_state(current_user.id)
    rate_limiter.reset("user.totp.reset", limit_key)
    revoke_all_user_tokens(current_user.username)
    new_token = create_access_token(
        data={"sub": current_user.username},
        password_hash=current_user.password_hash,
    )
    return DisableTOTPResponse(
        success=True,
        message="两步验证已重置",
        access_token=new_token,
    )


@router.post("/totp/recovery-codes/regenerate", response_model=EnableTOTPResponse)
def regenerate_totp_recovery_codes(
    request: ResetUserTOTPRequest,
    http_request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit_key = compose_rate_limit_key(http_request, str(current_user.id))
    rate_limiter.hit(
        scope="user.totp.recovery",
        key=limit_key,
        max_attempts=6,
        window_seconds=600,
        block_seconds=900,
        detail="恢复码重置过于频繁，请稍后再试",
    )
    if not current_user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="2FA 未启用",
        )
    if not verify_password(request.password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="密码错误",
        )
    recovery_codes, recovery_hashes_json = generate_totp_recovery_codes(8)
    current_user.totp_recovery_codes = recovery_hashes_json
    db.commit()
    rate_limiter.reset("user.totp.recovery", limit_key)
    return EnableTOTPResponse(
        success=True,
        message="已重新生成 8 组一次性恢复码",
        recovery_codes=recovery_codes,
    )
