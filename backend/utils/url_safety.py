"""Shared outbound URL SSRF validation and lightweight JSON path extractor."""

from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlparse

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "fd00:ec2::254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
    }
)

_SAFE_VAR_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,31}$")


def is_safe_outbound_url(url: str) -> bool:
    """Validate that an outbound HTTP(S) URL does not target cloud metadata or link-local ranges."""
    url_str = str(url or "").strip()
    low = url_str.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return False
    parsed = urlparse(url_str)
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _BLOCKED_METADATA_HOSTS:
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            return False
    except ValueError:
        pass
    return True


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
