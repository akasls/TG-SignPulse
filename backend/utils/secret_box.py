from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from backend.core.config import get_settings

SECRET_ENC_PREFIX = "enc:v1:"


def chmod_private(path: Path) -> None:
    """Restrict file permissions to owner read/write (0600) where supported."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _build_fernet(purpose: str) -> Fernet:
    secret = get_settings().secret_key or ""
    key = base64.urlsafe_b64encode(
        hashlib.sha256(f"{purpose}:{secret}".encode("utf-8")).digest()
    )
    return Fernet(key)


def is_encrypted_secret(value: Optional[str]) -> bool:
    return isinstance(value, str) and value.startswith(SECRET_ENC_PREFIX)


def encrypt_secret(plaintext: str, *, purpose: str = "tg-config-at-rest") -> str:
    cleaned = str(plaintext or "")
    if not cleaned:
        return ""
    if cleaned.startswith(SECRET_ENC_PREFIX):
        return cleaned
    token = _build_fernet(purpose).encrypt(cleaned.encode("utf-8")).decode("ascii")
    return f"{SECRET_ENC_PREFIX}{token}"


def decrypt_secret(
    raw: Optional[str], *, purpose: str = "tg-config-at-rest"
) -> Optional[str]:
    if not isinstance(raw, str) or not raw:
        return raw
    if not raw.startswith(SECRET_ENC_PREFIX):
        return raw
    token = raw[len(SECRET_ENC_PREFIX) :].encode("ascii")
    try:
        return _build_fernet(purpose).decrypt(token).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError):
        return None
