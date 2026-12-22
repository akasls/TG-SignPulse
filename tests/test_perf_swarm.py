"""Performance & responsiveness optimization regression tests."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.core.auth import get_current_user
from backend.core.config import get_settings
from backend.core import database as db_mod
from backend.main import app
from backend.models.login_log import LoginLog
from backend.models.task_log import TaskLog
from backend.models.workflow_history import WorkflowRunHistory
from backend.services.config import ConfigService


def _fake_user():
    return SimpleNamespace(id=1, username="perf_admin", is_admin=True)


def test_sqlite_pragmas_indexes_and_backup_restore_compatibility(tmp_path, monkeypatch):
    """Verify SQLite WAL/cache/checkpoint PRAGMAs, idempotent indexes, and hot backup/restore."""
    db_file = tmp_path / "perf_test.sqlite3"
    backup_dir = tmp_path / "backups"

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    prev_engine = db_mod._engine
    prev_session = db_mod._SessionLocal
    monkeypatch.setattr(db_mod, "_engine", None)
    monkeypatch.setattr(db_mod, "_SessionLocal", None)

    try:
        db_mod.init_engine()
        engine = db_mod.get_engine()
        db_mod.Base.metadata.create_all(bind=engine)
        # Idempotent schema/index migration
        db_mod.ensure_schema_migrations(engine)
        db_mod.ensure_schema_migrations(engine)

        with engine.connect() as conn:
            journal_mode = str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower()
            synchronous = int(conn.execute(text("PRAGMA synchronous")).scalar())
            temp_store = int(conn.execute(text("PRAGMA temp_store")).scalar())
            busy_timeout = int(conn.execute(text("PRAGMA busy_timeout")).scalar())
            cache_size = int(conn.execute(text("PRAGMA cache_size")).scalar())
            wal_auto = int(conn.execute(text("PRAGMA wal_autocheckpoint")).scalar())
            journal_limit = int(conn.execute(text("PRAGMA journal_size_limit")).scalar())

            indexes = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='index'")
                ).fetchall()
            }

        assert journal_mode == "wal"
        assert synchronous == 1  # NORMAL
        assert temp_store == 2  # MEMORY
        assert busy_timeout == 30000
        assert cache_size == -8000
        assert wal_auto == 1000
        assert journal_limit == 67108864

        for expected_idx in (
            "ix_login_logs_created_at",
            "ix_task_logs_task_started",
            "ix_wf_hist_wf_created",
            "ix_wf_hist_acc_created",
            "ix_wf_hist_created_id",
        ):
            assert expected_idx in indexes

        # Seed a row, hot-backup, mutate, and restore cleanly under WAL mode
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO login_logs (username, ip_address, detail, success, created_at) "
                    "VALUES ('v1_user', '127.0.0.1', 'OK', 1, '2026-12-20 00:00:00')"
                )
            )
        snap = db_mod.backup_sqlite_database(max_backups=3, backup_dir=backup_dir)
        assert snap is not None and snap.exists()

        with engine.begin() as conn:
            conn.execute(text("UPDATE login_logs SET username = 'v2_user'"))

        res = db_mod.restore_sqlite_backup(snap.name, backup_dir=backup_dir)
        assert res["restored"] == snap.name
        assert res["safety_backup"] is not None

        with engine.connect() as conn:
            restored_user = conn.execute(text("SELECT username FROM login_logs")).scalar()
        assert restored_user == "v1_user"

        engine.dispose()
    finally:
        db_mod._engine = prev_engine
        db_mod._SessionLocal = prev_session
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_accounts_status_check_bounded_concurrency_and_order(monkeypatch):
    """Batch account status check executes concurrently (bounded) while preserving order and error isolation."""
    from backend.api.routes import accounts as accounts_route

    in_flight = 0
    max_in_flight = 0

    class _FakeTg:
        async def check_account_status(self, name: str, timeout_seconds: float = 6.0):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            try:
                await asyncio.sleep(0.08)
                if name == "acc_boom":
                    raise RuntimeError("transient error")
                return {
                    "account_name": name,
                    "ok": True,
                    "status": "connected",
                    "message": "ok",
                    "needs_relogin": False,
                }
            finally:
                in_flight -= 1

    monkeypatch.setattr(accounts_route, "get_telegram_service", lambda: _FakeTg())

    req = accounts_route.AccountStatusCheckRequest(
        account_names=["acc_1", "acc_boom", "acc_3", "acc_4", "acc_5"],
        timeout_seconds=5.0,
    )
    resp = await accounts_route.check_accounts_status(req, current_user=_fake_user())
    names = [item.account_name for item in resp.results]
    assert names == ["acc_1", "acc_boom", "acc_3", "acc_4", "acc_5"]
    assert resp.results[1].ok is False
    assert resp.results[1].code == "STATUS_CHECK_FAILED"
    assert resp.results[0].ok is True
    # Bounded concurrency: >1 concurrent, <=3 concurrent
    assert 2 <= max_in_flight <= 3


def test_accounts_diagnostics_and_recent_logs_skip_flow_logs(tmp_path, monkeypatch):
    """Diagnostics & recent logs pass include_flow_logs=False and reuse pre-computed session sizes."""
    from backend.api.routes import accounts as accounts_route

    wf_calls: list[dict] = []
    today_iso = datetime.now().strftime("%Y-%m-%dT09:00:00")

    class _FakeTg:
        def list_accounts(self):
            return [
                {
                    "name": "acc_fast",
                    "tags": ["VIP"],
                    "proxy": "socks5://user:pass@10.0.0.2:1080",
                    "size": 4096,
                    "status": "connected",
                    "needs_relogin": False,
                }
            ]

    class _FakeWf:
        def list_workflows(self):
            return [
                {"enabled": True, "account_names": ["@tag:vip"]},
                {"enabled": True, "account_names": ["*"]},
                {"enabled": False, "account_names": ["*"]},
            ]

        def get_unified_history_logs(self, **kwargs):
            wf_calls.append(kwargs)
            return [
                {
                    "account_name": "acc_fast",
                    "task_name": "wf_daily",
                    "message": "ok",
                    "last_target_message": "done",
                    "success": True,
                    "time": today_iso,
                }
            ]

    class _FakeSign:
        def get_filtered_history_logs(self, **kwargs):
            return []

        def get_recent_history_logs(self, **kwargs):
            return []

    monkeypatch.setattr(accounts_route, "get_telegram_service", lambda: _FakeTg())
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: _FakeWf())
    monkeypatch.setattr("backend.services.sign_tasks.get_sign_task_service", lambda: _FakeSign())

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)

        r_diag = client.get("/api/accounts/diagnostics")
        assert r_diag.status_code == 200
        d = r_diag.json()["acc_fast"]
        assert d["bound_workflows"] == 2
        assert d["session_size_kb"] == 4.0
        assert d["proxy_label"] == "socks5://10.0.0.2:1080"
        assert d["success_rate"] == 100

        r_recent = client.get("/api/accounts/logs/recent?limit=10")
        assert r_recent.status_code == 200
        assert len(r_recent.json()) == 1
        assert r_recent.json()[0]["bot_message"] == "done"

        assert len(wf_calls) == 2
        assert all(call.get("include_flow_logs") is False for call in wf_calls)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_storage_stats_scandir_workdir_keyed_cache_and_cleanup(tmp_path, monkeypatch):
    """Storage stats uses os.scandir, keys cache by workdir, and cleanup preserves protected files."""
    from backend.api.routes import config as config_route

    dir_a = tmp_path / "wd_a"
    dir_b = tmp_path / "wd_b"
    (dir_a / "avatars").mkdir(parents=True)
    (dir_a / "backups").mkdir(parents=True)
    (dir_b / "avatars").mkdir(parents=True)

    cache_img = dir_a / "avatars" / "u1.jpg"
    cache_img.write_bytes(b"a" * 2048)
    stale_tmp = dir_a / "old.tmp"
    stale_tmp.write_bytes(b"t" * 1024)
    old_mtime = time.time() - 3600
    os.utime(stale_tmp, (old_mtime, old_mtime))

    fresh_tmp = dir_a / "writing.tmp"
    fresh_tmp.write_bytes(b"f" * 512)
    sess_file = dir_a / "keep.session"
    sess_file.write_bytes(b"s" * 4096)

    (dir_b / "avatars" / "u2.jpg").write_bytes(b"b" * 1024)

    svc = ConfigService()
    svc.workdir = dir_a
    monkeypatch.setattr(config_route, "get_config_service", lambda: svc)
    monkeypatch.setattr(config_route, "_STORAGE_STATS_CACHE", ("", 0.0, None))

    stats_a = config_route._collect_storage_stats(force=False)
    assert stats_a.workdir == str(dir_a)
    assert stats_a.file_count == 4
    assert stats_a.reclaimable_bytes == 2048 + 1024 + 512

    # Switching workdir must NOT return stale cache from dir_a
    svc.workdir = dir_b
    stats_b = config_route._collect_storage_stats(force=False)
    assert stats_b.workdir == str(dir_b)
    assert stats_b.file_count == 1
    assert stats_b.total_bytes == 1024

    # Cleanup on dir_a deletes avatars + stale tmp, keeps session & fresh tmp
    svc.workdir = dir_a
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)
        res = client.post(
            "/api/config/storage-cleanup",
            json={"clear_cache": True, "vacuum_db": False},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["removed_files"] == 2
        assert not cache_img.exists()
        assert not stale_tmp.exists()
        assert fresh_tmp.exists()
        assert sess_file.exists()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_logs_routes_offset_short_circuit_and_ledger_limit_bounds(monkeypatch):
    """High-offset task logs short-circuit without I/O and ledger enforces bounded limits."""
    from backend.api.routes import logs as logs_route

    sign_called = False
    wf_called = False
    observed_ledger_limits: list[int] = []

    class _FakeSign:
        def get_filtered_history_logs(self, **_kw):
            nonlocal sign_called
            sign_called = True
            return []

    class _FakeWf:
        def get_unified_history_logs(self, **_kw):
            nonlocal wf_called
            wf_called = True
            return []

        def get_extracted_ledger(self, account_name=None, limit=200):
            del account_name
            observed_ledger_limits.append(limit)
            return []

    monkeypatch.setattr(logs_route, "get_sign_task_service", lambda: _FakeSign())
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: _FakeWf())

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)

        r_high = client.get("/api/logs/tasks?offset=1000&limit=50")
        assert r_high.status_code == 200
        assert r_high.json() == []
        assert sign_called is False
        assert wf_called is False

        r_big = client.get("/api/logs/ledger?limit=99999")
        assert r_big.status_code == 200
        r_neg = client.get("/api/logs/ledger?limit=-5")
        assert r_neg.status_code == 200
        assert observed_ledger_limits == [500, 1]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_events_threadsafe_notify_and_projected_query(monkeypatch):
    """notify_task_log_event wakes asyncio subscribers safely from worker threads."""
    from backend.api.routes import events as events_route

    ev = asyncio.Event()
    loop = asyncio.get_running_loop()
    events_route._LOG_SUBSCRIBERS.add(ev)
    events_route._SUBSCRIBER_LOOPS[ev] = loop
    try:
        worker = threading.Thread(target=events_route.notify_task_log_event, daemon=True)
        worker.start()
        worker.join(timeout=2.0)
        await asyncio.wait_for(ev.wait(), timeout=2.0)
        assert ev.is_set()
    finally:
        events_route._LOG_SUBSCRIBERS.discard(ev)
        events_route._SUBSCRIBER_LOOPS.pop(ev, None)
