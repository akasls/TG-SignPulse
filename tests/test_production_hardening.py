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
