from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import timedelta
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional, Tuple

from fastapi import Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

import pyotp
from backend.core.config import get_settings
from backend.core.database import get_db
from backend.core.security import verify_password
from backend.models.user import User
from backend.utils.secret_box import (
    chmod_private,
    decrypt_secret,
    encrypt_secret,
)
from backend.utils.time import utc_now
from jose import JWTError, jwt
from tg_signer.utils import atomic_write_json

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

settings = get_settings()

# Server-side JWT revocation store (persisted to .jwt_revocations.json with 0600 perms)
_revocation_lock = Lock()
_revocation_loaded = False
_revoked_jtis: Dict[str, float] = {}
_user_revoked_before: Dict[str, float] = {}
_active_sessions: Dict[str, Dict[str, Any]] = {}
_MAX_REVOKED_JTIS = 10_000
_MAX_ACTIVE_SESSIONS = 100
_JWT_DECODE_OPTIONS = {"require_exp": True, "verify_exp": True}

# Short-lived single-use opaque WebSocket auth tickets (30s TTL, in-memory)
_ws_ticket_lock = Lock()
_ws_tickets: Dict[str, Tuple[str, float]] = {}
_WS_TICKET_TTL_SECONDS = 30.0
_MAX_WS_TICKETS = 2048

# Monotonic TOTP replay-prevention store: replay_key -> (last_accepted_step, expires_monotonic)
_totp_replay_lock = Lock()
_totp_last_used_step: Dict[str, Tuple[int, float]] = {}
_MAX_TOTP_REPLAY_ENTRIES = 4096


def _revocation_file_path() -> Path:
    return get_settings().resolve_base_dir() / ".jwt_revocations.json"


def _load_revocations_locked() -> None:
    global _revocation_loaded
    if _revocation_loaded:
        return
    _revocation_loaded = True
    path = _revocation_file_path()
    if not path.exists():
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            now = time.time()
            for jti, exp_ts in (raw.get("jtis") or {}).items():
                try:
                    exp_f = float(exp_ts)
                    if exp_f > now:
                        _revoked_jtis[str(jti)] = exp_f
                except (TypeError, ValueError):
                    pass
            for uname, ts in (raw.get("users") or {}).items():
                try:
                    _user_revoked_before[str(uname)] = float(ts)
                except (TypeError, ValueError):
                    pass
            raw_sessions = raw.get("sessions")
            if isinstance(raw_sessions, dict):
                for jti, info in raw_sessions.items():
                    if not isinstance(info, dict):
                        continue
                    try:
                        exp_f = float(info.get("expires_at") or 0)
                        if exp_f > now:
                            _active_sessions[str(jti)] = dict(info)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass


def _save_revocations_locked() -> None:
    now = time.time()
    expired = [jti for jti, exp_f in _revoked_jtis.items() if exp_f <= now]
    for jti in expired:
        _revoked_jtis.pop(jti, None)
    if len(_revoked_jtis) > _MAX_REVOKED_JTIS:
        overflow = len(_revoked_jtis) - _MAX_REVOKED_JTIS
        soonest = sorted(_revoked_jtis.items(), key=lambda kv: kv[1])[:overflow]
        for jti, _ in soonest:
            _revoked_jtis.pop(jti, None)
    expired_sessions = [
        jti
        for jti, info in _active_sessions.items()
        if float(info.get("expires_at") or 0) <= now or jti in _revoked_jtis
    ]
    for jti in expired_sessions:
        _active_sessions.pop(jti, None)
    if len(_active_sessions) > _MAX_ACTIVE_SESSIONS:
        overflow_s = len(_active_sessions) - _MAX_ACTIVE_SESSIONS
        oldest_s = sorted(
            _active_sessions.items(),
            key=lambda kv: float(kv[1].get("created_at") or 0),
        )[:overflow_s]
        for jti, _ in oldest_s:
            _active_sessions.pop(jti, None)
    try:
        path = _revocation_file_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            path,
            {
                "jtis": _revoked_jtis,
                "users": _user_revoked_before,
                "sessions": _active_sessions,
            },
            indent=2,
        )
        chmod_private(path)
    except OSError:
        pass


_MAX_JWT_LENGTH = 4096


def _decode_jwt(token: str) -> dict:
    """Decode and strictly validate an HS256 JWT with mandatory expiration."""
    if not isinstance(token, str) or not token or len(token) > _MAX_JWT_LENGTH:
        raise JWTError("Invalid JWT token length")
    payload = jwt.decode(
        token,
        get_settings().secret_key,
        algorithms=["HS256"],
        options=_JWT_DECODE_OPTIONS,
    )
    if not isinstance(payload, dict):
        raise JWTError("Invalid JWT payload")
    exp_val = payload.get("exp")
    if not isinstance(exp_val, (int, float)):
        raise JWTError("Missing or invalid exp claim")
    return payload


def revoke_token(token: str) -> bool:
    """Immediately revoke a specific JWT by its jti until its natural expiry."""
    try:
        payload = _decode_jwt(token)
    except JWTError:
        return False
    jti = str(payload.get("jti") or "").strip()
    username = str(payload.get("sub") or "").strip()
    exp_val = payload.get("exp")
    exp_ts = float(exp_val) if isinstance(exp_val, (int, float)) else (time.time() + 43200)
    with _revocation_lock:
        _load_revocations_locked()
        if jti:
            _revoked_jtis[jti] = exp_ts
            _active_sessions.pop(jti, None)
        elif username:
            # Legacy token without jti: bump user revocation timestamp
            _user_revoked_before[username] = time.time()
            for sk in [k for k, v in _active_sessions.items() if v.get("username") == username]:
                _active_sessions.pop(sk, None)
        _save_revocations_locked()
    return True


def revoke_all_user_tokens(username: str) -> None:
    """Revoke every JWT previously issued for the given username."""
    uname = str(username or "").strip()
    if not uname:
        return
    with _revocation_lock:
        _load_revocations_locked()
        now = time.time()
        prev = _user_revoked_before.get(uname, 0.0)
        _user_revoked_before[uname] = max(now, prev)
        for sk in [k for k, v in _active_sessions.items() if v.get("username") == uname]:
            _active_sessions.pop(sk, None)
        _save_revocations_locked()


def get_token_jti(token: str) -> str:
    try:
        payload = _decode_jwt(token)
        return str(payload.get("jti") or "").strip()
    except JWTError:
        return ""


def register_active_session(
    token: str,
    *,
    username: str,
    ip_address: str = "",
    device_name: str = "",
    login_method: str = "password",
    is_temporary: bool = False,
) -> None:
    """Track an issued JWT session for active device listing & single-device revocation."""
    try:
        payload = _decode_jwt(token)
    except JWTError:
        return
    jti = str(payload.get("jti") or "").strip()
    if not jti:
        return
    iat = payload.get("iat")
    exp = payload.get("exp")
    created_at = float(iat) if isinstance(iat, (int, float)) else time.time()
    expires_at = float(exp) if isinstance(exp, (int, float)) else (created_at + 43200)
    with _revocation_lock:
        _load_revocations_locked()
        _active_sessions[jti] = {
            "jti": jti,
            "username": str(username or "").strip(),
            "ip_address": (str(ip_address or "").strip() or "unknown")[:64],
            "device_name": (str(device_name or "").strip() or "未知设备")[:80],
            "login_method": (
                login_method if login_method in ("telegram", "passkey") else "password"
            ),
            "is_temporary": bool(is_temporary),
            "created_at": created_at,
            "expires_at": expires_at,
        }
        _save_revocations_locked()


def list_active_sessions(username: str, *, current_jti: str = "") -> list[dict]:
    """List live non-revoked sessions for the given user, newest first."""
    uname = str(username or "").strip()
    now = time.time()
    out: list[dict] = []
    with _revocation_lock:
        _load_revocations_locked()
        revoked_before = _user_revoked_before.get(uname, 0.0)
        for jti, info in _active_sessions.items():
            if info.get("username") != uname:
                continue
            exp_f = float(info.get("expires_at") or 0)
            iat_f = float(info.get("created_at") or 0)
            if exp_f <= now or jti in _revoked_jtis or iat_f <= revoked_before:
                continue
            out.append(
                {
                    "jti": jti,
                    "ip_address": str(info.get("ip_address") or "unknown"),
                    "device_name": str(info.get("device_name") or "未知设备"),
                    "login_method": str(info.get("login_method") or "password"),
                    "is_temporary": bool(info.get("is_temporary")),
                    "created_at": iat_f,
                    "expires_at": exp_f,
                    "is_current": bool(current_jti and jti == current_jti),
                }
            )
    out.sort(key=lambda item: float(item["created_at"]), reverse=True)
    return out


def revoke_session_by_jti(username: str, jti: str) -> bool:
    """Revoke a single active session owned by username."""
    uname = str(username or "").strip()
    target_jti = str(jti or "").strip()
    if not uname or not target_jti:
        return False
    with _revocation_lock:
        _load_revocations_locked()
        info = _active_sessions.get(target_jti)
        if not info or info.get("username") != uname:
            return False
        exp_f = float(info.get("expires_at") or (time.time() + 43200))
        _revoked_jtis[target_jti] = exp_f
        _active_sessions.pop(target_jti, None)
        _save_revocations_locked()
    return True


def is_token_revoked(payload: dict) -> bool:
    jti = str(payload.get("jti") or "").strip()
    username = str(payload.get("sub") or "").strip()
    iat = payload.get("iat")
    with _revocation_lock:
        _load_revocations_locked()
        if jti and jti in _revoked_jtis:
            if _revoked_jtis[jti] > time.time():
                return True
            _revoked_jtis.pop(jti, None)
        if username and username in _user_revoked_before:
            revoked_before = _user_revoked_before[username]
            if not isinstance(iat, (int, float)) or float(iat) <= revoked_before:
                return True
    return False


def issue_ws_ticket(username: str) -> str:
    """Mint a 30-second single-use opaque WebSocket ticket (no JWT in URL)."""
    now = time.monotonic()
    ticket = secrets.token_urlsafe(24)
    with _ws_ticket_lock:
        expired = [k for k, (_, exp) in _ws_tickets.items() if exp <= now]
        for k in expired:
            _ws_tickets.pop(k, None)
        if len(_ws_tickets) >= _MAX_WS_TICKETS:
            overflow = len(_ws_tickets) - _MAX_WS_TICKETS + 1
            oldest = sorted(_ws_tickets.items(), key=lambda kv: kv[1][1])[:overflow]
            for k, _ in oldest:
                _ws_tickets.pop(k, None)
        _ws_tickets[ticket] = (username, now + _WS_TICKET_TTL_SECONDS)
    return ticket


def consume_ws_ticket(ticket: str) -> Optional[str]:
    """Atomically consume a single-use WS ticket and return its username if valid."""
    key = str(ticket or "").strip()
    if not key:
        return None
    now = time.monotonic()
    with _ws_ticket_lock:
        entry = _ws_tickets.pop(key, None)
    if not entry:
        return None
    username, exp = entry
    if exp <= now:
        return None
    return username


def compute_password_fingerprint(password_hash: str) -> str:
    """Short non-reversible fingerprint of the user's password hash for JWT revocation on password change."""
    return hashlib.sha256(str(password_hash or "").encode("utf-8")).hexdigest()[:16]


def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    password_hash: Optional[str] = None,
) -> str:
    to_encode = data.copy()
    if password_hash:
        to_encode["pfp"] = compute_password_fingerprint(password_hash)
    cur_settings = get_settings()
    expire = utc_now() + (
        expires_delta or timedelta(hours=cur_settings.access_token_expire_hours)
    )
    issued_at = time.time()
    sub = str(to_encode.get("sub") or "").strip()
    if sub:
        with _revocation_lock:
            _load_revocations_locked()
            revoked_before = _user_revoked_before.get(sub)
            if revoked_before is not None and issued_at <= revoked_before:
                issued_at = revoked_before + 0.001
    to_encode.update(
        {
            "exp": expire,
            "iat": issued_at,
            "jti": secrets.token_hex(12),
        }
    )
    return jwt.encode(to_encode, cur_settings.secret_key, algorithm="HS256")


_TOTP_CRYPTO_PURPOSE = "tg-totp-at-rest"
_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def encrypt_totp_secret(secret: str) -> str:
    cleaned = str(secret or "").strip()
    if not cleaned:
        return ""
    return encrypt_secret(cleaned, purpose=_TOTP_CRYPTO_PURPOSE)


def decrypt_totp_secret(stored: Optional[str]) -> Optional[str]:
    if not isinstance(stored, str) or not stored.strip():
        return None
    return decrypt_secret(stored.strip(), purpose=_TOTP_CRYPTO_PURPOSE)


def _hash_recovery_code(salt: str, normalized_code: str) -> str:
    return hashlib.sha256(f"{salt}:{normalized_code}".encode("utf-8")).hexdigest()


def generate_totp_recovery_codes(count: int = 8) -> tuple[list[str], str]:
    """Generate one-time 2FA recovery codes and their salted SHA-256 JSON store."""
    plain_codes: list[str] = []
    hashed_entries: list[str] = []
    for _ in range(max(1, count)):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(8))
        formatted = f"{raw[:4]}-{raw[4:]}"
        salt = secrets.token_hex(8)
        digest = _hash_recovery_code(salt, raw)
        plain_codes.append(formatted)
        hashed_entries.append(f"{salt}${digest}")
    return plain_codes, json.dumps(hashed_entries, ensure_ascii=True)


def count_totp_recovery_codes(stored_json: Optional[str]) -> int:
    if not stored_json:
        return 0
    try:
        items = json.loads(stored_json)
        return len(items) if isinstance(items, list) else 0
    except Exception:
        return 0


def consume_totp_recovery_code(
    stored_json: Optional[str], candidate: Optional[str]
) -> tuple[bool, Optional[str]]:
    """Verify and atomically consume a single-use recovery code."""
    if not stored_json or not isinstance(candidate, str):
        return False, stored_json
    normalized = candidate.strip().upper().replace("-", "").replace(" ", "")
    if len(normalized) < 8:
        return False, stored_json
    try:
        entries = json.loads(stored_json)
    except Exception:
        return False, stored_json
    if not isinstance(entries, list):
        return False, stored_json

    for idx, entry in enumerate(entries):
        if not isinstance(entry, str) or "$" not in entry:
            continue
        salt, expected_digest = entry.split("$", 1)
        actual_digest = _hash_recovery_code(salt, normalized)
        if hmac.compare_digest(actual_digest, expected_digest):
            remaining = entries[:idx] + entries[idx + 1 :]
            return True, json.dumps(remaining, ensure_ascii=True)
    return False, stored_json


def clear_totp_replay_state(user_id: object) -> None:
    """Clear TOTP replay tracking entries for a user (e.g. after 2FA reset or disable)."""
    uid = str(user_id)
    prefixes = (f"login:{uid}", f"enable:{uid}", f"disable:{uid}")
    with _totp_replay_lock:
        for key in prefixes:
            _totp_last_used_step.pop(key, None)


def verify_totp(secret: str, code: str, *, replay_key: Optional[str] = None) -> bool:
    """Verify a TOTP code using constant-time comparison with optional monotonic replay protection."""
    try:
        if not isinstance(code, str):
            return False
        cleaned_code = code.strip().replace(" ", "")
        if not cleaned_code or not cleaned_code.isdigit():
            return False
        plain_secret = decrypt_totp_secret(secret)
        if not plain_secret:
            return False
        totp = pyotp.TOTP(plain_secret)
        if len(cleaned_code) != totp.digits:
            return False
        raw_window = os.getenv("APP_TOTP_VALID_WINDOW")
        raw_window = raw_window.strip() if isinstance(raw_window, str) else ""
        try:
            valid_window = int(raw_window) if raw_window else 1
        except ValueError:
            valid_window = 1
        valid_window = max(0, min(valid_window, 2))

        interval = max(int(getattr(totp, "interval", 30) or 30), 1)
        now_ts = time.time()
        base_step = int(now_ts // interval)
        matched_step: Optional[int] = None
        for offset in range(-valid_window, valid_window + 1):
            candidate_step = base_step + offset
            expected_code = totp.at(candidate_step * interval)
            if hmac.compare_digest(expected_code, cleaned_code) and matched_step is None:
                matched_step = candidate_step

        if matched_step is None:
            return False

        if replay_key:
            now_mono = time.monotonic()
            ttl = float(interval * (valid_window + 2))
            with _totp_replay_lock:
                expired = [
                    k for k, (_, exp) in _totp_last_used_step.items() if exp <= now_mono
                ]
                for k in expired:
                    _totp_last_used_step.pop(k, None)
                prev = _totp_last_used_step.get(replay_key)
                if prev is not None and matched_step <= prev[0]:
                    return False
                if len(_totp_last_used_step) >= _MAX_TOTP_REPLAY_ENTRIES:
                    overflow = len(_totp_last_used_step) - _MAX_TOTP_REPLAY_ENTRIES + 1
                    oldest = sorted(
                        _totp_last_used_step.items(), key=lambda kv: kv[1][1]
                    )[:overflow]
                    for k, _ in oldest:
                        _totp_last_used_step.pop(k, None)
                _totp_last_used_step[replay_key] = (matched_step, now_mono + ttl)

        return True
    except Exception:
        return False


_DUMMY_BCRYPT_HASH = "$2b$12$e8uq5eGqK.G2qFjX7eA7.OF5c9G5g6s8D7.yZ9u7b.F9i.wK9.e2a"


def authenticate_user(db: Session, username: str, password: str) -> Optional[User]:
    user = db.query(User).filter(User.username == username).first()
    if not user:
        # Perform constant-time computation to prevent timing attacks on username enumeration
        verify_password(password, _DUMMY_BCRYPT_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def get_current_user(
    token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = _decode_jwt(token)
        raw_sub = payload.get("sub")
        username = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not username or is_token_revoked(payload):
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise credentials_exception
    token_pfp = payload.get("pfp")
    if token_pfp is not None and not hmac.compare_digest(
        str(token_pfp), compute_password_fingerprint(user.password_hash)
    ):
        raise credentials_exception
    return user


# OAuth2 scheme that doesn't auto-error on missing token
oauth2_scheme_optional = OAuth2PasswordBearer(
    tokenUrl="/api/auth/login", auto_error=False
)


def get_current_user_optional(
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
) -> Optional[User]:
    """获取当前用户，如果无法认证则返回 None（不抛出异常）"""
    if not token:
        return None
    return verify_token(token, db)


def verify_token(token: str, db: Session) -> Optional[User]:
    """验证 Token 并返回用户对象"""
    try:
        payload = _decode_jwt(token)
        raw_sub = payload.get("sub")
        username = raw_sub.strip() if isinstance(raw_sub, str) else ""
        if not username or is_token_revoked(payload):
            return None
    except JWTError:
        return None
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        return None
    token_pfp = payload.get("pfp")
    if token_pfp is not None and not hmac.compare_digest(
        str(token_pfp), compute_password_fingerprint(user.password_hash)
    ):
        return None
    return user


async def authenticate_websocket(
    websocket: WebSocket,
    db: Session,
    *,
    ticket: Optional[str] = None,
    timeout_seconds: float = 5.0,
) -> Optional[User]:
    """Accept and authenticate a WebSocket via either a single-use opaque ticket or first-frame JWT auth.

    Never accepts raw JWTs in URL query strings so tokens cannot leak into reverse-proxy logs.
    """
    async def _safe_close(code: int = status.WS_1008_POLICY_VIOLATION) -> None:
        try:
            await websocket.close(code=code)
        except Exception:
            pass

    origin = str(websocket.headers.get("origin") or "").strip().rstrip("/")
    if origin:
        allowed_origins = {
            str(o).strip().rstrip("/") for o in get_settings().cors_allow_origins if str(o).strip()
        }
        if allowed_origins and "*" not in allowed_origins and origin not in allowed_origins:
            await _safe_close()
            return None

    if ticket:
        username = consume_ws_ticket(ticket)
        if not username:
            await _safe_close()
            return None
        user = db.query(User).filter(User.username == username).first()
        if not user:
            await _safe_close()
            return None
        await websocket.accept()
        return user

    await websocket.accept()
    try:
        auth_msg = await asyncio.wait_for(websocket.receive_json(), timeout=timeout_seconds)
    except WebSocketDisconnect:
        return None
    except Exception:
        await _safe_close()
        return None

    if not isinstance(auth_msg, dict) or auth_msg.get("type") != "auth":
        await _safe_close()
        return None

    raw_token = str(auth_msg.get("token") or "").strip()
    if not raw_token or len(raw_token) > _MAX_JWT_LENGTH:
        await _safe_close()
        return None

    user = verify_token(raw_token, db)
    if not user:
        await _safe_close()
        return None
    return user
