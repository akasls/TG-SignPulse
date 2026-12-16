"""Lightweight MCP stdio bridge for clients that only support local stdio servers.

Usage:
    TG_SIGNPULSE_URL=http://127.0.0.1:8080/mcp TG_SIGNPULSE_TOKEN=tgsp_... python -m backend.mcp_stdio
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    url = os.getenv("TG_SIGNPULSE_URL", "http://127.0.0.1:8080/mcp").strip()
    token = os.getenv("TG_SIGNPULSE_TOKEN", "").strip()
    if not token:
        sys.stderr.write("TG_SIGNPULSE_TOKEN environment variable is required.\n")
        return 1

    session_id = ""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        req = urllib.request.Request(
            url,
            data=line.encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    session_id = sid
                body = resp.read().decode("utf-8").strip()
                if body:
                    sys.stdout.write(body + "\n")
                    sys.stdout.flush()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(line)
                req_id = parsed.get("id")
            except Exception:
                req_id = None
            if req_id is not None:
                out = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"HTTP {exc.code}: {err_body[:300]}"},
                }
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            try:
                parsed = json.loads(line)
                req_id = parsed.get("id")
            except Exception:
                req_id = None
            if req_id is not None:
                out = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": str(exc)},
                }
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
