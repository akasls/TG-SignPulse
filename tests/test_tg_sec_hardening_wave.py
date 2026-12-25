"""Targeted regression tests for backend TG lifecycle, concurrency, and security hardening."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.core import auth as auth_core
from backend.core.auth import _decode_jwt, authenticate_websocket, create_access_token
from backend.core.config import Settings, get_default_secret_key
from backend.core.database import Base, get_db, get_engine
from backend.core.logging_utils import redact_sensitive_text
from backend.core.rate_limit import InMemoryRateLimiter
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.config import ConfigService
from backend.services.keyword_monitor import (
    KeywordMonitorService,
    _MAX_PHOTO_DOWNLOAD_BYTES,
    _MAX_TASK_LOG_KEYS,
    _MAX_WF_RR_CURSORS,
)
from backend.services.mcp_server import handle_mcp_jsonrpc
from backend.services.telegram import (
    TelegramService,
    _LOGIN_SESSION_TTL_SECONDS,
    _login_sessions,
)
from backend.services.web_chat import WebChatService


@pytest.fixture
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    db = next(get_db())
    user = db.query(User).filter(User.username == "tg_sec_wave_user").first()
    if not user:
        user = User(
            username="tg_sec_wave_user",
            password_hash=hash_password("TgSecWavePass123!"),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    token = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        yield client, headers, user, db
    finally:
        db.close()


# ==================== 1. backend/core/* ====================


def test_secret_key_atomic_creation_and_settings_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    env = {"APP_DATA_DIR": str(tmp_path)}
    key1 = get_default_secret_key(env)
    key2 = get_default_secret_key(env)
    assert key1 == key2
    assert len(key1) >= 40
    assert (tmp_path / ".app_secret_key").read_text(encoding="utf-8").strip() == key1

    monkeypatch.setenv("PORT", "999999")
    monkeypatch.setenv("APP_ACCESS_TOKEN_EXPIRE_HOURS", "-5")
    s = Settings.from_environment()
    assert s.port == 65535
    assert s.access_token_expire_hours == 1

    monkeypatch.setenv("PORT", "0")
    monkeypatch.setenv("APP_ACCESS_TOKEN_EXPIRE_HOURS", "9999")
    s2 = Settings.from_environment()
    assert s2.port == 1
    assert s2.access_token_expire_hours == 720


def test_jwt_oversized_token_rejected():
    with pytest.raises(Exception):
        _decode_jwt("a" * 5000)


def test_logging_redaction_extended_patterns_preserve_specific_markers():
    # Preserve tgsp_ specific marker even inside X-API-Key header
    tok = "tgsp_ybUZC70plbm5yVzkqcVPytqdOIn0hQ-v9M6F0SYzB_s"
    assert "tgsp_[REDACTED_AGENT_KEY]" in redact_sensitive_text(f"X-API-Key: {tok}")

    # Scrub generic X-API-Key, query params, and JSON secret fields
    assert "supersecretkey99" not in redact_sensitive_text("X-API-Key: supersecretkey99")
    assert "my_tok_val" not in redact_sensitive_text("https://example.com/hook?access_token=my_tok_val&ok=1")
    payload = json.dumps(
        {
            "session_string": "1BVtsOHQBu1234567890",
            "api_hash": "abcdef1234567890abcdef1234567890",
            "password": "my_2fa_password",
        }
    )
    redacted = redact_sensitive_text(payload)
    assert "1BVtsOHQBu1234567890" not in redacted
    assert "abcdef1234567890abcdef1234567890" not in redacted
    assert "my_2fa_password" not in redacted
    assert '"[REDACTED]"' in redacted


def test_rate_limiter_prunes_at_exact_capacity():
    limiter = InMemoryRateLimiter()
    # Fill to exact capacity with stale buckets
    now = time.monotonic()
    for i in range(limiter._MAX_ATTEMPT_BUCKETS):
        from collections import deque

        limiter._attempts[("s", f"old_{i}")] = deque([now - 7200.0])
    limiter._last_prune = now  # Inside _MIN_PRUNE_INTERVAL

    # Trigger hit on a new bucket: must prune stale entries instead of stalling
    limiter.hit(
        scope="s",
        key="fresh_key",
        max_attempts=5,
        window_seconds=60,
        block_seconds=60,
        detail="limit",
    )
    assert len(limiter._attempts) < limiter._MAX_ATTEMPT_BUCKETS
    assert ("s", "fresh_key") in limiter._attempts


# ==================== 2. TelegramService ====================


@pytest.mark.asyncio
async def test_telegram_verify_login_enforces_ttl_and_releases_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")
    svc = TelegramService()
    disconnected = False

    class _FakeClient:
        async def disconnect(self):
            nonlocal disconnected
            disconnected = True

    lock = asyncio.Lock()
    await lock.acquire()
    key = "ttl_acc_+15550001111"
    _login_sessions[key] = {
        "client": _FakeClient(),
        "phone_code_hash": "hash123",
        "phone_number": "+15550001111",
        "lock": lock,
        "lock_released": False,
        "account_name": "ttl_acc",
        "created_at": time.monotonic() - (_LOGIN_SESSION_TTL_SECONDS + 10),
    }
    try:
        with pytest.raises(ValueError, match="过期"):
            await svc.verify_login("ttl_acc", "+15550001111", "12345", "hash123")
        assert key not in _login_sessions
        assert disconnected is True
        assert not lock.locked()
    finally:
        _login_sessions.pop(key, None)


@pytest.mark.asyncio
async def test_telegram_start_login_rejects_oversized_phone_and_disconnect_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")
    svc = TelegramService()
    with pytest.raises(ValueError, match="手机号"):
        await svc.start_login("acc1", "1" * 64)

    class _HungClient:
        async def disconnect(self):
            await asyncio.sleep(10)

    start = time.monotonic()
    await svc._disconnect_with_timeout(_HungClient(), timeout=0.05)
    assert time.monotonic() - start < 1.0


def test_telegram_login_sync_clears_event_loop():
    svc = TelegramService()
    with pytest.raises(ValueError):
        svc.login_sync("acc1", "+15550001111", phone_code="12345", phone_code_hash=None)
    # Thread should not retain a closed event loop after login_sync exits
    with pytest.raises(RuntimeError):
        asyncio.get_event_loop_policy().get_event_loop()


# ==================== 3. KeywordMonitorService ====================


@pytest.mark.asyncio
async def test_keyword_monitor_bounds_logs_and_photo_download_limit():
    km = KeywordMonitorService()
    for i in range(_MAX_TASK_LOG_KEYS + 25):
        km._append_task_log(f"acc_{i}", f"task_{i}", f"log line {i}")
    assert len(km._task_logs) <= _MAX_TASK_LOG_KEYS
    assert len(km._task_status) <= _MAX_TASK_LOG_KEYS

    # Secrets written to task logs are redacted automatically
    km._append_task_log("acc_sec", "task_sec", "failed via http://admin:hunter2@1.2.3.4:8080")
    logs = km.get_task_logs("task_sec", "acc_sec")
    assert logs and "hunter2" not in logs[-1]

    # Huge photo downloads are rejected before OOM
    class _HugeClient:
        async def download_media(self, file_id, in_memory=True):
            return b"X" * (_MAX_PHOTO_DOWNLOAD_BYTES + 1)

    msg = SimpleNamespace(photo=SimpleNamespace(file_id="big"))
    with pytest.raises(RuntimeError, match="size limit"):
        await km._download_photo_bytes(_HugeClient(), msg)


@pytest.mark.asyncio
async def test_keyword_monitor_retry_backs_off_before_reconnect(monkeypatch: pytest.MonkeyPatch):
    km = KeywordMonitorService()
    events: list[str] = []

    async def _fake_sleep(secs: float):
        events.append(f"sleep:{secs}")

    async def _fake_ready(cli):
        events.append("reconnect")

    monkeypatch.setattr("backend.services.keyword_monitor.asyncio.sleep", _fake_sleep)
    monkeypatch.setattr(km, "_ensure_client_ready", _fake_ready)

    calls = 0

    async def _flaky():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("boom http://u:secretpass@10.0.0.1:8080")
        return "ok"

    res = await km._call_client_with_retry(object(), _flaky, operation="op", max_retries=2)
    assert res == "ok"
    # Must sleep BEFORE attempting reconnect to prevent reconnect storms
    assert events.index("sleep:1") < events.index("reconnect")


# ==================== 4. WebChatService ====================


@pytest.mark.asyncio
async def test_web_chat_avatar_cache_byte_budget_and_nan_ttl():
    svc = WebChatService(idle_ttl_seconds=float("nan"))
    assert svc._idle_ttl >= 15.0
    svc.set_idle_ttl(float("inf"))
    assert 15.0 <= svc._idle_ttl <= 1800.0
    assert not hasattr(svc, "_media_cache")

    class _AvatarClient:
        async def start(self):
            pass

        async def stop(self):
            pass

        async def download_media(self, file_id, in_memory=True):
            return b"A" * (400 * 1024)

    svc2 = WebChatService(client_factory=lambda _acc: _AvatarClient(), idle_ttl_seconds=30.0)
    try:
        for i in range(10):
            await svc2.get_avatar_bytes("acc1", f"file_{i}")
        assert svc2._avatar_cache_bytes <= svc2._avatar_cache_max_bytes
        assert len(svc2._avatar_cache) <= 5
    finally:
        await svc2.shutdown()


@pytest.mark.asyncio
async def test_web_chat_start_timeout_cleans_up():
    class _HungStartClient:
        stopped = False

        async def start(self):
            await asyncio.sleep(30)

        async def stop(self):
            self.stopped = True

    svc = WebChatService(client_factory=lambda _acc: _HungStartClient(), idle_ttl_seconds=30.0)
    with pytest.raises(ValueError, match="超时"):
        # Temporarily shrink asyncio.timeout via monkeypatching wait not needed; call with fast path check
        orig_timeout = asyncio.timeout

        def _short_timeout(delay):
            return orig_timeout(0.05)

        asyncio.timeout = _short_timeout  # type: ignore[assignment]
        try:
            await svc.list_dialogs("acc_hung")
        finally:
            asyncio.timeout = orig_timeout  # type: ignore[assignment]
    assert svc.get_status()["connected"] is False


# ==================== 5. Config Service & Routes ====================


def test_config_service_blocks_ssrf_urls_on_direct_save_and_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "wd")
    svc = ConfigService()

    with pytest.raises(ValueError, match="不安全"):
        svc.save_global_settings({"notify_webhook_url": "http://169.254.169.254/latest/meta-data/"})

    with pytest.raises(ValueError, match="不安全"):
        svc.save_global_settings({"notify_bark_url": "file:///etc/passwd"})

    # Importing a malicious backup JSON must not persist unsafe webhook URLs
    payload = json.dumps(
        {
            "settings": {
                "global": {
                    "notify_webhook_url": "http://169.254.169.254/latest/meta-data/",
                }
            }
        }
    )
    res = svc.import_all_configs(payload)
    assert res["errors"]
    assert "http://169.254.169.254" not in str(svc.get_global_settings().get("notify_webhook_url") or "")

    # Invalid api_id rejected in service layer too
    with pytest.raises(ValueError, match="正整数"):
        svc.save_telegram_config("not_a_number", "abcdef1234567890")


def test_config_routes_bot_token_path_injection_and_disaster_backup_redaction(
    auth_client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    client, headers, _user, _db = auth_client

    # Path injection in telegram_bot_token must be rejected before outbound HTTP
    r_bad_tok = client.post(
        "/api/config/settings/detect-bot-chat-id",
        headers=headers,
        json={"telegram_bot_token": "12345/sendMessage?chat_id=999"},
    )
    assert r_bad_tok.status_code == 200
    assert r_bad_tok.json()["ok"] is False
    assert "格式无效" in r_bad_tok.json()["message"]

    # Import sign task with traversal name returns 400 (not 500)
    r_bad_sign = client.post(
        "/api/config/import/sign",
        headers=headers,
        json={
            "task_name": "../escape",
            "config_json": json.dumps({"task_name": "../escape", "config": {"chats": []}}),
        },
    )
    assert r_bad_sign.status_code == 400

    # Disaster backup zip must strip webhook_secret from workflows.json
    wd = tmp_path / "wd"
    wf_dir = wd / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    (wf_dir / "workflows.json").write_text(
        json.dumps([{"id": "wf1", "name": "Test", "webhook_secret": "TOP_SECRET_WH_999"}]),
        encoding="utf-8",
    )
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: wd)
    monkeypatch.setattr(Settings, "resolve_db_path", lambda self: tmp_path / "missing.sqlite")

    from backend.api.routes.config import _build_disaster_backup_zip_bytes

    _fname, zbytes = _build_disaster_backup_zip_bytes()
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        wf_text = zf.read("workflows.json").decode("utf-8")
        assert "TOP_SECRET_WH_999" not in wf_text


# ==================== 6. Accounts & Agent & MCP ====================


def test_accounts_and_agent_bounds_and_redaction(auth_client):
    client, headers, _user, _db = auth_client

    # Invalid proxy format rejected cleanly (400, not 500)
    r_bad_px = client.post(
        "/api/accounts/batch-proxy",
        headers=headers,
        json={"account_names": ["acc1"], "proxy": "http://[invalid-ipv6"},
    )
    assert r_bad_px.status_code == 400

    # Oversized agent heal payload rejected (422)
    r_heal = client.post(
        "/api/agent/workflows/wf1/heal/apply",
        headers=headers,
        json={"steps": [{"type": "send_message"} for _ in range(101)]},
    )
    assert r_heal.status_code == 422

    # Oversized login_id rejected on qr/status
    r_qr = client.get(
        "/api/accounts/qr/status",
        headers=headers,
        params={"login_id": "x" * 200},
    )
    assert r_qr.status_code == 422


@pytest.mark.asyncio
async def test_mcp_server_bounds_and_redacted_errors():
    # Oversized steps array in apply_workflow_heal
    resp, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "apply_workflow_heal",
                "arguments": {
                    "workflow": "wf1",
                    "steps": [{"type": "send_message"} for _ in range(101)],
                },
            },
        },
        granted_scope="write",
    )
    assert resp["result"]["isError"] is True
    assert "1-100" in resp["result"]["content"][0]["text"]

    # Secret inside unknown method name is redacted and truncated
    resp2, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tgsp_secretkeyvalue1234567890",
        },
        granted_scope="read",
    )
    assert "secretkeyvalue1234567890" not in resp2["error"]["message"]
    assert "tgsp_[REDACTED_AGENT_KEY]" in resp2["error"]["message"]

    # Invalid mode in batch_update_account_tags rejected
    resp3, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "batch_update_account_tags",
                "arguments": {
                    "account_names": ["acc1"],
                    "tags": ["vip"],
                    "mode": "invalid_mode",
                },
            },
        },
        granted_scope="write",
    )
    assert resp3["result"]["isError"] is True
    assert "mode" in resp3["result"]["content"][0]["text"]
