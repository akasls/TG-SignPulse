from __future__ import annotations

import ipaddress
import json
import math
import os
import time
from collections import deque
from pathlib import Path
from threading import Lock
from typing import Deque, Dict, Optional, Tuple

from fastapi import HTTPException, Request, status

from backend.core.config import get_settings
from backend.utils.secret_box import chmod_private
from tg_signer.utils import atomic_write_json

BucketKey = Tuple[str, str]


class InMemoryRateLimiter:
    """Thread-safe rate limiter with lightweight atomic persistence for active block lockouts."""

    def __init__(self, *, persist_path: Optional[Path] = None) -> None:
        self._lock = Lock()
        self._attempts: Dict[BucketKey, Deque[float]] = {}
        self._blocked_until: Dict[BucketKey, float] = {}
        self._last_prune = time.monotonic()
        self._persist_path_override = persist_path
        self._loaded_persisted = False

    def _resolve_persist_path(self) -> Optional[Path]:
        return self._persist_path_override

    def _ensure_loaded_locked(self, now_mono: float) -> None:
        if self._loaded_persisted:
            return
        self._loaded_persisted = True
        path = self._resolve_persist_path()
        if path is None:
            return
        try:
            if not path.exists():
                return
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            now_wall = time.time()
            raw_blocks = data.get("blocks")
            if isinstance(raw_blocks, list):
                for entry in raw_blocks:
                    if not isinstance(entry, dict):
                        continue
                    scope = str(entry.get("scope") or "")
                    key = str(entry.get("key") or "")
                    until_epoch = float(entry.get("until_epoch") or 0.0)
                    remaining = until_epoch - now_wall
                    if scope and key and remaining > 1.0:
                        self._blocked_until[(scope, key)] = now_mono + remaining
        except Exception:
            pass

    def _persist_blocks_locked(self, now_mono: float) -> None:
        path = self._resolve_persist_path()
        if path is None:
            return
        try:
            now_wall = time.time()
            active = [
                {
                    "scope": scope,
                    "key": key,
                    "until_epoch": round(now_wall + (until_mono - now_mono), 2),
                }
                for (scope, key), until_mono in self._blocked_until.items()
                if until_mono > now_mono + 1.0
            ]
            if not active:
                if path.exists():
                    path.unlink(missing_ok=True)
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, {"blocks": active[:500]}, indent=2)
            chmod_private(path)
        except Exception:
            pass

    def reset(self, scope: str, key: str) -> None:
        bucket = (scope, key)
        now = time.monotonic()
        with self._lock:
            self._ensure_loaded_locked(now)
            self._attempts.pop(bucket, None)
            removed_block = self._blocked_until.pop(bucket, None) is not None
            if removed_block:
                self._persist_blocks_locked(now)

    def reset_all(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._loaded_persisted = True
            self._attempts.clear()
            self._blocked_until.clear()
            self._persist_blocks_locked(now)

    _MAX_ATTEMPT_BUCKETS = 10_000
    _MAX_BLOCKED_BUCKETS = 10_000
    _MIN_PRUNE_INTERVAL = 30.0

    def _prune_expired_locked(self, now: float) -> None:
        over_capacity = (
            len(self._attempts) >= self._MAX_ATTEMPT_BUCKETS
            or len(self._blocked_until) >= self._MAX_BLOCKED_BUCKETS
        )
        if not over_capacity:
            if now - self._last_prune < self._MIN_PRUNE_INTERVAL:
                return
            if now - self._last_prune < 300 and len(self._attempts) < 500:
                return
        self._last_prune = now

        stale_cutoff = now - 3600
        expired_buckets = [
            b for b, deq in self._attempts.items()
            if not deq or deq[-1] < stale_cutoff
        ]
        for b in expired_buckets:
            self._attempts.pop(b, None)

        # Hard memory ceiling: evict oldest buckets immediately under high-cardinality spray
        if len(self._attempts) > self._MAX_ATTEMPT_BUCKETS:
            overflow = len(self._attempts) - self._MAX_ATTEMPT_BUCKETS
            oldest = sorted(
                self._attempts.items(),
                key=lambda kv: kv[1][-1] if kv[1] else 0.0,
            )[:overflow]
            for b, _ in oldest:
                self._attempts.pop(b, None)

        expired_blocks = [
            b for b, blocked_time in self._blocked_until.items()
            if blocked_time <= now
        ]
        for b in expired_blocks:
            self._blocked_until.pop(b, None)

        if len(self._blocked_until) > self._MAX_BLOCKED_BUCKETS:
            overflow_blocks = len(self._blocked_until) - self._MAX_BLOCKED_BUCKETS
            soonest_blocks = sorted(
                self._blocked_until.items(),
                key=lambda kv: kv[1],
            )[:overflow_blocks]
            for b, _ in soonest_blocks:
                self._blocked_until.pop(b, None)

        if expired_blocks:
            self._persist_blocks_locked(now)

    def check_blocked(self, *, scope: str, key: str, detail: str) -> None:
        """Reject immediately with HTTP 429 if this bucket is currently locked out (without counting a hit)."""
        bucket = (scope, key)
        now = time.monotonic()
        with self._lock:
            self._ensure_loaded_locked(now)
            blocked_until = self._blocked_until.get(bucket, 0.0)
            if blocked_until > now:
                retry_after = max(int(math.ceil(blocked_until - now)), 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=detail,
                    headers={"Retry-After": str(retry_after)},
                )

    def hit(
        self,
        *,
        scope: str,
        key: str,
        max_attempts: int,
        window_seconds: int,
        block_seconds: int,
        detail: str,
    ) -> None:
        bucket = (scope, key)
        now = time.monotonic()

        with self._lock:
            self._ensure_loaded_locked(now)
            self._prune_expired_locked(now)

            blocked_until = self._blocked_until.get(bucket, 0.0)
            if blocked_until > now:
                retry_after = max(int(math.ceil(blocked_until - now)), 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=detail,
                    headers={"Retry-After": str(retry_after)},
                )

            if bucket not in self._attempts and len(self._attempts) >= self._MAX_ATTEMPT_BUCKETS:
                self._prune_expired_locked(now)
                if len(self._attempts) >= self._MAX_ATTEMPT_BUCKETS:
                    overflow = len(self._attempts) - self._MAX_ATTEMPT_BUCKETS + 1
                    oldest = sorted(
                        self._attempts.items(),
                        key=lambda kv: kv[1][-1] if kv[1] else 0.0,
                    )[:overflow]
                    for b, _ in oldest:
                        self._attempts.pop(b, None)

            attempts = self._attempts.setdefault(bucket, deque())
            cutoff = now - max(window_seconds, 1)
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()

            attempts.append(now)
            if len(attempts) <= max(max_attempts, 1):
                return

            retry_after = max(int(block_seconds), 1)
            self._blocked_until[bucket] = now + retry_after
            attempts.clear()
            self._persist_blocks_locked(now)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )


def _normalize_ip(val: str) -> Optional[str]:
    """Parse and canonicalize IPv4/IPv6 (unwrapping IPv4-mapped IPv6 like ::ffff:127.0.0.1)."""
    if not val:
        return None
    cleaned = val.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(cleaned)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return str(addr)
    except ValueError:
        return None


def _is_valid_ip(val: str) -> bool:
    return _normalize_ip(val) is not None


_TRUSTED_PROXY_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
)
_MAX_FORWARDED_HOPS = 32


def _is_trusted_proxy_ip(ip_str: str) -> bool:
    canonical = _normalize_ip(ip_str)
    if not canonical:
        return False
    try:
        addr = ipaddress.ip_address(canonical)
        return any(addr in net for net in _TRUSTED_PROXY_NETWORKS)
    except ValueError:
        return False


def _is_trusted_proxy_peer(peer_host: str) -> bool:
    """Trust forwarded IP headers only when explicitly opted in via APP_TRUST_PROXY_HEADERS=true."""
    if os.getenv("APP_TRUST_PROXY_HEADERS", "").strip().lower() not in ("1", "true", "yes"):
        return False
    host = (peer_host or "").strip()
    if not host:
        return False
    if host in ("testclient", "localhost"):
        return True
    return _is_trusted_proxy_ip(host)


def get_client_identifier(request: Request) -> str:
    direct_host = (request.client.host if request.client and request.client.host else "").strip()
    if _is_trusted_proxy_peer(direct_host):
        forwarded_for = request.headers.get("x-forwarded-for", "")
        if forwarded_for:
            # Parse right-to-left (bounded to last 32 hops): reverse proxies append the true client IP
            # on the right, preventing attackers from spoofing the leftmost entry.
            raw_hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
            valid_hops = []
            for hop in raw_hops[-_MAX_FORWARDED_HOPS:]:
                norm = _normalize_ip(hop)
                if norm:
                    valid_hops.append(norm)
            for hop in reversed(valid_hops):
                if not _is_trusted_proxy_ip(hop):
                    return hop
            if valid_hops:
                return valid_hops[-1]

        real_ip = _normalize_ip(request.headers.get("x-real-ip", ""))
        if real_ip:
            return real_ip

    normalized_direct = _normalize_ip(direct_host)
    if normalized_direct:
        return normalized_direct
    return "unknown"


def compose_rate_limit_key(request: Request, *parts: str) -> str:
    normalized_parts = [part.strip().lower() for part in parts if isinstance(part, str) and part.strip()]
    return "|".join([get_client_identifier(request), *normalized_parts])


_rate_limiter: InMemoryRateLimiter | None = None
_rate_limiter_lock = Lock()


def get_rate_limiter() -> InMemoryRateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        with _rate_limiter_lock:
            if _rate_limiter is None:
                persist_file = get_settings().resolve_base_dir() / ".rate_limit_blocks.json"
                _rate_limiter = InMemoryRateLimiter(persist_path=persist_file)
    return _rate_limiter
