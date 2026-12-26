"""Production hardening regression tests: security, redaction, observability, and scheduler safety."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.config import Settings
from backend.core.database import Base, get_db, get_engine
from backend.core.logging_utils import SecretRedactionFilter, redact_sensitive_text
from backend.core.rate_limit import get_rate_limiter
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.config import ConfigService


@pytest.fixture
def auth_client():
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    db_gen = get_db()
    db = next(db_gen)
    user = db.query(User).filter(User.username == "hardening_user").first()
    if not user:
        user = User(
            username="hardening_user",
            password_hash=hash_password("HardeningPass123!"),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    else:
        user.password_hash = hash_password("HardeningPass123!")
        user.totp_secret = None
        db.commit()

    get_rate_limiter().reset_all()
    token = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        yield client, headers, token, user, db
    finally:
        get_rate_limiter().reset_all()
        db.close()


def test_secret_redaction_filter_masks_all_sensitive_patterns():
    sample = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.sig12345 "
        "bot=123456789:AAHxyzABC_1234567890abcdefghijk "
        "openai=sk-proj-1234567890abcdefghijklmnop "
        "fernet=enc:v1:gAAAAABnXYZ1234567890abcdef "
        "proxy=socks5://alice:supersecret@1.2.3.4:1080 "
        "hook=/api/workflows/webhook/wf_123/AbCdEfGhIjKlMnOpQr"
    )
    redacted = redact_sensitive_text(sample)
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "AAHxyzABC_1234567890abcdefghijk" not in redacted
    assert "1234567890abcdefghijklmnop" not in redacted
    assert "gAAAAABnXYZ1234567890abcdef" not in redacted
    assert "supersecret" not in redacted
    assert "AbCdEfGhIjKlMnOpQr" not in redacted
    assert "[REDACTED_JWT]" in redacted
    assert "[REDACTED_BOT_TOKEN]" in redacted
    assert "[REDACTED_API_KEY]" in redacted
    assert "[REDACTED_SECRET]" in redacted

    filt = SecretRedactionFilter()
    rec = logging.LogRecord(
        name="backend.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Token leaked: %s",
        args=("sk-proj-1234567890abcdefghijklmnop",),
        exc_info=None,
    )
    assert filt.filter(rec) is True
    assert "1234567890abcdefghijklmnop" not in rec.getMessage()


def test_import_all_configs_blocks_path_traversal_and_preserves_existing_secrets(tmp_path):
    svc = ConfigService()
    svc.workdir = tmp_path
    svc.signs_dir = tmp_path / "signs"
    svc.monitors_dir = tmp_path / "monitors"
    svc.signs_dir.mkdir(parents=True, exist_ok=True)
    svc.monitors_dir.mkdir(parents=True, exist_ok=True)

    # Seed existing live secrets in global settings
    svc.save_global_settings(
        {
            "telegram_bot_token": "999888777:AAHkeepThisSecretToken123456789",
            "notify_bark_url": "https://api.day.app/my_live_key/",
            "notify_webhook_url": "https://hooks.example.com/live-secret",
            "global_proxy": "socks5://u:p@10.0.0.1:1080",
            "log_retention_days": 14,
        }
    )

    # Crafted import with traversal names + scrubbed empty secrets
    payload = {
        "signs": {
            "../escape_sign": {"name": "../escape_sign", "account_name": "../../etc"},
        },
        "monitors": {
            "../../escape_monitor": {"keywords": "test"},
            "safe_monitor": {"keywords": "hello"},
        },
        "settings": {
            "global": {
                "telegram_bot_token": "",
                "notify_bark_url": "",
                "notify_webhook_url": "",
                "global_proxy": "",
                "log_retention_days": 30,
            }
        },
    }

    res = svc.import_all_configs(json.dumps(payload), overwrite=True)
    assert res["monitors_imported"] == 1
    assert (svc.monitors_dir / "safe_monitor" / "config.json").exists()
    assert not (tmp_path / "escape_monitor").exists()
    assert not (tmp_path / "escape_sign").exists()
    assert any("unsafe" in err.lower() for err in res["errors"])

    # Existing live secrets must NOT be wiped by scrubbed export re-import,
    # while non-secret fields like log_retention_days still update cleanly.
    updated_global = svc.get_global_settings()
    assert updated_global["telegram_bot_token"] == "999888777:AAHkeepThisSecretToken123456789"
    assert updated_global["notify_bark_url"] == "https://api.day.app/my_live_key/"
    assert updated_global["notify_webhook_url"] == "https://hooks.example.com/live-secret"
    assert updated_global["global_proxy"] == "socks5://u:p@10.0.0.1:1080"
    assert updated_global["log_retention_days"] == 30


def test_import_all_rejects_oversized_payload(auth_client):
    client, headers, _, _, _ = auth_client
    huge = "x" * (2_097_152 + 10)
    res = client.post(
        "/api/config/import/all",
        json={"config_json": huge, "overwrite": False},
        headers=headers,
    )
    assert res.status_code == 422


def test_totp_qrcode_rejects_query_string_token_and_accepts_bearer_header(auth_client):
    client, headers, token, _, _ = auth_client
    setup_res = client.post("/api/user/totp/setup", headers=headers)
    assert setup_res.status_code == 200

    # Query-string token must be rejected (prevents JWT leakage in URLs/logs)
    res_query = client.get(f"/api/user/totp/qrcode?token={token}")
    assert res_query.status_code == 401

    # Authorization header must succeed
    res_header = client.get("/api/user/totp/qrcode", headers=headers)
    assert res_header.status_code == 200
    assert res_header.headers["content-type"].startswith("image/png")


def test_user_password_endpoint_enforces_rate_limit(auth_client):
    client, headers, _, _, _ = auth_client
    statuses = []
    for _ in range(9):
        r = client.put(
            "/api/user/password",
            json={"old_password": "wrong", "new_password": "NewPassword123!"},
            headers=headers,
        )
        statuses.append(r.status_code)
    assert 429 in statuses


def test_request_id_header_and_readyz_probe(auth_client):
    client, _, _, _, _ = auth_client
    res = client.get("/healthz", headers={"X-Request-ID": "trace-abc-123"})
    assert res.status_code == 200
    assert res.headers.get("x-request-id") == "trace-abc-123"

    # Malicious/invalid request ID is replaced by generated safe ID
    res_bad = client.get("/healthz", headers={"X-Request-ID": "bad\r\nheader"})
    assert res_bad.status_code == 200
    assert res_bad.headers.get("x-request-id")
    assert "\r" not in res_bad.headers["x-request-id"]

    # Default Settings align with Docker / .env.example (port 8080, Asia/Shanghai)
    s = Settings()
    assert s.port == 8080
    assert s.timezone == "Asia/Shanghai"
    assert "http://localhost:8080" in s.cors_allow_origins


@pytest.mark.asyncio
async def test_scheduler_sync_jobs_handles_concurrent_calls_safely(monkeypatch):
    from backend import scheduler as sched_mod

    class _FakeScheduler:
        def __init__(self):
            self.jobs = {}
            self.running = True

        def get_jobs(self):
            return list(self.jobs.values())

        def add_job(self, func, trigger, id, args=None, replace_existing=True):
            self.jobs[id] = type("Job", (), {"id": id})()

        def reschedule_job(self, id, trigger):
            pass

        def remove_job(self, id):
            self.jobs.pop(id, None)

    monkeypatch.setattr(sched_mod, "scheduler", _FakeScheduler())
    await asyncio.gather(sched_mod.sync_jobs(), sched_mod.sync_jobs(), sched_mod.sync_jobs())


def test_webhook_rejects_invalid_secret_before_body_content_type_parsing(auth_client):
    client, headers, _, _, _ = auth_client
    # Plain curl-style POST without Content-Type must return 403 (not 422) for bad secret
    res = client.post(
        "/api/workflows/webhook/wf_nonexistent/wrong_secret_123456",
        content=b"plain-text-or-json-without-content-type",
    )
    assert res.status_code == 403


def test_server_side_logout_single_and_all_sessions_revocation(auth_client):
    import time as _time

    client, headers1, _, user, _ = auth_client
    token2 = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    headers2 = {"Authorization": f"Bearer {token2}"}

    # Both tokens initially valid
    assert client.get("/api/auth/me", headers=headers1).status_code == 200
    assert client.get("/api/auth/me", headers=headers2).status_code == 200

    # Logout single session revokes headers1 immediately while keeping headers2 valid
    out1 = client.post("/api/auth/logout", json={"all_sessions": False}, headers=headers1)
    assert out1.status_code == 200
    assert client.get("/api/auth/me", headers=headers1).status_code == 401
    assert client.get("/api/auth/me", headers=headers2).status_code == 200

    # Logout all_sessions revokes headers2 immediately
    out_all = client.post("/api/auth/logout", json={"all_sessions": True}, headers=headers2)
    assert out_all.status_code == 200
    assert client.get("/api/auth/me", headers=headers2).status_code == 401

    # A freshly issued token after revocation works cleanly
    _time.sleep(0.02)
    token3 = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token3}"}).status_code == 200


def test_websocket_first_frame_auth_and_single_use_ticket(auth_client):
    from starlette.websockets import WebSocketDisconnect

    client, headers, token, _, _ = auth_client

    # 1. Bad first-frame auth closes with 1008
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/workflows/ws/wf_nonexistent") as ws:
            ws.send_json({"type": "auth", "token": "invalid.jwt.token"})
            ws.receive_json()
    assert exc_info.value.code == 1008

    # 2. Valid first-frame auth succeeds and receives update frame
    with client.websocket_connect("/api/workflows/ws/wf_nonexistent") as ws:
        ws.send_json({"type": "auth", "token": token})
        msg = ws.receive_json()
        assert msg.get("type") in ("update", "done")

    # 3. Single-use WS ticket succeeds once and cannot be replayed
    t_res = client.post("/api/auth/ws-ticket", headers=headers)
    assert t_res.status_code == 200
    ticket = t_res.json()["ticket"]
    with client.websocket_connect(f"/api/workflows/ws/wf_nonexistent?ticket={ticket}") as ws:
        msg = ws.receive_json()
        assert msg.get("type") in ("update", "done")

    with pytest.raises(WebSocketDisconnect) as replay_exc:
        with client.websocket_connect(f"/api/workflows/ws/wf_nonexistent?ticket={ticket}") as ws:
            ws.receive_json()
    assert replay_exc.value.code == 1008


@pytest.mark.asyncio
async def test_maintenance_job_prunes_expired_login_logs():
    from datetime import timedelta

    from backend.models.login_log import LoginLog
    from backend.scheduler import _job_maintenance
    from backend.utils.time import utc_now

    db = next(get_db())
    old_log = LoginLog(
        username="old_audit_user",
        ip_address="127.0.0.1",
        detail="OLD_ENTRY",
        success=True,
        created_at=utc_now() - timedelta(days=120),
    )
    fresh_log = LoginLog(
        username="fresh_audit_user",
        ip_address="127.0.0.1",
        detail="FRESH_ENTRY",
        success=True,
        created_at=utc_now(),
    )
    db.add(old_log)
    db.add(fresh_log)
    db.commit()
    old_id, fresh_id = old_log.id, fresh_log.id
    db.close()

    await _job_maintenance()

    db2 = next(get_db())
    try:
        assert db2.query(LoginLog).filter(LoginLog.id == old_id).first() is None
        assert db2.query(LoginLog).filter(LoginLog.id == fresh_id).first() is not None
        # Cleanup test row
        db2.query(LoginLog).filter(LoginLog.id == fresh_id).delete()
        db2.commit()
    finally:
        db2.close()


def test_ssrf_blocks_dns_rebinding_to_metadata_and_private_ips(monkeypatch):
    import socket

    from backend.utils.url_safety import is_safe_outbound_url

    def fake_getaddrinfo(host, port, *args, **kwargs):
        mapping = {
            "meta.rebind.test": [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))],
            "local.rebind.test": [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))],
            "lan.rebind.test": [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", port))],
            "public.safe.test": [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
        }
        if host in mapping:
            return mapping[host]
        raise socket.gaierror("not found")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    assert is_safe_outbound_url("http://meta.rebind.test/latest") is False
    assert is_safe_outbound_url("http://local.rebind.test/hook", block_private=True) is False
    assert is_safe_outbound_url("http://lan.rebind.test/hook", block_private=True) is False
    assert is_safe_outbound_url("https://public.safe.test/hook", block_private=True) is True


@pytest.mark.asyncio
async def test_reap_expired_sms_login_sessions_disconnects_and_unlocks():
    import asyncio
    import time

    from backend.services.telegram import TelegramService, _login_sessions

    class DummyClient:
        def __init__(self):
            self.disconnected = False

        async def disconnect(self):
            self.disconnected = True

    stale_lock = asyncio.Lock()
    await stale_lock.acquire()
    fresh_lock = asyncio.Lock()
    await fresh_lock.acquire()

    stale_client = DummyClient()
    fresh_client = DummyClient()

    _login_sessions["stale_acc_+100"] = {
        "client": stale_client,
        "lock": stale_lock,
        "account_name": "stale_acc",
        "created_at": time.monotonic() - 600,
    }
    _login_sessions["fresh_acc_+200"] = {
        "client": fresh_client,
        "lock": fresh_lock,
        "account_name": "fresh_acc",
        "created_at": time.monotonic(),
    }

    try:
        reaped = await TelegramService().reap_expired_login_sessions(ttl_seconds=300)
        assert reaped >= 1
        assert "stale_acc_+100" not in _login_sessions
        assert stale_client.disconnected is True
        assert stale_lock.locked() is False

        assert "fresh_acc_+200" in _login_sessions
        assert fresh_client.disconnected is False
        assert fresh_lock.locked() is True
    finally:
        _login_sessions.pop("stale_acc_+100", None)
        _login_sessions.pop("fresh_acc_+200", None)
        if stale_lock.locked():
            stale_lock.release()
        if fresh_lock.locked():
            fresh_lock.release()


def test_sqlite_backup_creates_valid_db_and_rotates(tmp_path):
    import sqlite3

    from backend.core.database import backup_sqlite_database

    backup_dir = tmp_path / "backups"
    b1 = backup_sqlite_database(max_backups=2, backup_dir=backup_dir)
    b2 = backup_sqlite_database(max_backups=2, backup_dir=backup_dir)
    b3 = backup_sqlite_database(max_backups=2, backup_dir=backup_dir)

    assert b1 is not None and b2 is not None and b3 is not None
    files = sorted(backup_dir.glob("app_*.sqlite3"))
    assert len(files) == 2
    assert b3 in files

    conn = sqlite3.connect(str(b3))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "users" in tables
    finally:
        conn.close()


def test_config_export_import_account_metadata_excludes_secrets():
    from backend.services.config import ConfigService
    from backend.utils.tg_session import (
        delete_account_session_string,
        get_account_profile,
        set_account_profile,
        set_account_session_string,
    )

    acc_name = "meta_snapshot_acc"
    set_account_session_string(acc_name, "SUPER_SECRET_SESSION_STRING_VALUE")
    set_account_profile(
        acc_name,
        remark="主力签到号",
        proxy="socks5://user:pass@1.2.3.4:1080",
        tags=["vip", "main"],
        vars={"invite_code": "ABC123"},
    )

    svc = ConfigService()
    try:
        exported_raw = svc.export_all_configs(include_secrets=False)
        assert "SUPER_SECRET_SESSION_STRING_VALUE" not in exported_raw
        assert "user:pass@1.2.3.4" not in exported_raw

        exported = json.loads(exported_raw)
        meta = exported.get("account_metadata", {}).get(acc_name)
        assert meta == {
            "remark": "主力签到号",
            "tags": ["vip", "main"],
            "vars": {"invite_code": "ABC123"},
        }

        # Clear metadata then restore from snapshot
        set_account_profile(acc_name, remark="", tags=[], vars={})
        res = svc.import_all_configs(exported_raw, overwrite=False)
        assert res["account_metadata_imported"] >= 1
        restored = get_account_profile(acc_name)
        assert restored["remark"] == "主力签到号"
        assert restored["tags"] == ["vip", "main"]
        assert restored["vars"] == {"invite_code": "ABC123"}
    finally:
        delete_account_session_string(acc_name)


@pytest.mark.asyncio
async def test_workflow_ai_generator_mixin_heuristic_draft():
    from backend.services.workflows import get_workflow_service

    svc = get_workflow_service()
    res = await svc.generate_workflow_draft("每天早上 8 点去 @demo_sign_bot 点击签到按钮")
    assert res["draft"]["steps"]
    assert res["mode"] in ("local", "ai")


@pytest.mark.asyncio
async def test_safe_fetch_bounded_blocks_unsafe_redirect_and_caps_response_bytes():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from backend.utils.url_safety import safe_fetch_bounded

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect-meta":
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
                self.end_headers()
            elif self.path == "/huge":
                payload = b"A" * (128 * 1024)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(ValueError, match="Unsafe redirect target"):
            await safe_fetch_bounded(
                "GET",
                f"http://127.0.0.1:{port}/redirect-meta",
                max_redirects=3,
                block_private=False,
            )

        status_code, body, _ = await safe_fetch_bounded(
            "GET",
            f"http://127.0.0.1:{port}/huge",
            max_bytes=4096,
            max_redirects=0,
            block_private=False,
        )
        assert status_code == 200
        assert len(body) == 4096
    finally:
        server.shutdown()
        server.server_close()


def test_totp_encrypted_at_rest_and_single_use_recovery_codes(auth_client):
    import pyotp

    client, headers, _, user, db = auth_client
    setup_res = client.post("/api/user/totp/setup", headers=headers)
    assert setup_res.status_code == 200
    plain_secret = setup_res.json()["secret"]
    assert plain_secret

    code = pyotp.TOTP(plain_secret).now()
    enable_res = client.post("/api/user/totp/enable", json={"totp_code": code}, headers=headers)
    assert enable_res.status_code == 200
    recovery_codes = enable_res.json().get("recovery_codes") or []
    assert len(recovery_codes) == 8
    new_tok = enable_res.json().get("access_token")
    assert new_tok
    # Old pre-2FA JWT must be revoked
    assert client.get("/api/user/totp/status", headers=headers).status_code == 401
    headers = {"Authorization": f"Bearer {new_tok}"}

    db.refresh(user)
    assert user.totp_secret and user.totp_secret.startswith("enc:v1:")
    assert plain_secret not in user.totp_secret

    # Login using one-time recovery code succeeds once
    rec_code = recovery_codes[0]
    login_ok = client.post(
        "/api/auth/login",
        json={"username": user.username, "password": "HardeningPass123!", "totp_code": rec_code},
    )
    assert login_ok.status_code == 200
    assert login_ok.json().get("access_token")

    # Replaying the same recovery code fails
    login_replay = client.post(
        "/api/auth/login",
        json={"username": user.username, "password": "HardeningPass123!", "totp_code": rec_code},
    )
    assert login_replay.status_code == 401

    # Remaining recovery codes decremented to 7
    status_res = client.get("/api/user/totp/status", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["enabled"] is True
    assert status_res.json()["recovery_codes_remaining"] == 7

    # Disable TOTP cleanly
    dis_res = client.post(
        "/api/user/totp/disable",
        json={"totp_code": pyotp.TOTP(plain_secret).now()},
        headers=headers,
    )
    assert dis_res.status_code == 200


def test_sqlite_backup_api_logs_pagination_and_retired_routes(auth_client):
    client, headers, _, _, _ = auth_client

    # 1. SQLite backup trigger + list API
    create_res = client.post("/api/config/db-backups", headers=headers)
    assert create_res.status_code == 200
    body = create_res.json()
    assert body["success"] is True
    assert body["created"]["filename"].startswith("app_")
    assert len(body["items"]) >= 1

    list_res = client.get("/api/config/db-backups", headers=headers)
    assert list_res.status_code == 200
    assert any(it["filename"] == body["created"]["filename"] for it in list_res.json())

    # 2. Logs endpoints accept offset pagination cleanly
    assert client.get("/api/logs/tasks?limit=10&offset=0", headers=headers).status_code == 200
    assert client.get("/api/logs/login?limit=10&offset=0", headers=headers).status_code == 200

    # 3. Unused SSE /api/events route unmounted (404), retired web-chat catchall returns 410
    assert client.get("/api/events/logs", headers=headers).status_code == 404
    assert client.post("/api/web-chat/send", json={}, headers=headers).status_code == 410


def test_dry_run_follows_dag_branches_without_sibling_fallthrough(tmp_path, monkeypatch):
    from backend.services.workflows import WorkflowService

    svc = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(svc, "_workflows_dir", lambda: tmp_path / "wf_dag")
    (tmp_path / "wf_dag").mkdir(parents=True, exist_ok=True)

    wf = svc.create_workflow(
        name="分支演练测试",
        target_bot="@branch_bot",
        steps=[
            {
                "id": "cond_1",
                "type": "condition",
                "operator": "contains",
                "keywords": "已签到",
                "true_step_id": "step_true",
                "false_step_id": "step_false",
            },
            {"id": "step_true", "type": "send_message", "text": "TRUE_BRANCH_MSG"},
            {"id": "step_false", "type": "send_message", "text": "FALSE_BRANCH_MSG"},
        ],
        edges=[
            {"source": "cond_1", "target": "step_true", "branch": "true"},
            {"source": "cond_1", "target": "step_false", "branch": "false"},
        ],
    )

    res_true = svc.simulate_workflow_dry_run(wf["id"], sample_reply="今日已签到")
    true_statuses = {s["id"]: s["status"] for s in res_true["steps"]}
    assert true_statuses == {"cond_1": "pass", "step_true": "pass", "step_false": "skipped"}

    res_false = svc.simulate_workflow_dry_run(wf["id"], sample_reply="尚未打卡")
    false_statuses = {s["id"]: s["status"] for s in res_false["steps"]}
    assert false_statuses == {"cond_1": "pass", "step_false": "pass", "step_true": "skipped"}


def test_workflow_cycle_detection_and_retry_backoff(tmp_path, monkeypatch):
    from backend.services.workflow_modules.resilience import (
        compute_retry_backoff_seconds,
        detect_workflow_cycle,
    )
    from backend.services.workflows import WorkflowService

    assert detect_workflow_cycle(
        [{"id": "a", "type": "send_message"}, {"id": "b", "type": "send_message"}],
        [{"source": "a", "target": "b"}, {"source": "b", "target": "a"}],
    ) is not None

    svc = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(svc, "_workflows_dir", lambda: tmp_path / "wf_cyc")
    (tmp_path / "wf_cyc").mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError, match="循环回路"):
        svc.create_workflow(
            name="闭环流",
            target_bot="@loop_bot",
            steps=[
                {
                    "id": "c1",
                    "type": "condition",
                    "operator": "contains",
                    "keywords": "ok",
                    "true_step_id": "s2",
                },
                {"id": "s2", "type": "send_message", "text": "hi"},
            ],
            edges=[
                {"source": "c1", "target": "s2", "branch": "true"},
                {"source": "s2", "target": "c1"},
            ],
        )

    b0 = compute_retry_backoff_seconds(0)
    b1 = compute_retry_backoff_seconds(1)
    b2 = compute_retry_backoff_seconds(2)
    b9 = compute_retry_backoff_seconds(9)
    assert 1.5 <= b0 <= 1.95
    assert 3.0 <= b1 <= 3.45
    assert 6.0 <= b2 <= 6.45
    assert 12.0 <= b9 <= 12.45


def test_global_body_limit_hsts_and_strong_password_policy(auth_client, monkeypatch):
    from backend import main as main_mod

    client, headers, _, user, _ = auth_client

    # 1. Oversized request body (> 4 MiB) rejected with 413
    oversized = b"x" * (4 * 1024 * 1024 + 64)
    res_413 = client.post(
        "/api/workflows",
        content=oversized,
        headers={**headers, "Content-Type": "application/json"},
    )
    assert res_413.status_code == 413

    # 2. HSTS emitted when trusted proxy reports X-Forwarded-Proto: https
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    res_https = client.get("/healthz", headers={"X-Forwarded-Proto": "https"})
    assert res_https.status_code == 200
    assert "max-age=" in res_https.headers.get("strict-transport-security", "")

    res_http = client.get("/healthz")
    assert "strict-transport-security" not in res_http.headers

    # 3. Weak passwords rejected on /api/user/password
    for bad_pwd in ("short7", "12345678", "password123", user.username):
        r = client.put(
            "/api/user/password",
            json={"old_password": "HardeningPass123!", "new_password": bad_pwd},
            headers=headers,
        )
        assert r.status_code == 400


def test_rate_limit_blocks_persist_across_restarts(tmp_path):
    from fastapi import HTTPException

    from backend.core.rate_limit import InMemoryRateLimiter

    persist_file = tmp_path / ".rate_limit_blocks.json"
    limiter1 = InMemoryRateLimiter(persist_path=persist_file)
    limiter1.hit(scope="auth.login", key="1.2.3.4|bob", max_attempts=1, window_seconds=60, block_seconds=300, detail="locked")
    with pytest.raises(HTTPException) as exc1:
        limiter1.hit(scope="auth.login", key="1.2.3.4|bob", max_attempts=1, window_seconds=60, block_seconds=300, detail="locked")
    assert exc1.value.status_code == 429
    assert persist_file.exists()

    # Simulate process restart with fresh limiter instance
    limiter2 = InMemoryRateLimiter(persist_path=persist_file)
    with pytest.raises(HTTPException) as exc2:
        limiter2.hit(scope="auth.login", key="1.2.3.4|bob", max_attempts=1, window_seconds=60, block_seconds=300, detail="locked")
    assert exc2.value.status_code == 429

    limiter2.reset_all()
    assert not persist_file.exists()


@pytest.mark.asyncio
async def test_bounded_push_request_handles_oversized_response(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from backend.services.push_notifications import _bounded_push_request

    monkeypatch.setenv("APP_BLOCK_PRIVATE_WEBHOOKS", "false")

    class HugeHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = b"Z" * (128 * 1024)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), HugeHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        await _bounded_push_request("POST", f"http://127.0.0.1:{port}/hook", json_body={"ok": True})
    finally:
        server.shutdown()
        server.server_close()
