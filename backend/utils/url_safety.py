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
        "169.254.169.253",
        "169.254.169.123",
        "fd00:ec2::254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
        "metadata",
        "instance-data",
    }
)

# Non-routable / special-purpose ranges that must always be blocked for SSRF defense
_ALWAYS_BLOCKED_IPV4_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),          # "This" network (RFC 1122)
    ipaddress.ip_network("100.64.0.0/10"),      # CGNAT / Shared Address Space (RFC 6598)
    ipaddress.ip_network("169.254.0.0/16"),     # Link-local & Cloud IMDS
    ipaddress.ip_network("192.0.0.0/24"),       # IETF Protocol Assignments
    ipaddress.ip_network("192.0.2.0/24"),       # TEST-NET-1
    ipaddress.ip_network("198.18.0.0/15"),      # Benchmarking (RFC 2544)
    ipaddress.ip_network("198.51.100.0/24"),    # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),     # TEST-NET-3
    ipaddress.ip_network("224.0.0.0/4"),        # Multicast
    ipaddress.ip_network("240.0.0.0/4"),        # Reserved / Broadcast
)

_ALWAYS_BLOCKED_IPV6_NETS = (
    ipaddress.ip_network("::/128"),             # Unspecified
    ipaddress.ip_network("fe80::/10"),          # Link-local
    ipaddress.ip_network("ff00::/8"),           # Multicast
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IMDSv2 IPv6
    ipaddress.ip_network("100::/64"),           # Discard-Only (RFC 6666)
    ipaddress.ip_network("2001:db8::/32"),      # Documentation
)

_NAT64_WELL_KNOWN_NET = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_USE_NET = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_TRANSLATED_NET = ipaddress.ip_network("::ffff:0:0:0/96")
_IPV4_COMPAT_NET = ipaddress.ip_network("::/96")

_ALLOWED_PROXY_SCHEMES = frozenset({"http", "https", "socks4", "socks4a", "socks5", "socks5h"})

_SAFE_VAR_NAME_RE = re.compile(r"^[a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_\u4e00-\u9fff]{0,31}$")

# Detects nested-quantifier and overlapping-alternation ReDoS patterns like (a+)+, (.*)*, (\d{1,9}){1,9}, (a|aa)+
_REDOS_NESTED_QUANTIFIER_RE = re.compile(
    r"\((?:[^()\\]|\\.)*(?:[+*]|\{\s*\d+\s*,\s*\d*\s*\}|\|)(?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\s*\d+\s*,)"
)


def _parse_int_part(token: str) -> Optional[int]:
    if not token:
        return None
    try:
        if token.startswith(("0x", "0X")):
            return int(token, 16)
        if len(token) > 1 and token.startswith("0") and all(c in "01234567" for c in token):
            return int(token, 8)
        if token.isdigit():
            return int(token, 10)
    except ValueError:
        return None
    return None


def _parse_obfuscated_ip(host: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse standard IPv4/IPv6 as well as integer/hex/octal/shortened inet_aton IPv4 encodings."""
    cleaned = host.strip("[]")
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(cleaned)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        return ip
    except ValueError:
        pass

    # Single-integer IPv4 bypasses e.g. http://2852039166/ or http://0xa9fea9fe/
    single_val = _parse_int_part(cleaned)
    if single_val is not None and 0 <= single_val <= 0xFFFFFFFF:
        return ipaddress.IPv4Address(single_val)

    # Dotted inet_aton forms: 2-part (a.b), 3-part (a.b.c), 4-part (a.b.c.d) in dec/hex/oct
    parts = cleaned.split(".")
    if 2 <= len(parts) <= 4:
        nums = [_parse_int_part(p) for p in parts]
        if any(n is None for n in nums):
            return None
        parsed_nums = [n for n in nums if n is not None]
        if len(parsed_nums) == 4:
            if all(0 <= n <= 255 for n in parsed_nums):
                return ipaddress.IPv4Address(bytes(parsed_nums))
            return None
        if len(parsed_nums) == 3:
            a, b, c = parsed_nums
            if 0 <= a <= 255 and 0 <= b <= 255 and 0 <= c <= 0xFFFF:
                return ipaddress.IPv4Address((a << 24) | (b << 16) | c)
            return None
        if len(parsed_nums) == 2:
            a, b = parsed_nums
            if 0 <= a <= 255 and 0 <= b <= 0xFFFFFF:
                return ipaddress.IPv4Address((a << 24) | b)
            return None

    return None


def _extract_embedded_ipv4s(ip: ipaddress.IPv6Address) -> List[ipaddress.IPv4Address]:
    """Extract all IPv4 addresses embedded inside IPv6 transition/translation mechanisms."""
    embedded: List[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        embedded.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        embedded.append(ip.sixtofour)
    if ip.teredo is not None:
        server_v4, client_v4 = ip.teredo
        embedded.append(server_v4)
        embedded.append(client_v4)
    packed = ip.packed
    if ip in _NAT64_WELL_KNOWN_NET or ip in _NAT64_LOCAL_USE_NET or ip in _IPV4_TRANSLATED_NET:
        embedded.append(ipaddress.IPv4Address(packed[12:16]))
    elif ip in _IPV4_COMPAT_NET and ip not in (
        ipaddress.IPv6Address("::"),
        ipaddress.IPv6Address("::1"),
    ):
        embedded.append(ipaddress.IPv4Address(packed[12:16]))
    return embedded


def _is_disallowed_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, strict_private: bool
) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        for v4 in _extract_embedded_ipv4s(ip):
            if _is_disallowed_ip(v4, strict_private=strict_private):
                return True
        if str(ip) in _BLOCKED_METADATA_HOSTS:
            return True
        if any(ip in net for net in _ALWAYS_BLOCKED_IPV6_NETS):
            return True
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            return True
        if strict_private and (ip.is_private or ip.is_loopback):
            return True
        return False

    if str(ip) in _BLOCKED_METADATA_HOSTS:
        return True
    if any(ip in net for net in _ALWAYS_BLOCKED_IPV4_NETS):
        return True
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return True
    if strict_private and (ip.is_private or ip.is_loopback):
        return True
    return False


def _resolve_strict_private(block_private: Optional[bool]) -> bool:
    if block_private is not None:
        return block_private
    raw = os.getenv("APP_BLOCK_PRIVATE_WEBHOOKS", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def _has_backslash_in_authority(url_str: str) -> bool:
    """Reject backslashes in the authority section to prevent WHATWG vs RFC3986 parser differentials."""
    scheme_idx = url_str.find("://")
    if scheme_idx < 0:
        return False
    rest = url_str[scheme_idx + 3 :]
    authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
    return "\\" in authority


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
    if _has_backslash_in_authority(url_str):
        return False

    try:
        parsed = urlparse(url_str)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        port = parsed.port or (443 if low.startswith("https://") else 80)
    except ValueError:
        return False
    if not host or host in _BLOCKED_METADATA_HOSTS:
        return False

    strict_private = _resolve_strict_private(block_private)

    if strict_private and (
        host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".internal")
        or host.endswith(".local")
    ):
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


def _resolve_pinned_safe_ip(host: str, port: int, *, strict_private: bool) -> str:
    """Resolve host once, verify every returned IP is safe, and return a pinned IP to defeat DNS rebinding."""
    cleaned = str(host or "").strip().lower().rstrip(".")
    if not cleaned or cleaned in _BLOCKED_METADATA_HOSTS:
        raise ValueError(f"Unsafe outbound host blocked: {host}")
    if strict_private and (
        cleaned == "localhost"
        or cleaned.endswith(".localhost")
        or cleaned.endswith(".internal")
        or cleaned.endswith(".local")
    ):
        raise ValueError(f"Unsafe private host blocked: {host}")

    literal_ip = _parse_obfuscated_ip(cleaned)
    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip, strict_private=strict_private):
            raise ValueError(f"Unsafe outbound IP blocked: {literal_ip}")
        return str(literal_ip)

    infos = socket.getaddrinfo(cleaned, port, type=socket.SOCK_STREAM)
    validated_ips: List[str] = []
    for entry in infos:
        sockaddr = entry[4]
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0])
        resolved_ip = _parse_obfuscated_ip(raw_ip)
        if resolved_ip is None:
            continue
        if _is_disallowed_ip(resolved_ip, strict_private=strict_private):
            raise ValueError(f"Unsafe resolved target IP blocked for host: {host}")
        validated_ips.append(str(resolved_ip))

    if not validated_ips:
        raise ValueError(f"Could not resolve safe IP for host: {host}")
    return validated_ips[0]


def _build_ssrf_safe_transport(*, strict_private: bool) -> Any:
    """Build an httpx AsyncHTTPTransport that pins TCP connections to validated IPs (anti-DNS-rebinding)."""
    import asyncio
    import httpcore
    import httpx

    class _SSRFSafeNetworkBackend(httpcore.AsyncNetworkBackend):
        def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
            self._inner = inner

        async def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: Optional[float] = None,
            local_address: Optional[str] = None,
            socket_options: Any = None,
        ) -> Any:
            pinned_ip = await asyncio.to_thread(
                _resolve_pinned_safe_ip,
                host,
                port,
                strict_private=strict_private,
            )
            return await self._inner.connect_tcp(
                pinned_ip,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

        async def connect_unix_socket(
            self,
            path: str,
            timeout: Optional[float] = None,
            socket_options: Any = None,
        ) -> Any:
            raise ValueError("Unix domain socket outbound connections are blocked")

        async def sleep(self, seconds: float) -> None:
            await self._inner.sleep(seconds)

    transport = httpx.AsyncHTTPTransport()
    pool = getattr(transport, "_pool", None)
    inner_backend = getattr(pool, "_network_backend", None)
    if pool is not None and inner_backend is not None:
        pool._network_backend = _SSRFSafeNetworkBackend(inner_backend)
    return transport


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
    """Perform an SSRF-safe, DNS-rebinding-protected, redirect-validated, byte-capped streaming HTTP request."""
    import httpx

    strict_private = _resolve_strict_private(block_private)
    current_url = str(url or "").strip()
    if not await is_safe_outbound_url_async(current_url, block_private=strict_private):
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
        proxy_scheme = (parsed_proxy.scheme or "http").lower()
        if proxy_scheme not in _ALLOWED_PROXY_SCHEMES:
            raise ValueError(f"Unsupported proxy scheme blocked: {proxy_scheme}")
        proxy_host = (parsed_proxy.hostname or "").strip()
        proxy_port = parsed_proxy.port or (
            1080 if proxy_scheme.startswith("socks") else 8080
        )
        if not proxy_host or not await is_safe_proxy_host_async(proxy_host, proxy_port):
            raise ValueError(f"Unsafe proxy target blocked: {proxy_host}")
        if clean_proxy.lower().startswith("socks5h://"):
            clean_proxy = "socks5://" + clean_proxy[len("socks5h://") :]
        elif "://" not in clean_proxy:
            clean_proxy = f"http://{clean_proxy}"
        client_kwargs["proxy"] = clean_proxy
    else:
        client_kwargs["transport"] = _build_ssrf_safe_transport(
            strict_private=strict_private
        )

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
                        if not await is_safe_outbound_url_async(
                            next_url, block_private=strict_private
                        ):
                            raise ValueError(f"Unsafe redirect target blocked: {next_url}")
                        # Strip sensitive auth/cookie/api-key headers on cross-origin redirect
                        prev_origin = (urlparse(current_url).scheme, urlparse(current_url).netloc.lower())
                        next_origin = (urlparse(next_url).scheme, urlparse(next_url).netloc.lower())
                        if next_origin != prev_origin:
                            req_headers = {
                                k: v
                                for k, v in req_headers.items()
                                if k.lower()
                                not in (
                                    "authorization",
                                    "proxy-authorization",
                                    "cookie",
                                    "x-api-key",
                                )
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
