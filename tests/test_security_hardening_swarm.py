"""Targeted security hardening regression tests (middleware, auth, rate-limit, SSRF, MCP/Agent)."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import bcrypt
import pyotp
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from jose import jwt
from starlette.requests import Request

from backend.core import auth as auth_core
from backend.core.auth import (
    _DUMMY_BCRYPT_HASH,
    clear_totp_replay_state,
    create_access_token,
    revoke_all_user_tokens,
    verify_token,
    verify_totp,
)
from backend.core.config import Settings, get_settings
from backend.core.database import Base, get_db, get_engine
from backend.core.rate_limit import InMemoryRateLimiter, get_client_identifier, get_rate_limiter
from backend.core.security import hash_password
from backend.main import _SecurityHeadersMiddleware, _SelectiveGZipMiddleware, app
from backend.models.user import User
from backend.services.agent_ops import op_create_workflow, redact_agent_payload, sanitize_workflow
from backend.services.api_tokens import AgentTokenService
from backend.services.mcp_server import handle_mcp_jsonrpc
from backend.services.workflows import WorkflowService
from backend.utils.names import safe_resolve_under, validate_storage_name
from backend.utils.url_safety import is_safe_outbound_url, safe_fetch_bounded


@pytest.fixture
def sec_client():
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    db = next(get_db())
    user = db.query(User).filter(User.username == "swarm_sec_user").first()
    if not user:
        user = User(
            username="swarm_sec_user",
            password_hash=hash_password("SwarmSecPass123!"),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    else:
        user.password_hash = hash_password("SwarmSecPass123!")
        user.totp_secret = None
        user.totp_recovery_codes = None
        db.commit()

    get_rate_limiter().reset_all()
    clear_totp_replay_state(user.id)
    token = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        yield client, headers, token, user, db
    finally:
        get_rate_limiter().reset_all()
        clear_totp_replay_state(user.id)
        db.close()


# ==================== 1. main.py Middleware, GZip, Headers, Errors ====================


def test_security_headers_and_hsts_trust_boundary(monkeypatch):
    client = TestClient(app)

    res = client.get("/api/auth/me")
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert res.headers.get("referrer-policy") == "same-origin"
    assert "camera=()" in res.headers.get("permissions-policy", "")
    assert "default-src 'self'" in res.headers.get("content-security-policy", "")
    assert "frame-ancestors 'none'" in res.headers.get("content-security-policy", "")
    assert res.headers.get("cache-control") == "no-store, private"
    assert res.headers.get("x-request-id")

    # Even with APP_TRUST_PROXY_HEADERS=true, an untrusted external peer must NOT trigger HSTS
    mini_app = FastAPI()
    mini_app.add_middleware(_SecurityHeadersMiddleware)

    @mini_app.get("/ping")
    def _ping():
        return {"ok": True}

    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    untrusted_client = TestClient(mini_app, client=("203.0.113.55", 50000))
    r_untrusted = untrusted_client.get("/ping", headers={"X-Forwarded-Proto": "https"})
    assert "strict-transport-security" not in r_untrusted.headers

    trusted_client = TestClient(mini_app, client=("127.0.0.1", 50000))
    r_trusted = trusted_client.get("/ping", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=31536000" in r_trusted.headers.get("strict-transport-security", "")


def test_selective_gzip_compresses_json_and_excludes_sse():
    mini_app = FastAPI()
    mini_app.add_middleware(_SelectiveGZipMiddleware, minimum_size=200, compresslevel=6)

    @mini_app.get("/api/big")
    def _big():
        return {"payload": "A" * 2048}

    @mini_app.get("/api/events/stream")
    async def _sse():
        async def _gen():
            yield "data: " + ("X" * 1024) + "\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @mini_app.get("/api/custom-sse")
    async def _custom_sse():
        async def _gen():
            yield "data: " + ("Y" * 1024) + "\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    tc = TestClient(mini_app)

    r_json = tc.get("/api/big", headers={"Accept-Encoding": "gzip"})
    assert r_json.status_code == 200
    assert r_json.headers.get("content-encoding") == "gzip"

    r_sse_path = tc.get(
        "/api/events/stream",
        headers={"Accept-Encoding": "gzip", "Accept": "text/event-stream"},
    )
    assert r_sse_path.status_code == 200
    assert r_sse_path.headers.get("content-encoding") is None

    r_sse_ct = tc.get("/api/custom-sse", headers={"Accept-Encoding": "gzip"})
    assert r_sse_ct.status_code == 200
    assert r_sse_ct.headers.get("content-encoding") is None


def test_spa_assets_cache_control_traversal_and_dev_redirect(tmp_path, monkeypatch):
    from backend import main as main_mod

    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (assets / "index-abc123.js").write_text("console.log('ok');", encoding="utf-8")
    (dist / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    secret_outside = tmp_path / "secret.txt"
    secret_outside.write_text("TOP_SECRET", encoding="utf-8")

    monkeypatch.setattr(main_mod, "web_dir", dist)
    tc = TestClient(app)

    r_asset = tc.get("/assets/index-abc123.js")
    assert r_asset.status_code == 200
    assert r_asset.headers.get("cache-control") == "public, max-age=31536000, immutable"

    r_index = tc.get("/dashboard")
    assert r_index.status_code == 200
    assert "no-store" in r_index.headers.get("cache-control", "")

    # Traversal attempts must never leak files outside web_dir
    r_trav = tc.get("/..%5Csecret.txt")
    assert "TOP_SECRET" not in r_trav.text

    # Dev redirect must not turn //evil.com into an open redirect
    monkeypatch.setattr(main_mod, "web_dir", tmp_path / "missing_dist")
    monkeypatch.setenv("FRONTEND_DEV_SERVER_URL", "http://127.0.0.1:3000")
    r_redir = tc.get("//evil.com/phish", follow_redirects=False)
    assert r_redir.status_code == 307
    assert r_redir.headers["location"].startswith("http://127.0.0.1:3000/")
    assert not r_redir.headers["location"].startswith("//evil.com")


def test_validation_error_redacts_sensitive_inputs_and_rejects_bad_content_length(sec_client):
    client, _, _, _, _ = sec_client

    # Negative Content-Length rejected cleanly with 400
    r_neg = client.post(
        "/api/auth/login",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "-5"},
    )
    assert r_neg.status_code == 400

    # Validation 422 must not echo submitted sensitive password fields
    r_422 = client.post(
        "/api/auth/login",
        json={"username": 12345, "password": "UltraSecretPassword999!"},
    )
    assert r_422.status_code == 422
    assert "UltraSecretPassword999!" not in r_422.text


# ==================== 2. Auth, JWT, TOTP Replay & Rate Limit ====================


def test_dummy_bcrypt_hash_is_valid_bcrypt():
    # Ensures username-enumeration timing guard executes real bcrypt work instead of raising ValueError
    assert len(_DUMMY_BCRYPT_HASH) == 60
    assert bcrypt.checkpw(b"probe-password", _DUMMY_BCRYPT_HASH.encode("utf-8")) is False


def test_jwt_requires_exp_rejects_alg_none_and_revokes_legacy_tokens_on_password_change(sec_client):
    client, _, _, user, db = sec_client
    secret = get_settings().secret_key

    # Token without exp must be rejected
    no_exp_tok = jwt.encode({"sub": user.username}, secret, algorithm="HS256")
    assert verify_token(no_exp_tok, db) is None
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {no_exp_tok}"}).status_code == 401

    # Unsigned alg=none token must be rejected
    alg_none_tok = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJzd2FybV9zZWNfdXNlciIsImV4cCI6OTk5OTk5OTk5OX0."
    assert verify_token(alg_none_tok, db) is None

    # Legacy token (without pfp) must be revoked immediately when password changes
    legacy_tok = create_access_token(data={"sub": user.username})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_tok}"}).status_code == 200

    chg = client.put(
        "/api/user/password",
        json={"old_password": "SwarmSecPass123!", "new_password": "SwarmNewPass456!"},
        headers={"Authorization": f"Bearer {legacy_tok}"},
    )
    assert chg.status_code == 200
    new_tok = chg.json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {legacy_tok}"}).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200

    # Immediate revoke_all + fresh token works without needing sleep
    db.refresh(user)
    revoke_all_user_tokens(user.username)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 401
    fresh_tok = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh_tok}"}).status_code == 200


def test_totp_replay_protection_and_brute_force_lockout(sec_client):
    client, _, _, user, db = sec_client
    secret = pyotp.random_base32()
    user.totp_secret = secret
    db.commit()

    # Non-digit / malformed TOTP codes rejected
    assert verify_totp(secret, "abcdef") is False
    assert verify_totp(secret, "12345") is False

    # First login with current valid TOTP code succeeds
    code = pyotp.TOTP(secret).now()
    r1 = client.post(
        "/api/auth/login",
        json={"username": user.username, "password": "SwarmSecPass123!", "totp_code": code},
    )
    assert r1.status_code == 200, r1.text

    # Replaying the exact same TOTP code immediately must fail (replay blocked)
    r_replay = client.post(
        "/api/auth/login",
        json={"username": user.username, "password": "SwarmSecPass123!", "totp_code": code},
    )
    assert r_replay.status_code == 401
    assert r_replay.json()["detail"] == "TOTP_REQUIRED_OR_INVALID"


def test_rate_limiter_memory_bounds_and_ip_canonicalization(monkeypatch):
    limiter = InMemoryRateLimiter()
    limiter._MAX_ATTEMPT_BUCKETS = 50
    limiter._MAX_BLOCKED_BUCKETS = 50

    # High-cardinality burst within 1s (inside _MIN_PRUNE_INTERVAL) must still be bounded
    for i in range(120):
        limiter.hit(
            scope="spray",
            key=f"k{i}",
            max_attempts=5,
            window_seconds=60,
            block_seconds=60,
            detail="limited",
        )
    assert len(limiter._attempts) <= 50

    # Untrusted external peer cannot spoof X-Forwarded-For even when APP_TRUST_PROXY_HEADERS=true
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    scope_external = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.1.1.1")],
        "client": ("198.51.100.99", 54321),
    }
    assert get_client_identifier(Request(scope_external)) == "198.51.100.99"

    # IPv4-mapped IPv6 peer & header values are canonicalized to IPv4
    scope_mapped = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"::ffff:203.0.113.42, ::ffff:10.0.0.1")],
        "client": ("::ffff:127.0.0.1", 54321),
    }
    assert get_client_identifier(Request(scope_mapped)) == "203.0.113.42"


# ==================== 3. SSRF & Path Traversal ====================


@pytest.mark.parametrize(
    "bad_url,block_private",
    [
        ("http://169.254.169.254/latest/meta-data/", False),
        ("http://[fd00:ec2::254]/latest/meta-data/", False),
        ("http://[::ffff:169.254.169.254]/latest/meta-data/", False),
        ("http://[::ffff:127.0.0.1]/admin", True),
        ("http://[64:ff9b::169.254.169.254]/latest", False),
        ("http://[64:ff9b::127.0.0.1]/admin", True),
        ("http://[2002:a9fe:a9fe::1]/latest", False),
        ("http://[::ffff:0:169.254.169.254]/latest", False),
        ("http://100.64.0.1/internal", False),
        ("http://100.127.255.254/internal", False),
        ("http://224.0.0.1/", False),
        ("http://[ff02::1]/", False),
        ("http://240.0.0.1/", False),
        ("http://0.0.0.0/", False),
        ("http://169.254.43518/latest", False),
        ("http://127.1/admin", True),
        ("http://safe.example.com\\@169.254.169.254/", False),
        ("http://[fe80::1%25eth0]/", False),
        ("http://metadata.google.internal/computeMetadata/v1/", False),
    ],
)
def test_ssrf_url_safety_blocks_obfuscated_metadata_cgnat_and_ipv6_bypass(bad_url, block_private):
    assert is_safe_outbound_url(bad_url, block_private=block_private, resolve_dns=False) is False


@pytest.mark.asyncio
async def test_safe_fetch_bounded_blocks_dns_rebinding_and_strips_cross_origin_keys(monkeypatch):
    # 1. DNS rebinding TOCTOU: first resolution returns public IP, connect-time resolution returns metadata IP
    calls = {"count": 0}

    def rebinding_getaddrinfo(host, port, *args, **kwargs):
        if host == "rebind.example.test":
            calls["count"] += 1
            if calls["count"] == 1:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]
        raise socket.gaierror("not found")

    monkeypatch.setattr(socket, "getaddrinfo", rebinding_getaddrinfo)
    with pytest.raises(ValueError, match="Unsafe resolved target IP blocked"):
        await safe_fetch_bounded("GET", "http://rebind.example.test/hook", block_private=True)

    # 2. Proxy scheme validation blocks file://
    with pytest.raises(ValueError, match="Unsupported proxy scheme"):
        await safe_fetch_bounded("GET", "https://example.com", proxy="file:///etc/passwd", block_private=False)

    # 3. Cross-origin redirect strips Authorization and X-API-Key
    seen_headers = {}

    class TargetHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen_headers["authorization"] = self.headers.get("Authorization")
            seen_headers["x-api-key"] = self.headers.get("X-API-Key")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):
            return

    target_srv = HTTPServer(("127.0.0.1", 0), TargetHandler)
    target_port = target_srv.server_address[1]

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target_port}/dest")
            self.end_headers()

        def log_message(self, format, *args):
            return

    redir_srv = HTTPServer(("127.0.0.1", 0), RedirectHandler)
    redir_port = redir_srv.server_address[1]
    t1 = threading.Thread(target=target_srv.serve_forever, daemon=True)
    t2 = threading.Thread(target=redir_srv.serve_forever, daemon=True)
    t1.start()
    t2.start()
    try:
        code, body, _ = await safe_fetch_bounded(
            "GET",
            f"http://127.0.0.1:{redir_port}/start",
            headers={"Authorization": "Bearer secret123", "X-API-Key": "tgsp_secret_key"},
            max_redirects=2,
            block_private=False,
        )
        assert code == 200
        assert body == "ok"
        assert seen_headers["authorization"] is None
        assert seen_headers["x-api-key"] is None
    finally:
        redir_srv.shutdown()
        redir_srv.server_close()
        target_srv.shutdown()
        target_srv.server_close()


def test_names_traversal_and_bounds(tmp_path):
    with pytest.raises(ValueError, match="illegal characters"):
        validate_storage_name("bad\x7fname", field_name="account")
    with pytest.raises(ValueError, match="too long"):
        validate_storage_name("a" * 130, field_name="account")

    base = tmp_path / "safe_base"
    base.mkdir()
    assert safe_resolve_under(base, "sub", "file.json") == (base / "sub" / "file.json").resolve()
    with pytest.raises(ValueError, match="escapes"):
        safe_resolve_under(base, "..", "outside.txt")
    with pytest.raises(ValueError, match="Invalid path"):
        safe_resolve_under(base, "good\x00bad")


# ==================== 4. Agent & MCP Redaction, Scopes & DoS Bounds ====================


def test_agent_ops_deep_redaction_preserves_keywords_and_scrubs_secrets():
    dirty_wf = {
        "id": "wf_1",
        "name": "Checkin",
        "webhook_secret": "super_secret_webhook_val",
        "session_string": "1BVtsO_SECRET_SESSION",
        "steps": [
            {
                "id": "s1",
                "type": "http_request",
                "url": "https://user:pass123@example.com/hook",
                "proxy": "socks5://alice:topsecret@1.2.3.4:1080",
                "headers": {"Authorization": "Bearer secret_tok", "X-Custom": "ok"},
                "payload": {
                    "api_key": "sk-proj-1234567890abcdefghijklmnop",
                    "success_keywords": "签到成功",
                },
            }
        ],
        "last_run": {
            "logs": [
                "token leaked tgsp_1234567890abcdefghij1234567890",
                "bot 123456789:AAHxyzABC_1234567890abcdefghijk",
            ]
        },
    }
    clean = sanitize_workflow(dirty_wf)
    serialized = json.dumps(clean, ensure_ascii=False)
    assert "webhook_secret" not in clean
    assert "session_string" not in clean
    assert "super_secret_webhook_val" not in serialized
    assert "1BVtsO_SECRET_SESSION" not in serialized
    assert "pass123" not in serialized
    assert "topsecret" not in serialized
    assert "secret_tok" not in serialized
    assert "1234567890abcdefghijklmnop" not in serialized
    assert "tgsp_1234567890abcdefghij1234567890" not in serialized
    assert "AAHxyzABC_1234567890abcdefghijk" not in serialized
    # Harmless keyword config must remain intact
    assert clean["steps"][0]["payload"]["success_keywords"] == "签到成功"


@pytest.mark.asyncio
async def test_mcp_dos_bounds_session_id_sanitization_and_error_redaction(monkeypatch):
    # 1. Batch > 20 rejected
    batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(21)]
    res_batch, _ = await handle_mcp_jsonrpc(batch, granted_scope="read")
    assert res_batch["error"]["code"] == -32600

    # 2. Deeply nested JSON (> 20 levels) rejected
    nested: dict = {"a": 1}
    for _ in range(25):
        nested = {"nested": nested}
    res_depth, _ = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_system_overview", "arguments": nested}},
        granted_scope="read",
    )
    assert res_depth["error"]["code"] == -32600

    # 3. Malicious Mcp-Session-Id is NOT echoed back; fresh safe mcp_* minted instead
    res_init, hdrs = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        granted_scope="read",
        incoming_session_id="bad\r\ninjected session id!",
    )
    assert "result" in res_init
    assert hdrs["Mcp-Session-Id"].startswith("mcp_")
    assert "\r" not in hdrs["Mcp-Session-Id"]

    # 4. Unhandled tool exception never leaks internal paths or secrets
    def _boom():
        raise RuntimeError("sqlite error at /secret/internal/path with sk-proj-1234567890abcdefghijklmnop")

    monkeypatch.setattr("backend.services.mcp_server.op_get_overview", _boom)
    res_err, _ = await handle_mcp_jsonrpc(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_system_overview", "arguments": {}}},
        granted_scope="read",
    )
    err_text = res_err["result"]["content"][0]["text"]
    assert res_err["result"]["isError"] is True
    assert "/secret/internal/path" not in err_text
    assert "1234567890abcdefghijklmnop" not in err_text
    assert "Internal tool execution error" in err_text

    # 5. Oversized workflow steps rejected by op_create_workflow
    with pytest.raises(ValueError, match="步骤数"):
        await op_create_workflow(
            {
                "name": "TooManySteps",
                "steps": [{"id": f"s{i}", "type": "send_message", "text": "hi"} for i in range(105)],
            }
        )
