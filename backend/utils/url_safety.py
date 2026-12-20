"""Shared outbound URL SSRF validation, regex ReDoS guard, and lightweight JSON path extractor."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "fd00:ec2::254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
    }
)

_SAFE_VAR_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")

# Detects classic nested-quantifier ReDoS patterns like (a+)+, (.*)*, (\w+)+, (a|aa)+
_REDOS_NESTED_QUANTIFIER_RE = re.compile(
    r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\s*\d+\s*,)"
)


def _parse_obfuscated_ip(host: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse standard IPv4/IPv6 as well as integer/hex/octal single-token IPv4 encodings."""
    cleaned = host.strip("[]")
    try:
        ip = ipaddress.ip_address(cleaned)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        return ip
    except ValueError:
        pass

    # Single-integer IPv4 bypasses e.g. http://2852039166/ or http://0xa9fea9fe/
    try:
        if cleaned.startswith("0x") or cleaned.startswith("0X"):
            val = int(cleaned, 16)
        elif cleaned.isdigit():
            val = int(cleaned, 10)
        elif cleaned.startswith("0") and all(c in "01234567" for c in cleaned):
            val = int(cleaned, 8)
        else:
            val = -1
        if 0 <= val <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(val)
    except ValueError:
        pass

    # Dotted hex/octal IPv4 e.g. 0xa9.0xfe.0xa9.0xfe or 0251.0376.0251.0376
    parts = cleaned.split(".")
    if len(parts) == 4:
        octets = []
        for p in parts:
            try:
                if p.startswith(("0x", "0X")):
                    num = int(p, 16)
                elif len(p) > 1 and p.startswith("0") and all(c in "01234567" for c in p):
                    num = int(p, 8)
                elif p.isdigit():
                    num = int(p, 10)
                else:
                    return None
                if not (0 <= num <= 255):
                    return None
                octets.append(num)
            except ValueError:
                return None
        return ipaddress.IPv4Address(bytes(octets))

    return None


def _is_disallowed_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, strict_private: bool
) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if str(ip) in _BLOCKED_METADATA_HOSTS:
        return True
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return True
    if strict_private and (ip.is_private or ip.is_loopback):
        return True
    return False


def is_safe_outbound_url(
    url: str, *, block_private: Optional[bool] = None, resolve_dns: bool = True
) -> bool:
    """Validate that an outbound HTTP(S) URL does not target cloud metadata, link-local, or disallowed hosts.

    When resolve_dns is enabled, resolves hostnames via socket.getaddrinfo and blocks any URL whose
    resolved A/AAAA records include metadata, link-local, reserved, or (under strict_private)
    private/loopback addresses to defend against DNS rebinding / nip.io SSRF bypasses.
    """
    url_str = str(url or "").strip()
    if not url_str or len(url_str) > 2048:
        return False
    # Reject control chars / header injection payloads
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url_str):
        return False

    low = url_str.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False

    try:
        parsed = urlparse(url_str)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port or (443 if low.startswith("https://") else 80)
    except ValueError:
        return False
    if not host or host in _BLOCKED_METADATA_HOSTS:
        return False

    strict_private = (
        block_private
        if block_private is not None
        else os.getenv("APP_BLOCK_PRIVATE_WEBHOOKS", "").strip().lower() in ("1", "true", "yes")
    )

    if strict_private and (host == "localhost" or host.endswith(".localhost") or host.endswith(".internal")):
        return False

    ip = _parse_obfuscated_ip(host)
    if ip is not None:
        if _is_disallowed_ip(ip, strict_private=strict_private):
            return False
        return True

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            # Unresolvable domain cannot be connected to; allow validation in offline/test environments
            infos = []
        except OSError:
            return False

        for entry in infos:
            sockaddr = entry[4]
            if not sockaddr:
                continue
            resolved_ip = _parse_obfuscated_ip(str(sockaddr[0]))
            if resolved_ip is not None and _is_disallowed_ip(
                resolved_ip, strict_private=strict_private
            ):
                return False

    return True


async def is_safe_outbound_url_async(
    url: str, *, block_private: Optional[bool] = None, resolve_dns: bool = True
) -> bool:
    """Non-blocking async wrapper around is_safe_outbound_url (offloads DNS off the event loop)."""
    import asyncio

    if not resolve_dns:
        return is_safe_outbound_url(url, block_private=block_private, resolve_dns=False)
    return await asyncio.to_thread(
        is_safe_outbound_url, url, block_private=block_private, resolve_dns=True
    )


async def is_safe_proxy_host_async(host: str, port: int) -> bool:
    """Validate proxy target host against cloud metadata & link-local SSRF (obfuscated IPs & DNS)."""
    h = str(host or "").strip().lower().rstrip(".")
    if not h or h in _BLOCKED_METADATA_HOSTS:
        return False
    ip = _parse_obfuscated_ip(h)
    if ip is not None:
        return not _is_disallowed_ip(ip, strict_private=False)
    import asyncio

    def _check_dns() -> bool:
        try:
            infos = socket.getaddrinfo(h, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return True
        except OSError:
            return False
        for entry in infos:
            sockaddr = entry[4]
            if not sockaddr:
                continue
            rip = _parse_obfuscated_ip(str(sockaddr[0]))
            if rip is not None and _is_disallowed_ip(rip, strict_private=False):
                return False
        return True

    return await asyncio.to_thread(_check_dns)


def parse_set_cookie_pairs(raw_cookies: List[str]) -> Dict[str, str]:
    """Extract cookie name=value pairs from raw Set-Cookie header lines (stripping attributes)."""
    pairs: Dict[str, str] = {}
    for line in raw_cookies or []:
        first = str(line or "").split(";", 1)[0].strip()
        if "=" not in first:
            continue
        name, val = first.split("=", 1)
        name = name.strip()
        if name:
            pairs[name] = val.strip()
    return pairs


async def safe_fetch_bounded(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    json_body: Any = None,
    content: Optional[bytes] = None,
    timeout: float = 15.0,
    max_bytes: int = 262144,
    max_redirects: int = 0,
    block_private: Optional[bool] = None,
    response_headers_out: Optional[Dict[str, str]] = None,
    set_cookies_out: Optional[List[str]] = None,
    proxy: Optional[str] = None,
) -> Tuple[int, str, str]:
    """Perform an SSRF-safe, redirect-validated, byte-capped streaming HTTP request."""
    import httpx

    current_url = str(url or "").strip()
    if not await is_safe_outbound_url_async(current_url, block_private=block_private):
        raise ValueError(f"Unsafe outbound URL blocked: {current_url}")

    cur_method = str(method or "GET").strip().upper()
    req_headers = dict(headers or {})
    req_json = json_body
    req_content = content
    cap = max(1024, int(max_bytes))
    hops = max(0, int(max_redirects))

    client_kwargs: Dict[str, Any] = {"timeout": timeout, "follow_redirects": False}
    clean_proxy = str(proxy or "").strip()
    if clean_proxy:
        parsed_proxy = urlparse(clean_proxy if "://" in clean_proxy else f"http://{clean_proxy}")
        proxy_host = (parsed_proxy.hostname or "").strip()
        proxy_port = parsed_proxy.port or (
            1080 if (parsed_proxy.scheme or "").lower().startswith("socks") else 8080
        )
        if not proxy_host or not await is_safe_proxy_host_async(proxy_host, proxy_port):
            raise ValueError(f"Unsafe proxy target blocked: {proxy_host}")
        if clean_proxy.lower().startswith("socks5h://"):
            clean_proxy = "socks5://" + clean_proxy[len("socks5h://") :]
        elif "://" not in clean_proxy:
            clean_proxy = f"http://{clean_proxy}"
        client_kwargs["proxy"] = clean_proxy

    async with httpx.AsyncClient(**client_kwargs) as http_client:
        for hop in range(hops + 1):
            req_kwargs: Dict[str, Any] = {"headers": req_headers}
            if cur_method not in ("GET", "HEAD"):
                if req_json is not None:
                    req_kwargs["json"] = req_json
                elif req_content is not None:
                    req_kwargs["content"] = req_content

            async with http_client.stream(cur_method, current_url, **req_kwargs) as resp:
                status_code = int(resp.status_code)
                if status_code in (301, 302, 303, 307, 308) and hop < hops:
                    loc = str(resp.headers.get("location") or "").strip()
                    if loc:
                        next_url = urljoin(current_url, loc)
                        if not await is_safe_outbound_url_async(next_url, block_private=block_private):
                            raise ValueError(f"Unsafe redirect target blocked: {next_url}")
                        # Strip sensitive auth/cookie headers on cross-origin redirect
                        prev_origin = (urlparse(current_url).scheme, urlparse(current_url).netloc.lower())
                        next_origin = (urlparse(next_url).scheme, urlparse(next_url).netloc.lower())
                        if next_origin != prev_origin:
                            req_headers = {
                                k: v
                                for k, v in req_headers.items()
                                if k.lower() not in ("authorization", "proxy-authorization", "cookie")
                            }
                        current_url = next_url
                        if status_code == 303 or (status_code in (301, 302) and cur_method == "POST"):
                            cur_method = "GET"
                            req_json = None
                            req_content = None
                        continue

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = cap - total
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        total += remaining
                        break
                    chunks.append(chunk)
                    total += len(chunk)

                encoding = resp.encoding or "utf-8"
                body_text = b"".join(chunks).decode(encoding, errors="replace")
                if response_headers_out is not None:
                    for hk, hv in resp.headers.items():
                        response_headers_out[str(hk).lower()] = str(hv)
                if set_cookies_out is not None:
                    if hasattr(resp.headers, "get_list"):
                        set_cookies_out.extend(str(c) for c in resp.headers.get_list("set-cookie"))
                    else:
                        sc = resp.headers.get("set-cookie")
                        if sc:
                            set_cookies_out.append(str(sc))
                return status_code, body_text, current_url

    raise ValueError("Too many redirects")


def validate_safe_regex(pattern: str, *, max_len: int = 300) -> str:
    """Compile-check a user-supplied regex and reject obvious catastrophic-backtracking ReDoS patterns."""
    text = str(pattern or "")
    if len(text) > max_len:
        raise ValueError(f"正则表达式长度不能超过 {max_len} 字符")
    if _REDOS_NESTED_QUANTIFIER_RE.search(text):
        raise ValueError("正则表达式包含可能导致性能卡死的嵌套量词（如 (a+)+），请简化写法")
    try:
        re.compile(text)
    except re.error as exc:
        raise ValueError(f"正则表达式语法有误: {exc}") from exc
    return text


def sanitize_var_name(name: Any, default: str = "") -> str:
    cleaned = str(name or "").strip()
    if not cleaned:
        return default
    if _SAFE_VAR_NAME_RE.match(cleaned):
        return cleaned
    return default


def extract_json_path(data: Any, path: str) -> str:
    """Extract a scalar/string value via dot-notation path like 'data.user.points' or 'items.0.code'."""
    cur = data
    for raw_part in str(path or "").strip().split("."):
        part = raw_part.strip()
        if not part:
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                idx = int(part)
                cur = cur[idx]
            except (ValueError, IndexError):
                return ""
        else:
            return ""
    if cur is None:
        return ""
    if isinstance(cur, (dict, list)):
        import json

        return json.dumps(cur, ensure_ascii=False)[:300]
    return str(cur).strip()
