from __future__ import annotations

import base64
import json
import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.core.database import backup_sqlite_database
from backend.core.logging_utils import SecretRedactionFilter
from backend.utils.secret_box import encrypt_secret
from backend.main import app
from backend.services.workflow_modules.resilience import resolve_next_cursor
from backend.utils.telegram_links import extract_join_targets_from_message
from backend.utils.tg_session import _export_session_string_from_file
from tg_signer.ai_tools import OpenAIConfigManager


def test_export_session_string_from_file_matches_pyrogram_271_byte_format(tmp_path: Path):
    session_file = tmp_path / "demo.session"
    conn = sqlite3.connect(str(session_file))
    try:
        conn.execute(
            "CREATE TABLE sessions (dc_id INTEGER PRIMARY KEY, api_id INTEGER, test_mode INTEGER, auth_key BLOB, date INTEGER, user_id INTEGER, is_bot INTEGER)"
        )
        auth_key = bytes(range(256))
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (5, 2040, 0, auth_key, 1700000000, 123456789, 0),
        )
        conn.commit()
    finally:
        conn.close()

    exported = _export_session_string_from_file(tmp_path, "demo")
    assert exported is not None
    # Pyrogram Session.SESSION_STRING_FORMAT = ">BI?256sQ?" -> 1+4+1+256+8+1 = 271 bytes, NO "1" prefix
    padded = exported + "=" * (-len(exported) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    assert len(raw) == 271
    dc_id, api_id, test_mode, key, user_id, is_bot = struct.unpack(">BI?256sQ?", raw)
    assert dc_id == 5
    assert api_id == 2040
    assert test_mode is False
    assert key == auth_key
    assert user_id == 123456789
    assert is_bot is False


def test_openai_config_manager_decrypts_enc_v1_secret(tmp_path: Path):
    enc_key = encrypt_secret("sk-proj-secret-decrypted-value-123456")
    cfg_path = tmp_path / ".openai_config.json"
    cfg_path.write_text(
        json.dumps({"api_key": enc_key, "base_url": "https://api.example.com/v1", "model": "gpt-4o-mini"}),
        encoding="utf-8",
    )
    loaded = OpenAIConfigManager(tmp_path).load_file_config()
    assert loaded is not None
    assert loaded["api_key"] == "sk-proj-secret-decrypted-value-123456"


def test_utf16_emoji_offset_slicing_for_telegram_entities():
    # Emoji "🎉" is 2 UTF-16 code units but 1 Python str codepoint.
    # Entity pointing to "https://t.me/test_group_utf16" starts at UTF-16 offset 3 ("🎉 " = 2+1 = 3).
    text = "🎉 https://t.me/test_group_utf16"
    entity = SimpleNamespace(type="url", offset=3, length=len("https://t.me/test_group_utf16"), url=None)
    msg = SimpleNamespace(text=text, caption=None, entities=[entity], caption_entities=None, reply_markup=None)
    targets = extract_join_targets_from_message(msg)
    assert any("test_group_utf16" in (t.target or "") for t in targets)


def test_resolve_next_cursor_traverses_disabled_jump_target():
    # s1 (enabled) jumps to s2 (disabled) which has an edge to s3 (enabled).
    steps = [
        {"id": "s1", "type": "condition", "enabled": True},
        {"id": "s3", "type": "send_message", "enabled": True},
    ]
    step_index_by_id = {"s1": 0, "s3": 1}
    edges = [
        {"source": "s1", "target": "s2", "branch": "true"},
        {"source": "s2", "target": "s3"},
    ]
    nxt = resolve_next_cursor(steps[0], 0, steps, step_index_by_id, edges, jump_id="s2")
    assert nxt == 1


def test_secret_redaction_filter_scrubs_exc_text():
    import logging

    filt = SecretRedactionFilter()
    rec = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="failed",
        args=(),
        exc_info=None,
    )
    rec.exc_text = "Traceback:\n  Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.aaa.bbb\n  Key: tgsp_abcdefghijklmnopqrstuvwxyz123456"
    assert filt.filter(rec) is True
    assert "eyJhbGci" not in rec.exc_text
    assert "tgsp_abcdef" not in rec.exc_text
    assert "tgsp_[REDACTED" in rec.exc_text


def test_storage_cleanup_does_not_delete_files_when_parent_path_contains_cache(tmp_path: Path, monkeypatch):
    from backend.api.routes import config as cfg_route
    from backend.core.auth import get_current_user
    from backend.services.config import ConfigService

    # Parent directory outside workdir contains "cache" in its path!
    workdir = tmp_path / "cache" / "app_data"
    workdir.mkdir(parents=True, exist_ok=True)
    important_file = workdir / "important.dat"
    important_file.write_bytes(b"X" * 4096)
    safe_cache = workdir / "avatars" / "avatar_1.jpg"
    safe_cache.parent.mkdir(parents=True, exist_ok=True)
    safe_cache.write_bytes(b"A" * 2048)

    fake_cfg = ConfigService()
    fake_cfg.workdir = workdir
    monkeypatch.setattr(cfg_route, "get_config_service", lambda: fake_cfg)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
    try:
        client = TestClient(app)
        res = client.post("/api/config/storage-cleanup", json={"clear_cache": True, "vacuum_db": False})
        assert res.status_code == 200
        assert important_file.exists(), "Files outside relative cache/avatars dirs must NEVER be deleted"
        assert not safe_cache.exists()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_chunked_oversized_request_returns_413_not_500():
    client = TestClient(app)
    big_chunk = b"x" * (512 * 1024)

    def _gen():
        for _ in range(10):  # 5 MiB > 4 MiB limit
            yield big_chunk

    res = client.post("/api/auth/login", content=_gen(), headers={"content-type": "application/json"})
    assert res.status_code == 413


def test_totp_qrcode_blocked_with_403_once_enabled(monkeypatch):
    from backend.core.auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=1, username="admin", totp_enabled=True, totp_secret="JBSWY3DPEHPK3PXP"
    )
    try:
        client = TestClient(app)
        res = client.get("/api/user/totp/qrcode")
        assert res.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_workflow_clear_all_history_clears_json_and_sqlite(tmp_path: Path, monkeypatch):
    from backend.services.workflow_modules import history_index as hi_mod
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    wf_svc = WorkflowService()
    monkeypatch.setattr(wf_svc, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    wf = wf_svc.create_workflow(
        name="清理历史回归测试",
        target_bot="@demo_bot",
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    now = datetime.now(timezone.utc).isoformat()
    wf_svc._save_history_entry(
        wf["id"],
        {
            "run_id": "r_clear_1",
            "state": "finished",
            "success": True,
            "started_at": now,
            "finished_at": now,
            "account_results": [{"account_name": "acc1", "status": "success", "finished_at": now}],
            "logs": ["ok"],
        },
    )
    assert len(wf_svc.get_history(wf["id"])) == 1
    removed = wf_svc.clear_all_history_logs()
    assert removed >= 1
    assert wf_svc.get_history(wf["id"]) == []
    assert hi_mod.query_indexed_workflow_history(limit=10) == []


def test_backup_sqlite_database_leaves_no_tmp_files(tmp_path: Path, monkeypatch):
    from backend.core import database as db_mod

    src_db = tmp_path / "app.db"
    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()

    monkeypatch.setattr(db_mod, "get_engine", lambda: SimpleNamespace(url=SimpleNamespace(drivername="sqlite", database=str(src_db))))
    backup_dir = tmp_path / "db_backups"
    created = backup_sqlite_database(backup_dir=backup_dir, max_backups=7)
    assert created is not None
    assert created.exists()
    assert list(backup_dir.glob("*.tmp")) == []


@pytest.mark.asyncio
async def test_workflow_concurrent_execution_step_tracking_and_duration(tmp_path: Path, monkeypatch):
    import asyncio
    from backend.services import config as cfg_mod
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        cfg_mod,
        "get_config_service",
        lambda: SimpleNamespace(get_global_settings=lambda: {"tg_global_concurrency": 3}),
    )

    class _FastFakeClient:
        def __init__(self, acc: str):
            self.acc = acc

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get_me(self):
            return SimpleNamespace(id=1, first_name=self.acc, username=self.acc)

        async def get_chat(self, peer):
            return SimpleNamespace(id=100, username="demo_bot", first_name="Demo")

        async def send_message(self, chat_id, text, **kwargs):
            await asyncio.sleep(0.05)
            return SimpleNamespace(id=42, text=text)

    wf_svc = WorkflowService(client_factory=lambda acc: _FastFakeClient(acc))
    monkeypatch.setattr(wf_svc, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    wf = wf_svc.create_workflow(
        name="并发步骤追踪测试",
        target_bot="@demo_bot",
        account_names=["acc1", "acc2", "acc3"],
        account_interval="0",
        steps=[{"id": "step_send_1", "type": "send_message", "text": "/sign", "wait_reply_seconds": 0}],
    )
    await wf_svc.start_workflow_run(wf["id"])
    for _ in range(120):
        st = wf_svc.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st = wf_svc.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is True
    assert st["success_count"] == 3
    assert isinstance(st["duration_ms"], int) and st["duration_ms"] >= 0
    assert "step_send_1" in st["completed_step_ids"]
    assert st["failed_step_id"] is None
    assert all(isinstance(r.get("duration_ms"), int) for r in st["account_results"])


@pytest.mark.asyncio
async def test_mcp_validate_dry_run_and_agent_audit_log(tmp_path: Path, monkeypatch):
    from backend.services import agent_audit as audit_mod
    from backend.services import workflows as wf_mod
    from backend.services.mcp_server import handle_mcp_jsonrpc
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(audit_mod, "_audit_file_path", lambda: (tmp_path / "agent_audit.jsonl"))
    wf_svc = WorkflowService()
    monkeypatch.setattr(wf_svc, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_svc)

    wf = wf_svc.create_workflow(
        name="MCP演练测试",
        target_bot="@demo_bot",
        steps=[{"type": "send_message", "text": "/checkin"}],
    )

    # Read scope can call validate_workflow and dry_run_workflow
    val_resp, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "validate_workflow", "arguments": {"workflow": wf["id"]}},
        },
        granted_scope="read",
        actor="reader_bot",
    )
    assert val_resp["result"].get("isError") is not True
    val_data = json.loads(val_resp["result"]["content"][0]["text"])
    assert val_data["workflow_id"] == wf["id"]

    dr_resp, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "dry_run_workflow", "arguments": {"workflow": wf["id"], "sample_reply": "签到成功"}},
        },
        granted_scope="read",
        actor="reader_bot",
    )
    assert dr_resp["result"].get("isError") is not True
    dr_data = json.loads(dr_resp["result"]["content"][0]["text"])
    assert dr_data["dry_run"]["ok"] is True

    # Control scope invocation is recorded in agent_audit.jsonl
    tog_resp, _ = await handle_mcp_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "toggle_workflow", "arguments": {"workflow": wf["id"], "enabled": False}},
        },
        granted_scope="control",
        actor="ops_agent",
    )
    assert tog_resp["result"].get("isError") is not True
    logs = audit_mod.list_agent_audit_logs(limit=10)
    assert len(logs) == 1
    assert logs[0]["channel"] == "mcp"
    assert logs[0]["action"] == "toggle_workflow"
    assert logs[0]["actor"] == "ops_agent"
    assert logs[0]["ok"] is True


@pytest.mark.asyncio
async def test_workflow_per_account_hard_timeout_prevents_hang(tmp_path, monkeypatch):
    """Per-account asyncio.wait_for hard timeout aborts hung runs cleanly without blocking future runs."""
    import asyncio
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    svc._account_timeout_seconds = 0.08  # Fast deterministic timeout for test

    wf = svc.create_workflow(
        name="Hang Guard Test",
        account_names=["acc_hang"],
        target_bot="@demo_bot",
        trigger_mode="manual",
        steps=[{"id": "step_hang", "type": "send_message", "text": "/ping", "enabled": True}],
    )

    async def _stalled_execute(**kwargs):
        cb = kwargs.get("step_callback")
        if cb:
            cb("running", "step_hang")
        await asyncio.sleep(5)
        return True, "", 1, ""

    monkeypatch.setattr(svc, "_execute_for_account", _stalled_execute)
    monkeypatch.setattr(svc, "_resolve_execution_accounts", lambda w, ov=None: ["acc_hang"])

    await svc.start_workflow_run(wf["id"], account_names=["acc_hang"])
    task = svc._active_tasks.get(wf["id"])
    assert task is not None
    await asyncio.wait_for(task, timeout=3.0)

    status = svc.get_run_status(wf["id"])
    assert status["state"] == "finished"
    assert status["success"] is False
    assert status["failed_count"] == 1
    assert status["failed_step_id"] == "step_hang"
    assert "超时" in status["account_results"][0]["error"]
    assert svc.is_workflow_running(wf["id"]) is False


def test_sqlite_backup_delete_restore_and_path_traversal_guard(tmp_path, monkeypatch):
    """SQLite hot-backup supports safe delete, integrity-verified online restore, and blocks path traversal."""
    import sqlite3
    from sqlalchemy import create_engine
    from backend.core import database as db_mod
    from backend.core.config import get_settings

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    db_file = tmp_path / "test_live.sqlite3"
    backup_dir = tmp_path / "backups"

    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)")
    conn.execute("INSERT INTO kv (k, v) VALUES ('ver', 'v1')")
    conn.commit()
    conn.close()

    test_engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    monkeypatch.setattr(db_mod, "_engine", test_engine)

    # 1. Create hot backup of v1
    snap_path = db_mod.backup_sqlite_database(max_backups=5, backup_dir=backup_dir)
    assert snap_path is not None and snap_path.exists()

    # 2. Mutate live DB to v2
    conn = sqlite3.connect(str(db_file))
    conn.execute("UPDATE kv SET v = 'v2' WHERE k = 'ver'")
    conn.commit()
    conn.close()

    # 3. Path traversal must be rejected
    with pytest.raises(ValueError):
        db_mod.delete_sqlite_backup("../test_live.sqlite3", backup_dir=backup_dir)
    with pytest.raises(ValueError):
        db_mod.restore_sqlite_backup("..\\test_live.sqlite3", backup_dir=backup_dir)

    # 4. Corrupted backup must be rejected before touching live DB
    bad_snap = backup_dir / "app_20990101_000000_000000.sqlite3"
    bad_snap.write_bytes(b"not a valid sqlite database")
    with pytest.raises(ValueError):
        db_mod.restore_sqlite_backup(bad_snap.name, backup_dir=backup_dir)
    assert db_mod.delete_sqlite_backup(bad_snap.name, backup_dir=backup_dir) is True

    # 5. Restore valid v1 backup -> live DB rolls back to v1 and creates a safety backup
    res = db_mod.restore_sqlite_backup(snap_path.name, backup_dir=backup_dir)
    assert res["restored"] == snap_path.name
    assert res["safety_backup"] is not None

    conn = sqlite3.connect(str(db_file))
    val = conn.execute("SELECT v FROM kv WHERE k = 'ver'").fetchone()[0]
    conn.close()
    assert val == "v1"
    test_engine.dispose()


@pytest.mark.asyncio
async def test_executor_floodwait_smart_backoff_and_long_skip(tmp_path, monkeypatch):
    """Short FloodWait (<=30s) auto-backs off and retries once; long FloodWait (>30s) safely aborts."""
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    class _FakeFloodWait(Exception):
        def __init__(self, value: int):
            self.value = value
            super().__init__(f"Telegram says: [420 FLOOD_WAIT_X] - A wait of {value} seconds is required")

    class _DummyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get_chat(self, _target):
            return type("Chat", (), {"id": 12345, "title": "DemoBot"})()

    svc = WorkflowService(client_factory=lambda _acc: _DummyClient())
    svc._flood_wait_sleep_override = 0.01  # Fast deterministic sleep in unit tests

    wf = svc.create_workflow(
        name="FloodWait Guard",
        account_names=["acc_fw"],
        target_bot="@demo_bot",
        trigger_mode="manual",
        steps=[{"id": "s_fw", "type": "send_message", "text": "/checkin", "enabled": True}],
    )

    # Case 1: Short FloodWait (5s <= 30s) -> auto sleeps and retries once -> succeeds + logs duration
    calls = {"count": 0}
    logs_short: list[str] = []

    async def _short_flood_step(client, step, ctx, log_fn):
        calls["count"] += 1
        if calls["count"] == 1:
            raise _FakeFloodWait(5)

    monkeypatch.setattr(svc, "_execute_step", _short_flood_step)
    ok, err, completed, _ = await svc._execute_for_account(
        account_name="acc_fw",
        workflow=wf,
        steps=wf["steps"],
        log_fn=logs_short.append,
    )
    assert ok is True, err
    assert completed == 1
    assert calls["count"] == 2
    assert any("FloodWait 5s" in line for line in logs_short)
    assert any("✓ 节点 1 完成 (" in line for line in logs_short)

    # Case 2: Long FloodWait (120s > 30s) -> aborts immediately without retrying
    long_calls = {"count": 0}
    logs_long: list[str] = []

    async def _long_flood_step(client, step, ctx, log_fn):
        long_calls["count"] += 1
        raise _FakeFloodWait(120)

    monkeypatch.setattr(svc, "_execute_step", _long_flood_step)
    ok2, err2, completed2, _ = await svc._execute_for_account(
        account_name="acc_fw",
        workflow=wf,
        steps=wf["steps"],
        log_fn=logs_long.append,
    )
    assert ok2 is False
    assert long_calls["count"] == 1
    assert "120 秒" in err2 and "风控" in err2


@pytest.mark.asyncio
async def test_open_webapp_init_data_extraction_and_captcha_fail_fast(tmp_path, monkeypatch):
    """open_webapp extracts tgWebAppData for non-CAPTCHA Mini Apps and fails fast on unconfigured Turnstile."""
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    class _MiniAppClient:
        def __init__(self, body_html: str):
            self._body_html = body_html

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get_chat(self, _target):
            return type("Chat", (), {"id": 999, "title": "MiniAppBot"})()

        async def request_web_view(self, *, chat_id, bot_id, url):
            return f"{url}#tgWebAppData=user%3D123%26hash%3Dabc999&tgWebAppVersion=7.0"

        async def fetch_web_view_url(self, signed_url):
            return 200, self._body_html

    # Case 1: Clean Mini App (no CAPTCHA) -> extracts tgWebAppData into template vars and passes
    svc1 = WorkflowService(client_factory=lambda _acc: _MiniAppClient("<html><body>Checkin OK</body></html>"))
    wf1 = svc1.create_workflow(
        name="Clean MiniApp",
        account_names=["acc_web"],
        target_bot="@mini_bot",
        trigger_mode="manual",
        steps=[
            {
                "id": "w1",
                "type": "open_webapp",
                "webapp_url": "https://mini.example.com/sign",
                "save_as": "myweb",
                "fetch_page": True,
                "enabled": True,
            }
        ],
    )
    logs1: list[str] = []
    ok1, err1, comp1, _ = await svc1._execute_for_account(
        account_name="acc_web",
        workflow=wf1,
        steps=wf1["steps"],
        log_fn=logs1.append,
    )
    assert ok1 is True, err1
    assert comp1 == 1
    assert any("myweb_init_data" in line for line in logs1)

    # Case 2: Turnstile CAPTCHA detected without captcha_auto_solve -> fails fast (no human wait pause)
    svc2 = WorkflowService(
        client_factory=lambda _acc: _MiniAppClient(
            '<html><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script></html>'
        )
    )
    wf2 = svc2.create_workflow(
        name="CF MiniApp FailFast",
        account_names=["acc_cf"],
        target_bot="@cf_bot",
        trigger_mode="manual",
        steps=[
            {
                "id": "w_cf",
                "type": "open_webapp",
                "webapp_url": "https://cf.example.com/verify",
                "captcha_auto_solve": False,
                "enabled": True,
            }
        ],
    )
    logs2: list[str] = []
    ok2, err2, _, _ = await svc2._execute_for_account(
        account_name="acc_cf",
        workflow=wf2,
        steps=wf2["steps"],
        log_fn=logs2.append,
    )
    assert ok2 is False
    assert "验证未通过" in err2


@pytest.mark.asyncio
async def test_open_webapp_dry_run_diagnostics_ai_and_control_bot_brief(tmp_path, monkeypatch):
    """open_webapp integrates across dry-run, diagnostics, AI generator, and Telegram control bot /brief."""
    from backend.core.config import get_settings
    from backend.services.telegram_control_bot import TelegramControlBotService
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    monkeypatch.setattr("backend.services.workflows._workflow_service", svc)
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: svc)
    monkeypatch.setattr("backend.services.agent_ops.get_workflow_service", lambda: svc)

    # 1. AI heuristic generator recognizes Mini App requests
    gen = await svc.generate_workflow_draft("每天早上8点打开 @mini_bot 小程序签到并验证结果")
    step_types = [s["type"] for s in gen["draft"]["steps"]]
    assert "open_webapp" in step_types

    # 2. Dry-run injects mock {webapp.init_data} into downstream http_request
    wf = svc.create_workflow(
        name="MiniApp Chain",
        account_names=["acc1"],
        target_bot="@mini_bot",
        trigger_mode="manual",
        steps=[
            {
                "id": "w1",
                "type": "open_webapp",
                "webapp_url": "https://mini.example.com/app",
                "save_as": "webapp",
                "captcha_auto_solve": True,
                "enabled": True,
            },
            {
                "id": "h1",
                "type": "http_request",
                "method": "POST",
                "url": "https://mini.example.com/api/sign",
                "body": '{"initData":"{webapp.init_data}"}',
                "enabled": True,
            },
        ],
    )
    dr = svc.simulate_workflow_dry_run(wf["id"])
    assert dr is not None and dr["ok"] is True
    assert "mock_sig" in dr["final_vars"].get("webapp.init_data", "")
    assert "mock_sig" in dr["steps"][1]["rendered_preview"]

    # 3. Diagnostics warns when captcha_auto_solve is enabled without a configured solver
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: type("Cfg", (), {"get_global_settings": lambda self: {}})(),
    )
    health = svc.validate_workflow_health(wf["id"])
    assert health is not None
    assert any("未配置小程序打码平台" in c["title"] for c in health["checks"])

    # 4. Control Bot /brief summarizes status cleanly without human-wait noise
    bot = TelegramControlBotService()
    brief_reply = await bot.handle_command("/brief")
    assert "今日巡检简报" in brief_reply
    assert "人工验证" not in brief_reply


@pytest.mark.asyncio
async def test_push_retry_and_runtime_status(tmp_path, monkeypatch):
    """Push transient HTTP 503 retries cleanly and HTTP 401 fails immediately without retry."""
    from backend.api.routes.config import _collect_runtime_status
    from backend.core.config import get_settings
    from backend.services import push_notifications as pn
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    monkeypatch.setattr(pn, "_PUSH_RETRY_DELAYS", (0.0, 0.0))

    class _FakeResp:
        def __init__(self, status_code: int, text: str = ""):
            self.status_code = status_code
            self.text = text

    class _FakeHttp:
        def __init__(self, statuses):
            self.statuses = list(statuses)
            self.calls = []

        async def post(self, url, json=None, **kwargs):
            self.calls.append((url, json))
            code = self.statuses.pop(0) if self.statuses else 200
            return _FakeResp(code, "err" if code >= 400 else "ok")

    retry_client = _FakeHttp([503, 200])
    monkeypatch.setattr(pn, "_get_http_client", lambda: retry_client)
    token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ_12345"
    await pn.send_telegram_bot_message(bot_token=token, chat_id="999", text="hello")
    assert len(retry_client.calls) == 2

    fail_client = _FakeHttp([401, 200])
    monkeypatch.setattr(pn, "_get_http_client", lambda: fail_client)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        await pn.send_telegram_bot_message(bot_token=token, chat_id="999", text="bad")
    assert len(fail_client.calls) == 1

    svc = WorkflowService()
    monkeypatch.setattr("backend.services.workflows._workflow_service", svc)
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: svc)
    rt = _collect_runtime_status()
    assert not hasattr(rt, "waiting_human_workflows")


@pytest.mark.asyncio
async def test_http_request_header_cookie_extraction_and_template_encoding_filters(monkeypatch):
    """_render_wf_template supports |url & |json filters; http_request captures Set-Cookie & header/cookie extracts."""
    import json
    from backend.services.workflow_modules import executor as exec_mod
    from backend.services.workflows import WorkflowService, _render_wf_template

    # 1. Template filters prevent breaking URL queries and JSON payloads
    raw_vars = {"webapp.init_data": 'user={"id":1}&auth_date=1700000000&hash=abc'}
    url_rendered = _render_wf_template("https://api.example.com/sign?d={webapp.init_data|url}", raw_vars)
    assert "user%3D%7B%22id%22%3A1%7D%26auth_date%3D1700000000%26hash%3Dabc" in url_rendered

    json_rendered = _render_wf_template('{"initData":"{webapp.init_data|json}"}', raw_vars)
    parsed = json.loads(json_rendered)
    assert parsed["initData"] == raw_vars["webapp.init_data"]

    # 2. http_request stores Set-Cookie into {http_cookies}/{save_as}_cookies and supports header:/cookie: extractors
    async def _fake_fetch(method, url, **kwargs):
        hdrs_out = kwargs.get("response_headers_out")
        if hdrs_out is not None:
            hdrs_out["x-auth-token"] = "tok_xyz_999"
        sc_out = kwargs.get("set_cookies_out")
        if sc_out is not None:
            sc_out.extend(["sid=s_12345; Path=/; HttpOnly", "theme=dark; Path=/"])
        return 200, '{"ok":true}', url

    monkeypatch.setattr(exec_mod, "safe_fetch_bounded", _fake_fetch)
    svc = WorkflowService()
    ctx = {"trigger_vars": {}, "extracted_values": []}
    logs = []

    await svc._execute_step(
        client=None,
        step={
            "id": "s1",
            "type": "http_request",
            "method": "POST",
            "url": "https://api.example.com/login",
            "extract_path": "header:X-Auth-Token",
            "save_as": "auth",
        },
        ctx=ctx,
        log_fn=logs.append,
    )
    assert ctx["trigger_vars"]["auth"] == "tok_xyz_999"
    assert "sid=s_12345" in ctx["trigger_vars"]["http_cookies"]
    assert "theme=dark" in ctx["trigger_vars"]["auth_cookies"]

    await svc._execute_step(
        client=None,
        step={
            "id": "s2",
            "type": "http_request",
            "method": "GET",
            "url": "https://api.example.com/me",
            "extract_path": "cookie:sid",
            "save_as": "session_id",
        },
        ctx=ctx,
        log_fn=logs.append,
    )
    assert ctx["trigger_vars"]["session_id"] == "s_12345"


@pytest.mark.asyncio
async def test_client_aenter_cancellation_rolls_back_refs():
    import asyncio

    from tg_signer import core as core_mod

    class _CancelThenSucceedClient:
        def __init__(self, key: str):
            self.key = key
            self.name = "cancel_test_acc"
            self.is_connected = False
            self.is_initialized = False
            self.connect_calls = 0
            self.disconnected = False

        async def connect(self):
            self.connect_calls += 1
            if self.connect_calls == 1:
                raise asyncio.CancelledError()
            self.is_connected = True
            return True

        async def get_me(self):
            return SimpleNamespace(id=12345, username="tester")

        async def invoke(self, _req):
            return None

        async def initialize(self):
            self.is_initialized = True

        async def disconnect(self):
            self.is_connected = False
            self.disconnected = True

        async def terminate(self):
            self.is_initialized = False

    test_key = "test_cancel_rollback_key"
    core_mod._CLIENT_REFS.pop(test_key, None)
    core_mod._CLIENT_INSTANCES.pop(test_key, None)
    client = _CancelThenSucceedClient(test_key)
    core_mod._CLIENT_INSTANCES[test_key] = client

    with pytest.raises(asyncio.CancelledError):
        await core_mod.Client.__aenter__(client)

    assert core_mod._CLIENT_REFS.get(test_key, 0) == 0
    assert test_key not in core_mod._CLIENT_INSTANCES

    # Subsequent entry must actually connect & initialize instead of returning an unstarted client
    res = await core_mod.Client.__aenter__(client)
    assert res is client
    assert client.is_connected is True
    assert client.is_initialized is True
    core_mod._CLIENT_REFS.pop(test_key, None)
    core_mod._CLIENT_INSTANCES.pop(test_key, None)


@pytest.mark.asyncio
async def test_httpx_openai_client_fallback_when_sdk_missing(monkeypatch):
    import builtins
    import httpx
    from tg_signer import ai_tools

    real_import = builtins.__import__

    def _block_openai(name, *args, **kwargs):
        if name == "openai" or name.startswith("openai."):
            raise ImportError("mocked missing openai sdk")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_openai)

    class _FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "test ok"}}]}

    captured = {}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return _FakeResp()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    client = ai_tools.get_openai_client(
        api_key="sk-test-fake",
        base_url="https://example-ai.local/v1",
        timeout=10.0,
    )
    assert client is not None
    resp = await client.chat.completions.create(
        model="demo-model",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=16,
    )
    assert resp.choices[0].message.content == "test ok"
    assert captured["url"] == "https://example-ai.local/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test-fake"
    await client.close()


def test_verification_message_cues_and_nav_button_exclusion():
    from backend.utils.telegram_links import (
        find_direct_verify_button,
        is_verification_message,
    )

    # 1. Image-only OCR prompt with '请输入图中数字' (no inline keyboard) must be detected
    img_ocr_msg = SimpleNamespace(
        id=101,
        from_user=SimpleNamespace(is_self=False),
        text=None,
        caption="请输入图中数字完成校验",
        photo=SimpleNamespace(file_id="f_ocr"),
        reply_markup=None,
    )
    assert is_verification_message(img_ocr_msg) is True

    # 2. Mini App human-verification message with only one callback button ('⬅️ 首页') must NOT click '⬅️ 首页'
    home_btn = SimpleNamespace(text="⬅️ 首页", callback_data="home", url=None, web_app=None)
    webapp_btn = SimpleNamespace(
        text="✅ 打开验证页",
        callback_data=None,
        url=None,
        web_app=SimpleNamespace(url="https://example.org/verify"),
    )
    gate_msg = SimpleNamespace(
        id=102,
        from_user=SimpleNamespace(is_self=False),
        text="🛡 人机验证\n点下面的按钮打开验证页，完成真人校验即可。",
        caption=None,
        photo=None,
        reply_markup=SimpleNamespace(inline_keyboard=[[webapp_btn], [home_btn]]),
    )
    assert is_verification_message(gate_msg) is True
    assert find_direct_verify_button(gate_msg) is None


@pytest.mark.asyncio
async def test_verify_group_ai_math_and_image_paths(tmp_path, monkeypatch):
    import io
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    ai_calls: list[tuple[str, str]] = []

    class _MockAI:
        async def calculate_problem(self, query: str, system_prompt=None):
            ai_calls.append(("calc", query))
            return "20"

        async def choose_options_by_image(self, img_bytes, query, options, system_prompt=None):
            ai_calls.append(("choose_img", f"{len(img_bytes)}:{len(options)}"))
            return [2]

        async def extract_text_by_image(self, img_bytes, query="", system_prompt=None):
            ai_calls.append(("ocr_img", str(len(img_bytes))))
            return "8472"

    monkeypatch.setattr(svc, "_get_ai_tools", lambda: _MockAI())

    clicked: list[str] = []
    sent_texts: list[str] = []

    class _MockTG:
        async def request_callback_answer(self, chat_id, message_id, callback_data):
            clicked.append(str(callback_data))
            return SimpleNamespace(message="ok")

        async def send_message(self, chat_id, text, reply_to_message_id=None):
            sent_texts.append(str(text))
            return SimpleNamespace(id=999)

        async def download_media(self, file_id, in_memory=True):
            return io.BytesIO(b"\xff\xd8\xff\xd9")

    client = _MockTG()
    logs: list[str] = []

    # 1. Chinese word-math with inline buttons -> passes options to AI and clicks '20'
    msg_math = SimpleNamespace(
        id=201,
        from_user=SimpleNamespace(is_self=False),
        text="安全校验：请问 十二 加 八 等于多少？",
        caption=None,
        photo=None,
        reply_markup=SimpleNamespace(
            inline_keyboard=[
                [
                    SimpleNamespace(text="18", callback_data="ans_18", url=None, web_app=None),
                    SimpleNamespace(text="20", callback_data="ans_20", url=None, web_app=None),
                    SimpleNamespace(text="22", callback_data="ans_22", url=None, web_app=None),
                ]
            ]
        ),
    )
    ok_math = await svc._solve_verification_message(
        client,
        10001,
        msg_math,
        extra_keywords=[],
        use_ai=True,
        ai_prompt="",
        allow_pm_redirect=False,
        log_fn=logs.append,
        ctx={},
    )
    assert ok_math is True
    assert "ans_20" in clicked
    assert any("可选按钮" in q for kind, q in ai_calls if kind == "calc")

    # 2. Image + inline options -> AI vision chooses button #2
    msg_img_opts = SimpleNamespace(
        id=202,
        from_user=SimpleNamespace(is_self=False),
        text=None,
        caption="请识别图中算式并点击正确选项",
        photo=SimpleNamespace(file_id="f_img_opts"),
        reply_markup=SimpleNamespace(
            inline_keyboard=[
                [
                    SimpleNamespace(text="38", callback_data="img_38", url=None, web_app=None),
                    SimpleNamespace(text="42", callback_data="img_42", url=None, web_app=None),
                ]
            ]
        ),
    )
    ok_img_opts = await svc._solve_verification_message(
        client,
        10001,
        msg_img_opts,
        extra_keywords=[],
        use_ai=True,
        ai_prompt="",
        allow_pm_redirect=False,
        log_fn=logs.append,
        ctx={},
    )
    assert ok_img_opts is True
    assert "img_42" in clicked

    # 3. Image + no buttons -> AI vision OCR replies with extracted text
    msg_img_ocr = SimpleNamespace(
        id=203,
        from_user=SimpleNamespace(is_self=False),
        text=None,
        caption="请输入图中验证码数字",
        photo=SimpleNamespace(file_id="f_img_ocr"),
        reply_markup=None,
    )
    ok_img_ocr = await svc._solve_verification_message(
        client,
        10001,
        msg_img_ocr,
        extra_keywords=[],
        use_ai=True,
        ai_prompt="",
        allow_pm_redirect=False,
        log_fn=logs.append,
        ctx={},
    )
    assert ok_img_ocr is True
    assert "8472" in sent_texts


@pytest.mark.asyncio
async def test_live_e2e_fixes_stale_reply_ai_prompt_and_push_fallback(tmp_path, monkeypatch):
    """Regressions found during live E2E: send_message stale reply, ai_reply me-hijack, push_notify default fallback."""
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    ai_prompts: list[tuple[str, str]] = []

    class _CaptureAI:
        async def get_reply(self, sys_prompt: str, user_msg: str):
            ai_prompts.append((sys_prompt, user_msg))
            return "巡检正常: akasls/TG-SignPulse"

    sent_log: list[tuple[object, str]] = []

    class _MockTG:
        async def send_message(self, chat_id, text, reply_to_message_id=None):
            sent_log.append((chat_id, str(text)))
            return SimpleNamespace(id=500)

        async def get_chat_history(self, chat_id, limit=5):
            # Only an OLD message (id=400 < sent_id=500) exists right after send_message
            yield SimpleNamespace(
                id=400,
                from_user=SimpleNamespace(is_self=False),
                text="昨日旧消息 当前积分: 100",
                caption=None,
                reply_markup=None,
            )

    svc = WorkflowService(ai_tools_factory=lambda: _CaptureAI())
    client = _MockTG()
    logs: list[str] = []

    # 1. send_message must NOT pollute trigger_vars with stale message id <= sent.id
    ctx: dict = {"current_chat_id": 12345, "trigger_vars": {}}
    await svc._execute_step(
        client,
        {"id": "s1", "type": "send_message", "text": "/checkin", "wait_reply_seconds": 0.01},
        ctx,
        logs.append,
    )
    assert ctx["trigger_vars"].get("last_reply") is None
    assert ctx["trigger_vars"].get("text") is None

    # 2. ai_reply with interpolated {repo_name} on target='me' must NOT hijack with Saved Messages history
    ctx_ai: dict = {
        "current_chat_id": "me",
        "trigger_vars": {"repo_name": "akasls/TG-SignPulse"},
    }
    await svc._execute_step(
        client,
        {
            "id": "s2",
            "type": "ai_reply",
            "prompt": "仓库 {repo_name} 巡检正常，请播报。",
            "action": "reply",
            "quote_trigger": False,
        },
        ctx_ai,
        logs.append,
    )
    assert len(ai_prompts) == 1
    assert "akasls/TG-SignPulse" in ai_prompts[0][1]
    assert "昨日旧消息" not in ai_prompts[0][1]

    # 3. push_notify (channel='default') falls back to 'me' when no external push channel is configured
    ctx_push: dict = {"current_chat_id": 12345, "trigger_vars": {"last_reply": "签到成功 +15"}}
    await svc._execute_step(
        client,
        {"id": "s3", "type": "push_notify", "channel": "default", "title": "签到通知", "body": "{last_reply}"},
        ctx_push,
        logs.append,
    )
    assert any(cid == "me" and "签到通知" in txt and "签到成功 +15" in txt for cid, txt in sent_log)


@pytest.mark.asyncio
async def test_smart_checkin_does_not_false_pass_on_verify_gate_and_extends_timeout(tmp_path, monkeypatch):
    """smart_checkin must NOT match '奖励' inside a Mini App verification gate, and must allocate >180s hard timeout."""
    from backend.core.config import get_settings
    from backend.services.workflow_modules.executor import _resolve_step_hard_timeout
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    # 1. Hard timeout for smart_checkin with auto_verify allocates sufficient captcha budget
    assert _resolve_step_hard_timeout({"type": "smart_checkin", "auto_verify": True}) >= 165.0

    # 2. Verification gate containing '奖励' & '每 1 天' must trigger gate handler instead of false success
    svc = WorkflowService()
    gate_called = {"count": 0}
    state = {"verified": False}

    async def _fake_gate(client, chat_id, messages, tried_ids, log_fn, **kwargs):
        if not state["verified"] and any("快速安全验证" in (getattr(m, "text", "") or "") for m in messages):
            gate_called["count"] += 1
            state["verified"] = True
            return True
        return False

    monkeypatch.setattr(svc, "_try_auto_pass_verify_gate_messages", _fake_gate)

    class _GateBotClient:
        async def send_message(self, chat_id, text):
            return SimpleNamespace(id=10)

        async def get_chat_history(self, chat_id, limit=8):
            if not state["verified"]:
                yield SimpleNamespace(
                    id=11,
                    from_user=SimpleNamespace(is_self=False),
                    text="🛡️ 快速安全验证（约 2 秒）\n为了让签到奖励公平发放，签到前请先完成一次网页验证。\n✅ 每 1 天只需验证一次",
                    caption=None,
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[[
                            SimpleNamespace(text="🛡️ 立即验证（2 秒）", callback_data=None, url=None, web_app=SimpleNamespace(url="https://v.example.com/app")),
                            SimpleNamespace(text="✅ 已验证，继续", callback_data="continue", url=None, web_app=None),
                        ]]
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=12,
                    from_user=SimpleNamespace(is_self=False),
                    text="🎉 签到成功！获得 5 积分",
                    caption=None,
                    reply_markup=None,
                )

    logs: list[str] = []
    ctx = {"current_chat_id": 9284636547, "started_chats": {9284636547}, "last_sent_msg_id": 10, "trigger_vars": {}}
    await svc._execute_smart_checkin(
        _GateBotClient(),
        {"id": "s1", "type": "smart_checkin", "target": "", "action_hint": "", "auto_verify": True, "auto_join": False, "wait_timeout": 2},
        ctx,
        logs.append,
    )
    assert gate_called["count"] == 1
    assert "5" in (ctx.get("extracted_values") or [])
    assert any("签到成功" in line for line in logs)


@pytest.mark.asyncio
async def test_smart_checkin_fails_fast_on_failed_gate_and_inline_sitekey_extract(tmp_path, monkeypatch):
    """Failed Mini App gate in smart_checkin must abort immediately (no 2nd verification loop); JS inline sitekey extracted."""
    from backend.core.config import get_settings
    from backend.services.workflow_modules.webapp_browser import _extract_static_captcha_from_html
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    # 1. Inline JS sitekey extraction fallback
    js_html = '<script>window.CFG = { sitekey: "0x4AAAAAAA1234567890abcd" };</script>'
    parsed = _extract_static_captcha_from_html(js_html)
    assert parsed["kind"] == "turnstile"
    assert parsed["sitekey"] == "0x4AAAAAAA1234567890abcd"

    # 2. Failed Mini App verification gate must raise immediately instead of looping
    svc = WorkflowService()
    monkeypatch.setattr(svc, "_has_global_captcha_solver", lambda: True)
    attempts = {"count": 0}

    async def _fail_webapp(*args, **kwargs):
        attempts["count"] += 1
        return False

    monkeypatch.setattr(svc, "_try_webapp_verification", _fail_webapp)

    class _LoopBotClient:
        async def send_message(self, chat_id, text):
            return SimpleNamespace(id=20)

        async def get_chat_history(self, chat_id, limit=8):
            yield SimpleNamespace(
                id=21,
                from_user=SimpleNamespace(is_self=False),
                text="🛡 人机验证\n点下面的按钮打开验证页",
                caption=None,
                reply_markup=SimpleNamespace(
                    inline_keyboard=[[
                        SimpleNamespace(
                            text="✅ 打开验证页",
                            callback_data=None,
                            url=None,
                            web_app=SimpleNamespace(url="https://example.org/verify"),
                        )
                    ]]
                ),
            )

    logs: list[str] = []
    ctx = {"current_chat_id": 9272371916, "started_chats": {9272371916}, "last_sent_msg_id": 20, "trigger_vars": {}}
    with pytest.raises(RuntimeError, match="前置安全验证小程序"):
        await svc._execute_smart_checkin(
            _LoopBotClient(),
            {"id": "s1", "type": "smart_checkin", "target": "", "action_hint": "签到", "auto_verify": True, "auto_join": False, "wait_timeout": 2},
            ctx,
            logs.append,
        )
    assert attempts["count"] == 1


@pytest.mark.asyncio
async def test_post_verify_confirm_scans_recent_messages(tmp_path, monkeypatch):
    """_click_post_verify_confirm falls back to recent messages when matched_msg is stale."""
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    clicked: list[tuple[int, str]] = []

    class _FreshConfirmClient:
        async def get_chat_history(self, chat_id, limit=4):
            yield SimpleNamespace(
                id=502,
                from_user=SimpleNamespace(is_self=False),
                text="请确认继续",
                caption=None,
                reply_markup=SimpleNamespace(
                    inline_keyboard=[[
                        SimpleNamespace(text="✅ 已验证，继续", callback_data="confirm_ok", url=None, web_app=None)
                    ]]
                ),
            )

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            clicked.append((message_id, str(callback_data)))
            return SimpleNamespace(message="ok")

    stale_msg = SimpleNamespace(
        id=501,
        from_user=SimpleNamespace(is_self=False),
        text="旧消息",
        caption=None,
        reply_markup=None,
    )
    logs: list[str] = []
    ok_confirm = await svc._click_post_verify_confirm(
        _FreshConfirmClient(),
        9284636547,
        stale_msg,
        [],
        logs.append,
        ctx={},
    )
    assert ok_confirm is True
    assert clicked == [(502, "confirm_ok")]


def test_webapp_frame_sitekey_and_json_sitekey_extraction():
    """_extract_sitekey_from_frames reads closed Shadow-DOM Turnstile iframes; JSON siteKey parsed."""
    from backend.services.workflow_modules.webapp_browser import (
        _extract_sitekey_from_frames,
        _extract_static_captcha_from_html,
    )

    fake_page = SimpleNamespace(
        frames=[
            SimpleNamespace(url="https://v.example.com/api/telegram/app?c=123"),
            SimpleNamespace(
                url="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile/if/ov2/av0/rcv/abc/0x4AAAAAAA9876543210zyx/light/fbE/new/normal/"
            ),
        ]
    )
    found = _extract_sitekey_from_frames(fake_page)
    assert found == {"kind": "turnstile", "sitekey": "0x4AAAAAAA9876543210zyx"}

    json_payload = '{"ok":true,"turnstileSiteKey":"0x4AAAAAAA_JSON_KEY_1234"}'
    parsed = _extract_static_captcha_from_html(json_payload)
    assert parsed["kind"] == "turnstile"
    assert parsed["sitekey"] == "0x4AAAAAAA_JSON_KEY_1234"

    obf_html = '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script><script>const x="0x4AAAAAAA_OBF_KEY_9999";</script>'
    parsed2 = _extract_static_captcha_from_html(obf_html)
    assert parsed2["kind"] == "turnstile"
    assert parsed2["sitekey"] == "0x4AAAAAAA_OBF_KEY_9999"


@pytest.mark.asyncio
async def test_captcha_hook_intercepts_frozen_defineproperty_turnstile():
    """_CAPTCHA_HOOK_JS must capture sitekey+callback even when window.turnstile is defined via Object.defineProperty + Object.freeze."""
    pytest.importorskip("playwright.async_api")
    from playwright.async_api import async_playwright
    from backend.services.workflow_modules.webapp_browser import (
        _CAPTCHA_HOOK_JS,
        _INJECT_TOKEN_JS,
        _STATE_JS,
    )

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            ctx = await browser.new_context()
            await ctx.add_init_script(_CAPTCHA_HOOK_JS)
            page = await ctx.new_page()
            await page.set_content(
                """<!doctype html><html><body>
                <div id="ts"></div>
                <script>
                  window.__gotToken = '';
                  const frozenTs = Object.freeze({
                    render: function(el, opts) { return 'wid_1'; },
                    getResponse: function() { return ''; }
                  });
                  Object.defineProperty(window, 'turnstile', {
                    value: frozenTs,
                    writable: false,
                    configurable: false
                  });
                  window.turnstile.render('#ts', {
                    sitekey: '0x4AAAAAAA_FROZEN_TEST_1234',
                    callback: function(tok) { window.__gotToken = tok; }
                  });
                </script></body></html>"""
            )
            st = await page.evaluate(_STATE_JS)
            assert st["params"]["sitekey"] == "0x4AAAAAAA_FROZEN_TEST_1234"
            assert st["hasCallback"] is True
            inj = await page.evaluate(_INJECT_TOKEN_JS, {"token": "tok_solved_999", "kind": "turnstile"})
            assert inj["delivered"] is True and inj["called"] is True
            assert await page.evaluate("() => window.__gotToken") == "tok_solved_999"
            assert await page.evaluate("() => window.turnstile.getResponse()") == "tok_solved_999"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_turnstile_stub_captures_action_and_callback_when_script_missing(monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")
    from backend.services.workflow_modules import webapp_browser

    captured_calls: list[dict] = []

    async def fake_solve_turnstile(provider, api_key, **kwargs):
        captured_calls.append({"provider": provider, **kwargs})
        return {"token": "tok_with_action_ok", "user_agent": "ua"}

    async def fake_safe_url(url: str, **_kwargs) -> bool:
        return True

    html = """<!doctype html>
<html><head><title>Check</title>
<script src="http://127.0.0.1:1/challenges.cloudflare.com/turnstile/v0/api.js?render=explicit" defer></script>
</head><body>
<h1 id="title">Security check</h1><div id="box"></div>
<script>
(function(){
  var SITE = "0x4AAAAAAFkrz_vMtl2VvMx7";
  var send = function(token) {
    window.__submitted = { token: token };
    document.getElementById('title').textContent = '✅ Passed';
    window.__tgWebAppClosed = true;
  };
  var start = function() {
    if (!window.turnstile) { setTimeout(start, 50); return; }
    window.turnstile.render('#box', { sitekey: SITE, action: 'tgcheck', callback: send });
  };
  start();
})();
</script>
</body></html>"""

    monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_solve_turnstile)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", fake_safe_url)

    # Serve the HTML from a local http server in-process so page.goto works cleanly
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs: list[str] = []
        res = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/api/telegram/app?c=test",
            log_fn=logs.append,
            timeout=25.0,
            captcha_provider="capmonster",
            captcha_api_key="dummy-key",
        )
        assert res["ok"] is True, f"Expected ok=True, got {res}, logs={logs}"
        assert res["token"] == "tok_with_action_ok"
        assert len(captured_calls) == 1
        assert captured_calls[0]["website_key"] == "0x4AAAAAAFkrz_vMtl2VvMx7"
        assert captured_calls[0]["action"] == "tgcheck"
        assert any("回调代理" in line for line in logs)
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_smart_checkin_does_not_false_pass_when_stuck_on_verify_gate(monkeypatch):
    from backend.services.workflow_modules.executor import WorkflowExecutorMixin

    class DummyExecutor(WorkflowExecutorMixin):
        async def _fetch_recent_messages(self, client, chat_id, limit=10):
            class Msg:
                id = 101
                text = "🛡 人机验证\n点下面的按钮打开验证页，通过后 5 天内不用再验。"
                caption = ""
                out = False
                from_user = type("U", (), {"is_self": False, "is_bot": True})()
                reply_markup = None
            return [Msg()]

        async def _try_handle_verify_gate_in_messages(self, *args, **kwargs):
            return False

        async def _call_tg_with_flood_retry(self, fn, log_fn, label):
            return await fn()

    class DummyClient:
        async def get_chat(self, peer):
            return type("C", (), {"id": 123, "username": "demo_bot"})()

        async def send_message(self, chat_id, text):
            return type("M", (), {"id": 100})()

    ex = DummyExecutor()
    step = {
        "id": "s_smart",
        "type": "smart_checkin",
        "target": "@demo_bot",
        "action_hint": "签到",
        "auto_join": False,
        "auto_verify": True,
        "max_rounds": 2,
        "wait_timeout": 1.0,
    }
    ctx = {
        "chat_id": 123,
        "target_bot": "@demo_bot",
        "trigger_vars": {},
        "extracted": [],
    }
    logs: list[str] = []
    with pytest.raises(RuntimeError, match="仍停留在人机验证门禁"):
        await ex._execute_smart_checkin(DummyClient(), step, ctx, logs.append)


@pytest.mark.asyncio
async def test_webapp_browser_fast_fails_custom_graphic_captcha_before_solver(monkeypatch):
    pytest.importorskip("playwright.async_api")
    from backend.services.workflow_modules import webapp_browser

    solver_called = False

    async def fake_solve_turnstile(*args, **kwargs):
        nonlocal solver_called
        solver_called = True
        return {"token": "should_not_be_called", "user_agent": "ua"}

    async def fake_safe_url(url: str, **_kwargs) -> bool:
        return True

    html = """<!doctype html>
<html><head><title>人机验证</title>
<script src="http://127.0.0.1:1/challenges.cloudflare.com/turnstile/v0/api.js?render=explicit" defer></script>
</head><body>
<h1>人机验证</h1>
<p>按提示输入图中的字符</p>
<button>换一张</button>
<script>var SITE = "0x4AAAAAAGkHZiwzx0123456";</script>
</body></html>"""

    monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_solve_turnstile)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", fake_safe_url)

    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs: list[str] = []
        res = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/verify?t=1",
            log_fn=logs.append,
            timeout=20.0,
            captcha_provider="capmonster",
            captcha_api_key="dummy-key",
        )
        assert res["ok"] is False
        assert "图形字符" in res["reason"]
        assert solver_called is False
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_workflow_scheduler_queues_excess_runs_and_bounds_finished_memory(monkeypatch):
    import asyncio
    from backend.services.workflows import WorkflowService

    svc = WorkflowService()
    svc._max_concurrent_runs = 2
    svc._max_finished_active_runs = 2

    running_now = 0
    peak_running = 0
    gate = asyncio.Event()
    executed_ids: list[str] = []

    async def fake_execute_for_account(
        *, account_name, workflow, steps, log_fn, extra_vars=None, step_callback=None
    ):
        nonlocal running_now, peak_running
        running_now += 1
        peak_running = max(peak_running, running_now)
        executed_ids.append(workflow["id"])
        try:
            await gate.wait()
            return True, "", len(steps), "ok"
        finally:
            running_now -= 1

    monkeypatch.setattr(svc, "_resolve_execution_accounts", lambda wf, accs: ["acc1"])
    monkeypatch.setattr(svc, "_execute_for_account", fake_execute_for_account)

    wf_ids = []
    for i in range(4):
        wf = svc.create_workflow(
            name=f"queue-test-{i}",
            target_bots=["me"],
            steps=[{"type": "wait", "seconds": "0"}],
        )
        wf_ids.append(wf["id"])

    statuses = []
    for wid in wf_ids:
        statuses.append(await svc.start_workflow_run(wid))

    # Give tasks a tick to enter scheduler semaphore
    await asyncio.sleep(0.05)

    running_states = [svc.get_run_status(wid)["state"] for wid in wf_ids]
    assert running_states.count("running") == 2, f"Expected 2 running, got {running_states}"
    assert running_states.count("queued") == 2, f"Expected 2 queued, got {running_states}"

    # Duplicate trigger on a queued workflow must return already_running=True
    queued_id = wf_ids[running_states.index("queued")]
    dup_res = await svc.start_workflow_run(queued_id)
    assert dup_res.get("already_running") is True
    assert svc.is_workflow_running(queued_id) is True

    # Verify queue positions are 1 and 2
    q_positions = sorted(
        int(svc.get_run_status(wid).get("queue_position") or 0)
        for wid in wf_ids
        if svc.get_run_status(wid)["state"] == "queued"
    )
    assert q_positions == [1, 2]

    # Release gate and wait for all 4 workflows to finish
    gate.set()
    tasks = [svc._active_tasks.get(wid) for wid in wf_ids]
    await asyncio.gather(*(t for t in tasks if t is not None))

    assert peak_running == 2
    assert len(executed_ids) == 4
    assert svc._run_queue_order == []
    # Memory eviction must cap finished _active_runs to _max_finished_active_runs (2)
    assert len(svc._active_runs) <= 2


@pytest.mark.asyncio
async def test_workflow_browser_default_concurrency_is_memory_safe(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    monkeypatch.delenv("WEBAPP_BROWSER_CONCURRENCY", raising=False)
    assert webapp_browser._resolve_browser_concurrency() == 1
    monkeypatch.setenv("WEBAPP_BROWSER_CONCURRENCY", "99")
    assert webapp_browser._resolve_browser_concurrency() == 4


@pytest.mark.asyncio
async def test_stop_queued_workflow_cancels_immediately_and_recomputes_queue_positions(
    tmp_path: Path, monkeypatch
):
    import asyncio
    import time
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    svc._max_concurrent_runs = 1
    gate = asyncio.Event()
    started_ids: list[str] = []

    async def fake_execute_for_account(
        *, account_name, workflow, steps, log_fn, extra_vars=None, step_callback=None
    ):
        started_ids.append(workflow["id"])
        await gate.wait()
        return True, "", len(steps), "ok"

    monkeypatch.setattr(svc, "_resolve_execution_accounts", lambda wf, accs=None: ["acc1"])
    monkeypatch.setattr(svc, "_execute_for_account", fake_execute_for_account)

    wf_ids = []
    for i in range(4):
        wf = svc.create_workflow(
            name=f"queued-cancel-{i}",
            account_names=["acc1"],
            target_bots=["me"],
            steps=[{"type": "wait", "seconds": "0"}],
        )
        wf_ids.append(wf["id"])

    for wid in wf_ids:
        await svc.start_workflow_run(wid)

    # Give event loop a tick so wf_ids[0] acquires the scheduler slot
    await asyncio.sleep(0.03)
    assert svc.get_run_status(wf_ids[0])["state"] == "running"
    assert svc.get_run_status(wf_ids[1])["state"] == "queued"
    assert svc.get_run_status(wf_ids[1])["queue_position"] == 1
    assert svc.get_run_status(wf_ids[2])["queue_position"] == 2
    assert svc.get_run_status(wf_ids[3])["queue_position"] == 3

    # Stop the first queued workflow -> must return immediately & shift remaining queue positions
    t0 = time.monotonic()
    stopped = await svc.stop_workflow_run(wf_ids[1])
    elapsed = time.monotonic() - t0

    assert elapsed < 0.25, f"Stopping a queued workflow took too long: {elapsed:.3f}s"
    assert stopped["state"] == "cancelled"
    assert stopped["queue_position"] == 0
    assert stopped["success"] is False
    assert svc.is_workflow_running(wf_ids[1]) is False
    assert wf_ids[1] not in svc._run_queue_order
    assert wf_ids[1] not in svc._active_tasks
    assert svc.get_run_status(wf_ids[2])["queue_position"] == 1
    assert svc.get_run_status(wf_ids[3])["queue_position"] == 2

    # Immediately restarting the cancelled workflow must queue cleanly at #3 without clobbering
    restarted = await svc.start_workflow_run(wf_ids[1])
    assert restarted["state"] == "queued"
    assert restarted["queue_position"] == 3
    assert svc._active_tasks.get(wf_ids[1]) is not None

    # Allow cancelled old task tick to settle; restarted task must remain intact
    await asyncio.sleep(0.03)
    assert svc.get_run_status(wf_ids[1])["state"] == "queued"
    assert svc._active_tasks.get(wf_ids[1]) is not None

    # Release gate and verify all 4 workflows finish cleanly
    gate.set()
    tasks = [svc._active_tasks.get(wid) for wid in wf_ids]
    await asyncio.gather(*(t for t in tasks if t is not None))
    assert svc._run_queue_order == []
    assert set(started_ids) == set(wf_ids)


@pytest.mark.asyncio
async def test_workflow_history_cache_bounds_consistency_fast_polling_and_lock_timeout(
    tmp_path: Path, monkeypatch
):
    import asyncio
    import time
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService
    from backend.utils.account_locks import get_account_lock

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    svc = WorkflowService()
    svc._max_latest_history_cache = 3
    svc._max_history_entries_cache = 2
    svc._max_concurrent_runs = 2

    wf_ids: list[str] = []
    now = datetime.now(timezone.utc).isoformat()
    for i in range(5):
        wf = svc.create_workflow(
            name=f"cache-bound-wf-{i}",
            account_names=[f"acc_{i}"],
            target_bots=["me"],
            steps=[{"type": "wait", "seconds": "0"}],
        )
        wf_ids.append(wf["id"])
        svc._save_history_entry(
            wf["id"],
            {
                "run_id": f"run_{i}_v1",
                "state": "finished",
                "success": True,
                "total_accounts": 1,
                "success_count": 1,
                "failed_count": 0,
                "started_at": now,
                "finished_at": now,
                "account_results": [{"account_name": f"acc_{i}", "status": "success", "finished_at": now}],
                "logs": [f"log_{i}"],
            },
            workflow_name=wf["name"],
        )

    # 1. Caches must respect configured LRU bounds
    assert len(svc._latest_history_cache) <= 3
    assert len(svc._history_entries_cache) <= 2

    # 2. Direct disk mutation must invalidate both summary & entries caches cleanly
    target_id = wf_ids[-1]
    hist_path = svc._history_file(target_id, ensure_dir=False)
    mutated = [
        {
            "run_id": "run_mutated_disk",
            "state": "finished",
            "success": False,
            "total_accounts": 1,
            "success_count": 0,
            "failed_count": 1,
            "started_at": now,
            "finished_at": now,
            "account_results": [{"account_name": "acc_4", "status": "failed", "finished_at": now}],
            "logs": ["disk mutated payload with different byte length"],
        }
    ]
    hist_path.write_text(json.dumps(mutated, ensure_ascii=False), encoding="utf-8")
    listed = svc.list_workflows()
    listed_by_id = {w["id"]: w for w in listed}
    assert listed_by_id[target_id]["last_run"]["run_id"] == "run_mutated_disk"
    assert svc.get_history(target_id, limit=5)[0]["run_id"] == "run_mutated_disk"

    # 3. delete_workflow cleans BOTH _latest_history_cache and _history_entries_cache
    assert svc.delete_workflow(target_id) is True
    assert target_id not in svc._latest_history_cache
    assert target_id not in svc._history_entries_cache

    # 4. Fast list_workflows / get_run_status polling under concurrent runs
    gate = asyncio.Event()

    async def fake_execute_for_account(
        *, account_name, workflow, steps, log_fn, extra_vars=None, step_callback=None
    ):
        await gate.wait()
        return True, "", len(steps), "ok"

    monkeypatch.setattr(svc, "_execute_for_account", fake_execute_for_account)
    active_ids = wf_ids[:3]
    for wid in active_ids:
        await svc.start_workflow_run(wid)
    await asyncio.sleep(0.03)

    # Warm pass + 20 timed polls while 2 workflows run and 1 is queued
    svc.list_workflows()
    t0 = time.monotonic()
    for _ in range(20):
        rows = svc.list_workflows()
        assert len(rows) == 4
        for wid in active_ids:
            st = svc.get_run_status(wid)
            assert st["state"] in ("running", "queued")
    avg_ms = ((time.monotonic() - t0) / 20.0) * 1000.0
    assert avg_ms < 25.0, f"Hot-path list/status poll too slow: {avg_ms:.2f}ms/iter"

    gate.set()
    tasks = [svc._active_tasks.get(wid) for wid in active_ids]
    await asyncio.gather(*(t for t in tasks if t is not None))

    # 5. Per-account lock contention timeout in executor prevents indefinite hang
    exec_svc = WorkflowService(client_factory=lambda _acc: SimpleNamespace())
    exec_svc._account_lock_timeout_seconds = 0.08
    lock = get_account_lock("acc_locked_test")
    await lock.acquire()
    logs_locked: list[str] = []
    try:
        ok, err, completed, _ = await exec_svc._execute_for_account(
            account_name="acc_locked_test",
            workflow={"id": "wf_lock", "name": "LockTest", "target_bots": ["me"]},
            steps=[{"id": "s1", "type": "wait", "seconds": "0"}],
            log_fn=logs_locked.append,
        )
        assert ok is False
        assert "执行锁超时" in err
        assert completed == 0
        assert any("排队等待账号锁释放" in line for line in logs_locked)
    finally:
        lock.release()
