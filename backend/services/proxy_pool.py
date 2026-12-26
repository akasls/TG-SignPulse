"""Dedicated Proxy Pool service with encrypted storage, health checks, auto-assign, and circuit-breaker."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlparse, urlunparse

from cryptography.fernet import InvalidToken
from sqlalchemy.orm import Session

from backend.core.database import get_session_local
from backend.models.proxy_node import ProxyNode
from backend.utils.tg_session import (
    _get_session_fernet,
    _load_account_store,
    get_account_proxy,
    list_account_names,
    set_account_profile,
)
from backend.utils.time import utc_now

logger = logging.getLogger("backend.proxy_pool")

_PROXY_ENC_PREFIX = "enc:v1:"
_ALLOWED_SCHEMES = frozenset({"http", "https", "socks5", "socks5h", "socks4"})


class ProxyCircuitBreakerError(RuntimeError):
    """Raised when strict anti-leak mode blocks direct connection without a healthy proxy."""


_PROXY_CACHE_LOCK = __import__("threading").Lock()
_PROXY_CACHE_TTL_SECONDS = 15.0
_PROXY_NODE_CACHE: Dict[int, tuple[float, Dict[str, tuple[str, bool]]]] = {}


def invalidate_proxy_pool_cache() -> None:
    with _PROXY_CACHE_LOCK:
        _PROXY_NODE_CACHE.clear()


def _get_proxy_status_map(db: Session) -> Dict[str, tuple[str, bool]]:
    bind_key = id(db.get_bind())
    now = time.monotonic()
    with _PROXY_CACHE_LOCK:
        cached = _PROXY_NODE_CACHE.get(bind_key)
        if cached is not None and (now - cached[0]) < _PROXY_CACHE_TTL_SECONDS:
            return cached[1]
    mapping: Dict[str, tuple[str, bool]] = {}
    for row in db.query(ProxyNode).all():
        dec = decrypt_proxy_url(str(row.url or ""))
        if dec:
            mapping[dec] = (str(row.status or "unknown"), bool(row.enabled))
    with _PROXY_CACHE_LOCK:
        _PROXY_NODE_CACHE[bind_key] = (now, mapping)
    return mapping


def _naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _naive_utc_now() -> datetime:
    return _naive_utc(utc_now()) or datetime.now(timezone.utc).replace(tzinfo=None)


def _as_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.astimezone(timezone.utc).isoformat()


def _encrypt_proxy_url(raw_url: str) -> str:
    token = _get_session_fernet().encrypt(raw_url.encode("utf-8")).decode("ascii")
    return f"{_PROXY_ENC_PREFIX}{token}"


def decrypt_proxy_url(stored: str) -> str:
    raw = str(stored or "").strip()
    if not raw.startswith(_PROXY_ENC_PREFIX):
        return raw
    token = raw[len(_PROXY_ENC_PREFIX) :].encode("ascii")
    try:
        return _get_session_fernet().decrypt(token).decode("utf-8").strip()
    except (InvalidToken, ValueError, UnicodeDecodeError):
        return ""


def mask_proxy_url(raw_url: str) -> str:
    text = str(raw_url or "").strip()
    if not text:
        return ""
    try:
        parsed = urlparse(text)
        if not parsed.scheme or not parsed.hostname:
            return text
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        port = f":{parsed.port}" if parsed.port else ""
        if parsed.username is not None:
            user = unquote(parsed.username)
            auth = f"{user}:***@" if parsed.password is not None else f"{user}@"
            return urlunparse((parsed.scheme, f"{auth}{host}{port}", "", "", "", ""))
        return urlunparse((parsed.scheme, f"{host}{port}", "", "", "", ""))
    except Exception:
        return text


def parse_proxy_line(raw_line: str) -> Optional[tuple[str, str]]:
    """Parse a proxy URL or host:port[:user:pass] shorthand into (protocol, canonical_url)."""
    line = str(raw_line or "").strip()
    if not line or line.startswith("#"):
        return None

    name_hint = ""
    if " " in line and "://" in line:
        parts = line.split(None, 1)
        if "://" in parts[0]:
            line = parts[0].strip()
            name_hint = parts[1].strip()
        elif "://" in parts[1]:
            name_hint = parts[0].strip()
            line = parts[1].strip()
    del name_hint

    if "://" in line:
        parsed = urlparse(line)
        scheme = (parsed.scheme or "").lower()
        if scheme not in _ALLOWED_SCHEMES:
            raise ValueError(f"不支持的代理协议: {scheme}")
        if not parsed.hostname or not parsed.port:
            raise ValueError(f"代理地址缺少主机或端口: {mask_proxy_url(line)}")
        host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        auth = ""
        if parsed.username is not None:
            u = quote(unquote(parsed.username), safe="")
            if parsed.password is not None:
                p = quote(unquote(parsed.password), safe="")
                auth = f"{u}:{p}@"
            else:
                auth = f"{u}@"
        canonical = f"{scheme}://{auth}{host}:{parsed.port}"
        return scheme, canonical

    colon_parts = line.split(":")
    if len(colon_parts) == 2:
        host, port_s = colon_parts
        if not host.strip() or not port_s.isdigit():
            raise ValueError(f"无效的代理格式: {line}")
        port = int(port_s)
        if not (1 <= port <= 65535):
            raise ValueError(f"代理端口超出范围: {port}")
        return "http", f"http://{host.strip()}:{port}"
    if len(colon_parts) == 4:
        host, port_s, user, pwd = colon_parts
        if not host.strip() or not port_s.isdigit():
            raise ValueError(f"无效的代理格式: {line}")
        port = int(port_s)
        if not (1 <= port <= 65535):
            raise ValueError(f"代理端口超出范围: {port}")
        u = quote(user.strip(), safe="")
        p = quote(pwd.strip(), safe="")
        return "http", f"http://{u}:{p}@{host.strip()}:{port}"
    raise ValueError(f"无法解析代理行: {line[:60]}")


def _count_assigned_accounts() -> Dict[str, List[str]]:
    from backend.utils.tg_session import _decrypt_account_proxy

    mapping: Dict[str, List[str]] = {}
    try:
        data = _load_account_store()
        accounts = data.get("accounts") or {}
        if isinstance(accounts, dict):
            for acc_name, entry in accounts.items():
                if not isinstance(entry, dict):
                    continue
                px = str(_decrypt_account_proxy(entry.get("proxy")) or "").strip()
                if px:
                    mapping.setdefault(px, []).append(str(acc_name))
    except Exception:
        pass
    return mapping


def compute_proxy_health(node: ProxyNode) -> tuple[int, Optional[int], bool]:
    """Compute (health_score 0..100, success_rate 0..100|None, degraded) for a ProxyNode."""
    status = str(node.status or "unknown")
    check_count = max(0, int(getattr(node, "check_count", 0) or 0))
    success_count = max(0, min(check_count, int(getattr(node, "success_count", 0) or 0)))
    flood_count = max(0, int(getattr(node, "flood_count", 0) or 0))
    fail_count = max(0, int(node.fail_count or 0))
    latency = node.latency_ms

    success_rate: Optional[int] = (
        int(round((success_count / check_count) * 100)) if check_count > 0 else None
    )
    if status == "unknown" and check_count == 0 and fail_count == 0 and flood_count == 0:
        return 70, None, False

    score = 100.0
    if success_rate is not None:
        score -= (100 - success_rate) * 0.6
    if latency is not None:
        if latency > 1500:
            score -= 25
        elif latency > 800:
            score -= 12
        elif latency > 400:
            score -= 5
    score -= fail_count * 15
    score -= flood_count * 8
    if status == "dead":
        score = min(score, 15.0)

    health_score = max(0, min(100, int(round(score))))
    degraded = (
        status == "dead"
        or health_score < 60
        or fail_count >= 2
        or flood_count >= 3
    )
    return health_score, success_rate, degraded


def serialize_proxy_node(
    node: ProxyNode, *, assigned_map: Optional[Dict[str, List[str]]] = None
) -> Dict[str, Any]:
    raw_url = decrypt_proxy_url(str(node.url or ""))
    assigned = (assigned_map or {}).get(raw_url, []) if raw_url else []
    health_score, success_rate, degraded = compute_proxy_health(node)
    return {
        "id": int(node.id),
        "name": str(node.name or ""),
        "masked_url": mask_proxy_url(raw_url),
        "protocol": str(node.protocol or "http"),
        "status": str(node.status or "unknown"),
        "latency_ms": node.latency_ms,
        "exit_ip": str(node.exit_ip or ""),
        "country": str(node.country or ""),
        "fail_count": int(node.fail_count or 0),
        "check_count": int(getattr(node, "check_count", 0) or 0),
        "success_count": int(getattr(node, "success_count", 0) or 0),
        "flood_count": int(getattr(node, "flood_count", 0) or 0),
        "success_rate": success_rate,
        "health_score": health_score,
        "degraded": degraded,
        "enabled": bool(node.enabled),
        "assigned_accounts": sorted(assigned),
        "assigned_count": len(assigned),
        "last_checked_at": _as_utc_iso(node.last_checked_at),
        "last_error": _redact_proxy_error(str(node.last_error or "")),
        "created_at": _as_utc_iso(node.created_at),
        "updated_at": _as_utc_iso(node.updated_at),
    }


def _redact_proxy_error(message: str) -> str:
    try:
        from backend.core.logging_utils import redact_sensitive_text

        return redact_sensitive_text(str(message or ""))[:240]
    except Exception:
        return str(message or "")[:240]


def _assert_safe_proxy_host(canonical_url: str) -> None:
    from backend.utils.url_safety import (
        _BLOCKED_METADATA_HOSTS,
        _is_disallowed_ip,
        _parse_obfuscated_ip,
    )

    u = urlparse(canonical_url)
    p_host = (u.hostname or "").strip().lower()
    if not p_host or p_host in _BLOCKED_METADATA_HOSTS:
        raise ValueError("禁止添加云服务元数据或无效代理主机")
    lit_ip = _parse_obfuscated_ip(p_host)
    if lit_ip is not None and _is_disallowed_ip(lit_ip, strict_private=False):
        raise ValueError("禁止添加链路本地或元数据地址作为代理")


def add_proxy_node(db: Session, *, url: str, name: str = "", enabled: bool = True) -> ProxyNode:
    parsed = parse_proxy_line(url)
    if parsed is None:
        raise ValueError("代理地址不能为空")
    protocol, canonical = parsed
    _assert_safe_proxy_host(canonical)
    existing_rows = db.query(ProxyNode).all()
    for row in existing_rows:
        if decrypt_proxy_url(str(row.url or "")) == canonical:
            if name:
                row.name = str(name).strip()[:80]
            row.enabled = bool(enabled)
            row.updated_at = _naive_utc_now()
            db.commit()
            db.refresh(row)
            invalidate_proxy_pool_cache()
            return row

    parsed_u = urlparse(canonical)
    auto_name = str(name or "").strip()[:80] or f"{protocol}:{parsed_u.hostname}:{parsed_u.port}"
    now = _naive_utc_now()
    node = ProxyNode(
        name=auto_name,
        url=_encrypt_proxy_url(canonical),
        protocol=protocol,
        status="unknown",
        enabled=bool(enabled),
        fail_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    invalidate_proxy_pool_cache()
    return node


def bulk_import_proxies(db: Session, raw_text: str) -> Dict[str, Any]:
    lines = [ln.strip() for ln in str(raw_text or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    added = 0
    skipped = 0
    errors: List[str] = []
    existing_urls = {decrypt_proxy_url(str(r.url or "")) for r in db.query(ProxyNode).all()}
    now = _naive_utc_now()

    for line in lines[:200]:
        try:
            parsed = parse_proxy_line(line)
            if parsed is None:
                continue
            protocol, canonical = parsed
            _assert_safe_proxy_host(canonical)
            if canonical in existing_urls:
                skipped += 1
                continue
            pu = urlparse(canonical)
            node = ProxyNode(
                name=f"{protocol}:{pu.hostname}:{pu.port}"[:80],
                url=_encrypt_proxy_url(canonical),
                protocol=protocol,
                status="unknown",
                enabled=True,
                fail_count=0,
                created_at=now,
                updated_at=now,
            )
            db.add(node)
            existing_urls.add(canonical)
            added += 1
        except ValueError as exc:
            errors.append(str(exc))

    if added:
        db.commit()
        invalidate_proxy_pool_cache()
    return {"added": added, "skipped": skipped, "errors": errors[:20]}


def list_proxy_nodes(db: Session) -> Dict[str, Any]:
    assigned_map = _count_assigned_accounts()
    rows = db.query(ProxyNode).order_by(ProxyNode.id.asc()).all()
    items = [serialize_proxy_node(r, assigned_map=assigned_map) for r in rows]
    summary = {
        "total": len(items),
        "enabled": sum(1 for x in items if x["enabled"]),
        "healthy": sum(1 for x in items if x["enabled"] and x["status"] == "healthy"),
        "dead": sum(1 for x in items if x["status"] == "dead"),
        "degraded": sum(1 for x in items if x["degraded"]),
        "unknown": sum(1 for x in items if x["status"] == "unknown"),
    }
    return {"items": items, "summary": summary}


def update_proxy_node(
    db: Session,
    node_id: int,
    *,
    name: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> Optional[ProxyNode]:
    node = db.query(ProxyNode).filter(ProxyNode.id == int(node_id)).first()
    if node is None:
        return None
    if name is not None:
        node.name = str(name).strip()[:80]
    if enabled is not None:
        node.enabled = bool(enabled)
    node.updated_at = _naive_utc_now()
    db.commit()
    db.refresh(node)
    invalidate_proxy_pool_cache()
    return node


def delete_proxy_node(db: Session, node_id: int) -> bool:
    node = db.query(ProxyNode).filter(ProxyNode.id == int(node_id)).first()
    if node is None:
        return False
    db.delete(node)
    db.commit()
    invalidate_proxy_pool_cache()
    return True


async def _default_probe_proxy(raw_url: str) -> tuple[bool, int, str, str]:
    import httpx

    start = time.monotonic()
    try:
        async with httpx.AsyncClient(proxy=raw_url, timeout=8.0, follow_redirects=False) as client:
            resp = await client.get("https://api.ipify.org?format=json")
            latency_ms = int((time.monotonic() - start) * 1000)
            if resp.status_code != 200:
                return False, latency_ms, "", f"HTTP {resp.status_code}"
            data = resp.json() if resp.headers.get("content-type", "").lower().startswith("application/json") else {}
            exit_ip = str(data.get("ip") or resp.text.strip())[:64]
            return True, latency_ms, exit_ip, ""
    except Exception as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        return False, latency_ms, "", _redact_proxy_error(str(exc))[:200]


async def check_proxy_node(
    db: Session,
    node_id: int,
    *,
    probe_fn: Optional[Callable[[str], Any]] = None,
) -> Optional[Dict[str, Any]]:
    node = db.query(ProxyNode).filter(ProxyNode.id == int(node_id)).first()
    if node is None:
        return None
    raw_url = decrypt_proxy_url(str(node.url or ""))
    if not raw_url:
        node.status = "dead"
        node.last_error = "代理地址解密失败"
        node.last_checked_at = _naive_utc_now()
        node.updated_at = _naive_utc_now()
        db.commit()
        db.refresh(node)
        invalidate_proxy_pool_cache()
        return serialize_proxy_node(node, assigned_map=_count_assigned_accounts())

    probe = probe_fn or _default_probe_proxy
    ok, latency_ms, exit_ip, err = await probe(raw_url)
    now = _naive_utc_now()
    node.latency_ms = latency_ms
    node.last_checked_at = now
    node.updated_at = now
    node.check_count = int(getattr(node, "check_count", 0) or 0) + 1
    if ok:
        node.status = "healthy"
        node.exit_ip = str(exit_ip or "")[:64]
        node.fail_count = 0
        node.success_count = int(getattr(node, "success_count", 0) or 0) + 1
        node.last_error = ""
    else:
        node.status = "dead"
        node.fail_count = int(node.fail_count or 0) + 1
        node.last_error = _redact_proxy_error(str(err or "连接失败"))
    db.commit()
    db.refresh(node)
    invalidate_proxy_pool_cache()
    return serialize_proxy_node(node, assigned_map=_count_assigned_accounts())


async def check_all_proxies(
    *, probe_fn: Optional[Callable[[str], Any]] = None
) -> Dict[str, Any]:
    session_local = get_session_local()
    db = session_local()
    try:
        rows = db.query(ProxyNode).filter(ProxyNode.enabled.is_(True)).all()
        if not rows:
            return {"checked": 0, "healthy": 0, "dead": 0}
        targets = [(int(r.id), decrypt_proxy_url(str(r.url or ""))) for r in rows]
    finally:
        db.close()

    sem = asyncio.Semaphore(5)
    probe = probe_fn or _default_probe_proxy

    async def _run_one(nid: int, raw_url: str):
        async with sem:
            if not raw_url:
                return nid, False, 0, "", "代理地址解密失败"
            ok, latency_ms, exit_ip, err = await probe(raw_url)
            return nid, ok, latency_ms, exit_ip, err

    outcomes = await asyncio.gather(*(_run_one(nid, url) for nid, url in targets))

    db2 = session_local()
    healthy = 0
    dead = 0
    try:
        now = _naive_utc_now()
        for nid, ok, latency_ms, exit_ip, err in outcomes:
            node = db2.query(ProxyNode).filter(ProxyNode.id == nid).first()
            if node is None:
                continue
            node.latency_ms = latency_ms
            node.last_checked_at = now
            node.updated_at = now
            node.check_count = int(getattr(node, "check_count", 0) or 0) + 1
            if ok:
                node.status = "healthy"
                node.exit_ip = str(exit_ip or "")[:64]
                node.fail_count = 0
                node.success_count = int(getattr(node, "success_count", 0) or 0) + 1
                node.last_error = ""
                healthy += 1
            else:
                node.status = "dead"
                node.fail_count = int(node.fail_count or 0) + 1
                node.last_error = _redact_proxy_error(str(err or "连接失败"))
                dead += 1
        db2.commit()
        invalidate_proxy_pool_cache()
    finally:
        db2.close()

    return {"checked": len(outcomes), "healthy": healthy, "dead": dead}


def auto_assign_proxies(
    db: Session, *, account_names: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Balance enabled healthy (or unchecked) proxies across accounts."""
    enabled_nodes = (
        db.query(ProxyNode)
        .filter(ProxyNode.enabled.is_(True))
        .order_by(ProxyNode.id.asc())
        .all()
    )
    pool = [n for n in enabled_nodes if n.status == "healthy"]
    if not pool:
        pool = [n for n in enabled_nodes if n.status != "dead"]
    if not pool:
        raise ValueError("代理池中没有可用（健康或未检测）的启用代理")

    pool_urls = [u for u in (decrypt_proxy_url(str(n.url or "")) for n in pool) if u]
    if not pool_urls:
        raise ValueError("代理池中没有可解密的有效代理")

    targets = (
        [str(a).strip() for a in account_names if str(a).strip()]
        if account_names
        else list_account_names()
    )
    assigned: List[Dict[str, str]] = []
    for idx, acc in enumerate(targets):
        chosen = pool_urls[idx % len(pool_urls)]
        set_account_profile(acc, proxy=chosen)
        assigned.append({"account_name": acc, "masked_url": mask_proxy_url(chosen)})
    return {"assigned_count": len(assigned), "pool_size": len(pool_urls), "assignments": assigned}


def clear_assigned_proxies(account_names: Optional[List[str]] = None) -> Dict[str, Any]:
    """Unbind proxies from the specified accounts (or all accounts if omitted)."""
    targets = (
        [str(a).strip() for a in account_names if str(a).strip()]
        if account_names
        else list_account_names()
    )
    cleared_accounts: List[str] = []
    for acc in targets:
        if get_account_proxy(acc):
            set_account_profile(acc, proxy="")
            cleared_accounts.append(acc)
    return {"cleared_count": len(cleared_accounts), "accounts": cleared_accounts}


def record_proxy_runtime_outcome(
    raw_url: str, *, ok: bool, flood_wait: bool = False
) -> None:
    """Safely record runtime outcome / FloodWait hit for a matching pool proxy node."""
    target = str(raw_url or "").strip()
    if not target:
        return
    try:
        session_local = get_session_local()
        db = session_local()
        try:
            changed = False
            for node in db.query(ProxyNode).all():
                if decrypt_proxy_url(str(node.url or "")) == target:
                    node.check_count = int(getattr(node, "check_count", 0) or 0) + 1
                    if ok:
                        node.success_count = int(getattr(node, "success_count", 0) or 0) + 1
                        node.fail_count = 0
                    else:
                        node.fail_count = int(node.fail_count or 0) + 1
                    if flood_wait:
                        node.flood_count = int(getattr(node, "flood_count", 0) or 0) + 1
                    node.updated_at = _naive_utc_now()
                    changed = True
                    break
            if changed:
                db.commit()
                invalidate_proxy_pool_cache()
        finally:
            db.close()
    except Exception:
        pass


def reassign_degraded_proxies(db: Session) -> Dict[str, Any]:
    """Reassign accounts currently bound to dead/disabled/degraded proxies onto healthy nodes."""
    all_nodes = db.query(ProxyNode).order_by(ProxyNode.id.asc()).all()
    node_meta: Dict[str, tuple[ProxyNode, int, bool]] = {}
    healthy_candidates: List[tuple[int, int, int, str]] = []
    for node in all_nodes:
        raw = decrypt_proxy_url(str(node.url or ""))
        if not raw:
            continue
        score, _rate, degraded = compute_proxy_health(node)
        node_meta[raw] = (node, score, degraded)
        if node.enabled and node.status == "healthy" and not degraded:
            lat = int(node.latency_ms) if node.latency_ms is not None else 999999
            healthy_candidates.append((-score, lat, int(node.id), raw))

    assigned_map = _count_assigned_accounts()
    affected_accounts: List[str] = []
    for url, accs in assigned_map.items():
        info = node_meta.get(url)
        if info is None:
            continue
        node, _score, degraded = info
        if (not node.enabled) or node.status == "dead" or degraded:
            for acc in accs:
                if acc not in affected_accounts:
                    affected_accounts.append(acc)

    affected_accounts.sort()
    if not affected_accounts:
        return {
            "reassigned_count": 0,
            "affected_accounts": [],
            "pool_size": len(healthy_candidates),
            "assignments": [],
        }

    healthy_candidates.sort()
    pool_urls = [item[3] for item in healthy_candidates]
    if not pool_urls:
        raise ValueError("代理池中没有健康的备用代理可供切换")

    assignments: List[Dict[str, str]] = []
    for idx, acc in enumerate(affected_accounts):
        chosen = pool_urls[idx % len(pool_urls)]
        set_account_profile(acc, proxy=chosen)
        assignments.append({"account_name": acc, "masked_url": mask_proxy_url(chosen)})

    return {
        "reassigned_count": len(assignments),
        "affected_accounts": affected_accounts,
        "pool_size": len(pool_urls),
        "assignments": assignments,
    }


def _find_pool_candidates(db: Session, *, exclude_urls: Optional[set[str]] = None) -> List[str]:
    rows = (
        db.query(ProxyNode)
        .filter(ProxyNode.enabled.is_(True), ProxyNode.status == "healthy")
        .order_by(ProxyNode.latency_ms.asc().nullslast(), ProxyNode.id.asc())
        .all()
    )
    excl = exclude_urls or set()
    urls: List[str] = []
    for row in rows:
        raw = decrypt_proxy_url(str(row.url or ""))
        if raw and raw not in excl:
            urls.append(raw)
    return urls


def resolve_proxy_for_account(
    account_name: str,
    *,
    fallback_global: Optional[str] = None,
    settings: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Resolve an account's effective proxy with pool health check, failover, and anti-leak breaker."""
    if settings is None:
        try:
            from backend.services.config import get_config_service

            settings = get_config_service().get_global_settings()
        except Exception:
            settings = {}

    strict_no_direct = bool((settings or {}).get("proxy_strict_no_direct", False))
    auto_failover = bool((settings or {}).get("proxy_auto_failover", True))
    bound_proxy = get_account_proxy(account_name)
    effective = bound_proxy or (fallback_global.strip() if isinstance(fallback_global, str) and fallback_global.strip() else None)

    try:
        session_local = get_session_local()
        db = session_local()
    except Exception:
        if not effective and strict_no_direct:
            raise ProxyCircuitBreakerError(
                f"账号 {account_name} 未配置可用代理，已触发防裸奔熔断阻止直连"
            )
        return effective

    try:
        if effective:
            status_map = _get_proxy_status_map(db)
            matched_info = status_map.get(effective)
            if matched_info is not None and (matched_info[0] == "dead" or not matched_info[1]):
                if auto_failover:
                    candidates = _find_pool_candidates(db, exclude_urls={effective})
                    if candidates:
                        chosen = candidates[0]
                        set_account_profile(account_name, proxy=chosen)
                        logger.info(
                            "Proxy failover for %s: %s -> %s",
                            account_name,
                            mask_proxy_url(effective),
                            mask_proxy_url(chosen),
                        )
                        return chosen
                if strict_no_direct:
                    raise ProxyCircuitBreakerError(
                        f"账号 {account_name} 绑定代理不可用 ({mask_proxy_url(effective)})，已触发防裸奔熔断"
                    )
            return effective

        # No proxy bound and no global proxy
        if strict_no_direct:
            if auto_failover:
                candidates = _find_pool_candidates(db)
                if candidates:
                    chosen = candidates[0]
                    set_account_profile(account_name, proxy=chosen)
                    logger.info(
                        "Assigned healthy pool proxy for %s: %s",
                        account_name,
                        mask_proxy_url(chosen),
                    )
                    return chosen
            raise ProxyCircuitBreakerError(
                f"账号 {account_name} 未配置可用代理，防裸奔熔断阻止直连"
            )
        return None
    finally:
        db.close()
