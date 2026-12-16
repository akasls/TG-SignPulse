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
