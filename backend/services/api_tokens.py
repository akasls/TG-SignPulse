"""Scoped API token store for AI agents (REST /api/agent/* and MCP /mcp).

Security properties:
- Tokens use high-entropy `tgsp_<random>` format (~256 bits).
- Only salted/raw SHA-256 digests are persisted on disk with 0600 permissions;
  plaintext tokens are returned exactly once at creation time.
- Three hierarchical scopes: `read` < `control` < `write`.
- Agent tokens can NEVER export Telegram sessions, modify admin passwords/2FA,
  or mint new tokens (token CRUD requires interactive Web Admin JWT).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.core.config import get_settings
from backend.utils.secret_box import chmod_private
from tg_signer.utils import atomic_write_json

TOKEN_PREFIX = "tgsp_"
VALID_SCOPES = ("read", "control", "write")
_SCOPE_RANK = {"read": 1, "control": 2, "write": 3}
MAX_TOKENS = 20
_LAST_USED_FLUSH_INTERVAL = 60.0


def _utc_iso(ts: Optional[float] = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _parse_iso_ts(raw: Optional[str]) -> Optional[float]:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def hash_api_token(raw_token: str) -> str:
    return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()


def scope_allows(granted_scope: str, required_scope: str) -> bool:
    return _SCOPE_RANK.get(granted_scope, 0) >= _SCOPE_RANK.get(required_scope, 99)


class AgentTokenService:
    """Thread-safe persisted store for scoped AI agent API tokens."""

    def __init__(self, store_path: Optional[Path] = None) -> None:
        self._explicit_path = Path(store_path) if store_path is not None else None
        self._lock = threading.Lock()
        self._last_used_flush_ts: Dict[str, float] = {}

    @property
    def store_path(self) -> Path:
        if self._explicit_path is not None:
            return self._explicit_path
        return get_settings().resolve_base_dir() / ".agent_api_tokens.json"

    def _load_locked(self) -> List[Dict[str, Any]]:
        path = self.store_path
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("tokens"), list):
                return [item for item in raw["tokens"] if isinstance(item, dict)]
        except Exception:
            pass
        return []

    def _save_locked(self, items: List[Dict[str, Any]]) -> None:
        path = self.store_path
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"version": 1, "tokens": items}, indent=2)
        chmod_private(path)

    @staticmethod
    def _public_view(item: Dict[str, Any], now_ts: Optional[float] = None) -> Dict[str, Any]:
        now = now_ts if now_ts is not None else time.time()
        exp_ts = _parse_iso_ts(item.get("expires_at"))
        expired = bool(exp_ts is not None and exp_ts <= now)
        return {
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or ""),
            "prefix": str(item.get("prefix") or ""),
            "scope": str(item.get("scope") or "read"),
            "created_at": str(item.get("created_at") or ""),
            "last_used_at": item.get("last_used_at") or None,
            "expires_at": item.get("expires_at") or None,
            "expired": expired,
        }

    def list_tokens(self) -> List[Dict[str, Any]]:
        with self._lock:
            items = self._load_locked()
            now = time.time()
            items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
            return [self._public_view(it, now_ts=now) for it in items]

    def create_token(
        self,
        *,
        name: str,
        scope: str = "control",
        expires_days: int = 0,
    ) -> Dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("密钥名称不能为空")
        if len(clean_name) > 64:
            raise ValueError("密钥名称不能超过 64 个字符")

        clean_scope = str(scope or "control").strip().lower()
        if clean_scope not in VALID_SCOPES:
            raise ValueError(f"无效的权限范围，仅支持：{', '.join(VALID_SCOPES)}")

        try:
            days_int = int(expires_days or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("有效期天数必须为整数") from exc
        if days_int < 0 or days_int > 3650:
            raise ValueError("有效期天数范围应为 0（永不过期）至 3650 天")

        with self._lock:
            items = self._load_locked()
            if len(items) >= MAX_TOKENS:
                raise ValueError(f"最多可创建 {MAX_TOKENS} 个 API 密钥，请先吊销不再使用的密钥")

            raw_token = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
            token_id = f"tok_{secrets.token_hex(6)}"
            now_dt = datetime.now(timezone.utc)
            expires_at = (
                (now_dt + timedelta(days=days_int)).isoformat().replace("+00:00", "Z")
                if days_int > 0
                else None
            )
            record = {
                "id": token_id,
                "name": clean_name,
                "prefix": f"{raw_token[:12]}...{raw_token[-4:]}",
                "hash": hash_api_token(raw_token),
                "scope": clean_scope,
                "created_at": now_dt.isoformat().replace("+00:00", "Z"),
                "last_used_at": None,
                "expires_at": expires_at,
            }
            items.append(record)
            self._save_locked(items)

            result = self._public_view(record)
            result["token"] = raw_token
            return result

    def revoke_token(self, token_id: str) -> bool:
        target = str(token_id or "").strip()
        if not target:
            return False
        with self._lock:
            items = self._load_locked()
            kept = [it for it in items if str(it.get("id") or "") != target]
            if len(kept) == len(items):
                return False
            self._save_locked(kept)
            self._last_used_flush_ts.pop(target, None)
            return True

    def verify_token(self, raw_token: str) -> Optional[Dict[str, Any]]:
        candidate = str(raw_token or "").strip()
        if not candidate.startswith(TOKEN_PREFIX) or len(candidate) < 24:
            return None
        candidate_hash = hash_api_token(candidate)
        now = time.time()

        with self._lock:
            items = self._load_locked()
            matched_idx: Optional[int] = None
            for idx, item in enumerate(items):
                stored_hash = str(item.get("hash") or "")
                if stored_hash and hmac.compare_digest(stored_hash, candidate_hash):
                    matched_idx = idx
                    break
            if matched_idx is None:
                return None

            record = items[matched_idx]
            exp_ts = _parse_iso_ts(record.get("expires_at"))
            if exp_ts is not None and exp_ts <= now:
                return None

            tok_id = str(record.get("id") or "")
            last_flush = self._last_used_flush_ts.get(tok_id, 0.0)
            if now - last_flush >= _LAST_USED_FLUSH_INTERVAL:
                record["last_used_at"] = _utc_iso(now)
                try:
                    self._save_locked(items)
                    self._last_used_flush_ts[tok_id] = now
                except OSError:
                    pass
            return self._public_view(record, now_ts=now)


_agent_token_service: Optional[AgentTokenService] = None


def get_agent_token_service() -> AgentTokenService:
    global _agent_token_service
    if _agent_token_service is None:
        _agent_token_service = AgentTokenService()
    return _agent_token_service
