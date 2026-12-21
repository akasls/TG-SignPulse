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
async def test_open_webapp_init_data_extraction_and_hitl_captcha_resume(tmp_path, monkeypatch):
    """open_webapp extracts tgWebAppData for non-CAPTCHA Mini Apps and uses HITL pause+resume on Turnstile."""
    import asyncio
    from backend.core.config import get_settings
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()

    notified: list[dict] = []

    async def _fake_human_notify(settings, **kwargs):
        notified.append(kwargs)
        return True

    monkeypatch.setattr(
        "backend.services.push_notifications.send_human_verification_notification",
        _fake_human_notify,
    )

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
    assert len(notified) == 0

    # Case 2: Turnstile CAPTCHA detected -> alerts user, exposes waiting_human, resumes cleanly when user clicks Resume
    svc2 = WorkflowService(
        client_factory=lambda _acc: _MiniAppClient(
            '<html><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script></html>'
        )
    )
    svc2._human_poll_interval = 0.05
    monkeypatch.setattr(svc2, "_resolve_execution_accounts", lambda w, ov=None: ["acc_cf"])
    wf2 = svc2.create_workflow(
        name="CF MiniApp HITL",
        account_names=["acc_cf"],
        target_bot="@cf_bot",
        trigger_mode="manual",
        steps=[
            {
                "id": "w_cf",
                "type": "open_webapp",
                "webapp_url": "https://cf.example.com/verify",
                "wait_for_human_on_captcha": True,
                "human_wait_timeout": 15,
                "enabled": True,
            }
        ],
    )
    await svc2.start_workflow_run(wf2["id"], account_names=["acc_cf"])

    # Wait until workflow enters waiting_human state
    for _ in range(40):
        st = svc2.get_run_status(wf2["id"])
        if st.get("waiting_human"):
            break
        await asyncio.sleep(0.05)

    st_wait = svc2.get_run_status(wf2["id"])
    assert st_wait["waiting_human"] is not None
    assert st_wait["waiting_human"]["account_name"] == "acc_cf"
    assert len(notified) == 1

    # Operator clicks "已完成验证，继续执行"
    res_resume = svc2.resume_human_verification(wf2["id"])
    assert res_resume["ok"] is True and res_resume["resumed"] is True

    task2 = svc2._active_tasks.get(wf2["id"])
    if task2 is not None:
        await asyncio.wait_for(task2, timeout=3.0)

    st_done = svc2.get_run_status(wf2["id"])
    assert st_done["state"] == "finished"
    assert st_done["success"] is True
    assert st_done["waiting_human"] is None


@pytest.mark.asyncio
async def test_open_webapp_dry_run_diagnostics_ai_and_control_bot_ok(tmp_path, monkeypatch):
    """open_webapp integrates across dry-run, diagnostics, AI generator, and Telegram control bot /ok & /brief."""
    import asyncio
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
                "wait_for_human_on_captcha": True,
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

    # 3. Diagnostics warns when HITL wait is enabled without push notification channels
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: type("Cfg", (), {"get_global_settings": lambda self: {}})(),
    )
    health = svc.validate_workflow_health(wf["id"])
    assert health is not None
    assert any("未配置通知推送渠道" in c["title"] for c in health["checks"])

    # 4. Control Bot /ok resumes paused waiting_human workflow & /brief summarizes status
    ev = asyncio.Event()
    svc._human_resume_events[wf["id"]] = ev
    svc._active_runs[wf["id"]] = {
        "workflow_id": wf["id"],
        "workflow_name": wf["name"],
        "state": "running",
        "waiting_human": {"account_name": "acc1", "target_label": "@mini_bot"},
    }
    bot = TelegramControlBotService()
    brief_reply = await bot.handle_command("/brief")
    assert "等待人工验证: 1" in brief_reply and "MiniApp Chain" in brief_reply

    ok_reply = await bot.handle_command("/ok")
    assert "已放行并继续执行" in ok_reply and ev.is_set() is True


@pytest.mark.asyncio
async def test_push_retry_inline_buttons_callback_query_and_runtime_waiting_human(tmp_path, monkeypatch):
    """Push transient retry, Telegram inline button + callback_query resume, and runtime waiting_human list."""
    import asyncio
    from backend.api.routes.config import _collect_runtime_status
    from backend.core.config import get_settings
    from backend.services import push_notifications as pn
    from backend.services.telegram_control_bot import TelegramControlBotService
    from backend.services.workflows import WorkflowService

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    monkeypatch.setattr(pn, "_PUSH_RETRY_DELAYS", (0.0, 0.0))

    # 1. Transient HTTP 503 retries and succeeds; HTTP 401 fails immediately without retry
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

    # 2. Human verification notification embeds safe URL button + ok:<wf_id> inline callback button
    ok_client = _FakeHttp([200, 200, 200, 200])
    monkeypatch.setattr(pn, "_get_http_client", lambda: ok_client)
    sent = await pn.send_human_verification_notification(
        {
            "telegram_bot_notify_enabled": True,
            "notify_channel": "telegram",
            "telegram_bot_token": token,
            "telegram_bot_chat_id": "999",
        },
        workflow_name="MiniApp Sign",
        account_name="acc1",
        target_label="@mini_bot",
        workflow_id="wf_demo_1",
        webapp_url="https://mini.example.com/verify",
    )
    assert sent is True
    payload = ok_client.calls[0][1]
    kb = payload["reply_markup"]["inline_keyboard"]
    assert kb[0][0]["url"] == "https://mini.example.com/verify"
    assert kb[1][0]["callback_data"] == "ok:wf_demo_1"

    # 3. RuntimeStatus exposes waiting_human_workflows & ControlBot callback_query resumes with whitelist check
    svc = WorkflowService()
    monkeypatch.setattr("backend.services.workflows._workflow_service", svc)
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: svc)

    ev = asyncio.Event()
    svc._human_resume_events["wf_demo_1"] = ev
    svc._active_runs["wf_demo_1"] = {
        "workflow_id": "wf_demo_1",
        "workflow_name": "MiniApp Sign",
        "state": "running",
        "waiting_human": {"account_name": "acc1", "target_label": "@mini_bot"},
    }
    rt = _collect_runtime_status()
    assert len(rt.waiting_human_workflows) == 1
    assert rt.waiting_human_workflows[0]["workflow_id"] == "wf_demo_1"

    bot = TelegramControlBotService()
    unauth = await bot.process_update(
        {
            "callback_query": {
                "id": "cb_bad",
                "data": "ok:wf_demo_1",
                "message": {"message_id": 10, "chat": {"id": 888}},
            }
        },
        bot_token=token,
        allowed_chat_id="999",
    )
    assert unauth is False and ev.is_set() is False

    authed = await bot.process_update(
        {
            "callback_query": {
                "id": "cb_ok",
                "data": "ok:wf_demo_1",
                "message": {"message_id": 10, "chat": {"id": 999}},
            }
        },
        bot_token=token,
        allowed_chat_id="999",
    )
    assert authed is True and ev.is_set() is True
    called_urls = [u for u, _ in ok_client.calls]
    assert any("answerCallbackQuery" in u for u in called_urls)
    assert any("editMessageReplyMarkup" in u for u in called_urls)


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
