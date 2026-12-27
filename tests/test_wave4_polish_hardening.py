from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.database import Base
from backend.models.alpha_drop import AlphaDrop
from backend.models.ephemeral_join import EphemeralJoin
from backend.models.loot_item import LootItem
from backend.services.anti_ban import (
    check_and_consume_daily_budget,
    get_daily_action_count,
    reset_daily_budgets,
)
from backend.services.keyword_monitor import KeywordMonitorService
from backend.services.mcp_server import handle_mcp_jsonrpc


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_alpha_radar_standalone_start_cached_cfg_and_proxy_breaker(tmp_path):
    svc = KeywordMonitorService()
    mock_client = MagicMock()
    mock_client.is_connected = True
    mock_client.add_handler = MagicMock(return_value=("h1", 0))
    mock_client.remove_handler = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    fake_cfg = MagicMock()
    fake_cfg.get_global_settings.return_value = {
        "alpha_radar_enabled": True,
        "alpha_radar_chats": "@alpha_channel",
        "alpha_radar_min_score": 4,
        "alpha_radar_push_min_score": 8,
        "proxy_strict_no_direct": False,
        "proxy_auto_failover": True,
    }
    fake_cfg.get_telegram_config.return_value = {"api_id": 12345, "api_hash": "hash"}

    fake_wf = MagicMock()
    fake_wf._discover_all_accounts.return_value = ["acct_standalone"]

    session_file = tmp_path / "acct_standalone.session"
    session_file.write_bytes(b"fake")

    with (
        patch.object(svc, "_load_rules", return_value=[]),
        patch.object(svc, "_load_workflow_rules", return_value=[]),
        patch("backend.services.config.get_config_service", return_value=fake_cfg),
        patch("backend.services.workflows.get_workflow_service", return_value=fake_wf),
        patch("backend.services.keyword_monitor.settings") as mock_settings,
        patch("backend.services.keyword_monitor.get_session_mode", return_value="file"),
        patch(
            "backend.services.proxy_pool.resolve_proxy_for_account",
            return_value="socks5://127.0.0.1:1080",
        ),
        patch("tg_signer.core.get_client", return_value=mock_client),
        patch("tg_signer.core._CLIENT_INSTANCES", {}),
    ):
        mock_settings.resolve_session_dir.return_value = tmp_path
        asyncio.run(svc.restart_from_tasks())

    assert svc._alpha_radar_cfg["enabled"] is True
    assert svc._alpha_radar_cfg["chats"] == "@alpha_channel"
    assert svc._alpha_radar_cfg["min_score"] == 4
    assert len(svc._handler_refs) == 1
    assert svc._handler_refs[0][0] == "acct_standalone"

    # Ensure incoming message uses cached _alpha_radar_cfg without calling get_global_settings()
    fake_cfg.get_global_settings.reset_mock()
    captured_tasks = []

    def _capture_task(coro):
        captured_tasks.append(coro)
        coro.close()
        return MagicMock()

    msg = SimpleNamespace(
        text="Free airdrop @CoolDropBot daily claim",
        caption=None,
        chat=SimpleNamespace(id=-1001234, username="alpha_channel", title="Alpha Channel"),
        from_user=SimpleNamespace(is_self=False, is_bot=False),
        outgoing=False,
        link="https://t.me/alpha_channel/1",
    )
    with (
        patch("backend.services.config.get_config_service", return_value=fake_cfg),
        patch("backend.services.keyword_monitor.asyncio.create_task", side_effect=_capture_task),
    ):
        asyncio.run(svc._on_workflow_message("acct_standalone", mock_client, msg))

    assert fake_cfg.get_global_settings.call_count == 0
    assert len(captured_tasks) == 1

    # Proxy circuit-breaker must skip account safely without calling get_client
    from backend.services.proxy_pool import ProxyCircuitBreakerError

    mock_get_client = MagicMock()
    svc2 = KeywordMonitorService()
    with (
        patch.object(svc2, "_load_rules", return_value=[]),
        patch.object(svc2, "_load_workflow_rules", return_value=[]),
        patch("backend.services.config.get_config_service", return_value=fake_cfg),
        patch("backend.services.workflows.get_workflow_service", return_value=fake_wf),
        patch("backend.services.keyword_monitor.settings") as mock_settings2,
        patch("backend.services.keyword_monitor.get_session_mode", return_value="file"),
        patch(
            "backend.services.proxy_pool.resolve_proxy_for_account",
            side_effect=ProxyCircuitBreakerError("no proxy available"),
        ),
        patch("tg_signer.core.get_client", mock_get_client),
        patch("tg_signer.core._CLIENT_INSTANCES", {}),
    ):
        mock_settings2.resolve_session_dir.return_value = tmp_path
        asyncio.run(svc2.restart_from_tasks())

    assert mock_get_client.call_count == 0
    assert svc2._handler_refs == []


def test_alpha_draft_workflow_persists_paused_workflow():
    from backend.api.routes import alpha as alpha_routes
    from backend.core.auth import get_current_user
    from backend.core.database import get_db

    SessionLocal = _make_memory_db()
    db = SessionLocal()
    drop = AlphaDrop(
        fingerprint="fp-draft-test-1",
        title="Test Drop Bot",
        summary="Daily check-in airdrop",
        category="airdrop",
        score=8,
        source_chat="@alpha",
        bot_links_json=json.dumps(["@TestDropBot"]),
        raw_text="Daily check-in @TestDropBot",
        status="new",
    )
    db.add(drop)
    db.commit()
    db.refresh(drop)

    created_payloads = []
    fake_wf_svc = MagicMock()
    fake_wf_svc.generate_workflow_draft = AsyncMock(
        return_value={
            "mode": "local",
            "summary": "draft ready",
            "draft": {
                "name": "Test Drop Auto Sign",
                "target_bot": "@TestDropBot",
                "steps": [{"id": "s1", "type": "send_message", "text": "/checkin"}],
                "trigger_mode": "daily",
                "schedule_time": "09:00",
                "enabled": True,
            },
        }
    )

    def _fake_create(**kwargs):
        created_payloads.append(kwargs)
        return {"id": "wf_alpha_1", "name": kwargs["name"], "enabled": kwargs["enabled"]}

    fake_wf_svc.create_workflow.side_effect = _fake_create

    app = FastAPI()
    app.include_router(alpha_routes.router, prefix="/api/alpha")

    def _override_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="admin")

    with patch("backend.services.workflows.get_workflow_service", return_value=fake_wf_svc):
        client = TestClient(app)
        resp = client.post(f"/api/alpha/drops/{drop.id}/draft-workflow")

    assert resp.status_code == 200
    body = resp.json()
    assert body["workflow"]["id"] == "wf_alpha_1"
    assert body["workflow"]["enabled"] is False
    assert body["drop"]["status"] == "drafted"
    assert len(created_payloads) == 1
    assert created_payloads[0]["enabled"] is False
    db.close()


def test_anti_ban_daily_budget_persists_across_restart(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    today_key = datetime.now().strftime("%Y-%m-%d")

    with patch("backend.core.config.get_settings", return_value=fake_settings):
        reset_daily_budgets(clear_disk=True)
        allowed1, c1 = check_and_consume_daily_budget("acct1", limit=3, day_key=today_key)
        allowed2, c2 = check_and_consume_daily_budget("acct1", limit=3, day_key=today_key)
        assert (allowed1, c1) == (True, 1)
        assert (allowed2, c2) == (True, 2)
        assert (tmp_path / "daily_action_budget.json").exists()

        # Simulate container restart (clear in-memory cache only, keep disk JSON)
        reset_daily_budgets(clear_disk=False)
        assert get_daily_action_count("acct1", day_key=today_key) == 2

        allowed3, c3 = check_and_consume_daily_budget("acct1", limit=3, day_key=today_key)
        allowed4, c4 = check_and_consume_daily_budget("acct1", limit=3, day_key=today_key)
        assert (allowed3, c3) == (True, 3)
        assert (allowed4, c4) == (False, 3)
        reset_daily_budgets(clear_disk=True)


def test_maintenance_prunes_new_automation_tables():
    from backend.scheduler import _job_maintenance

    SessionLocal = _make_memory_db()
    db = SessionLocal()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    old_35 = now - timedelta(days=35)
    old_95 = now - timedelta(days=95)
    recent = now - timedelta(days=5)

    # AlphaDrop rows
    db.add_all(
        [
            AlphaDrop(fingerprint="a1", title="old-dismissed", status="dismissed", created_at=old_35),
            AlphaDrop(fingerprint="a2", title="old-new-95d", status="new", created_at=old_95),
            AlphaDrop(fingerprint="a3", title="recent-new", status="new", created_at=recent),
            AlphaDrop(fingerprint="a4", title="recent-dismissed", status="dismissed", created_at=recent),
        ]
    )
    # EphemeralJoin rows
    db.add_all(
        [
            EphemeralJoin(account_name="a", chat_id="1", status="left", left_at=old_35, created_at=old_35),
            EphemeralJoin(account_name="a", chat_id="2", status="left", left_at=recent, created_at=recent),
            EphemeralJoin(account_name="a", chat_id="3", status="active", created_at=old_95),
        ]
    )
    # LootItem rows
    db.add_all(
        [
            LootItem(value="old-used", status="used", created_at=old_95, updated_at=old_95),
            LootItem(value="old-expired", status="expired", created_at=old_95, updated_at=old_95),
            LootItem(value="old-unused", status="unused", created_at=old_95, updated_at=old_95),
            LootItem(value="recent-used", status="used", created_at=recent, updated_at=recent),
        ]
    )
    db.commit()

    fake_cfg = MagicMock()
    fake_cfg.get_global_settings.return_value = {"log_retention_days": 7}
    fake_engine = MagicMock()
    fake_engine.connect.return_value.__enter__.return_value = MagicMock()

    with (
        patch("backend.scheduler.get_session_local", return_value=SessionLocal),
        patch("backend.core.database.get_engine", return_value=fake_engine),
        patch("backend.services.config.get_config_service", return_value=fake_cfg),
        patch("backend.services.sign_tasks.get_sign_task_service", return_value=MagicMock()),
        patch("backend.services.workflows.get_workflow_service", return_value=MagicMock(cleanup_old_runs=MagicMock(return_value=0))),
        patch("backend.services.telegram.get_telegram_service", return_value=MagicMock(reap_expired_login_sessions=AsyncMock())),
        patch("backend.core.database.backup_sqlite_database", return_value=None),
    ):
        asyncio.run(_job_maintenance())

    assert {r.fingerprint for r in db.query(AlphaDrop).all()} == {"a3", "a4"}
    assert {r.chat_id for r in db.query(EphemeralJoin).all()} == {"2", "3"}
    assert {r.value for r in db.query(LootItem).all()} == {"old-unused", "recent-used"}
    db.close()


def test_mcp_new_automation_tools_and_scope_enforcement():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    db.add(LootItem(value="CDK-TEST-1", category="code", status="unused"))
    db.add(AlphaDrop(fingerprint="fp-mcp-1", title="MCP Drop", score=9, status="new"))
    db.add(EphemeralJoin(account_name="acct1", chat_id="-10099", status="active"))
    db.commit()
    db.close()

    with patch("backend.core.database.get_session_local", return_value=SessionLocal):
        # 1. Read token sees read tools and NOT write tools
        resp_list, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                granted_scope="read",
            )
        )
        read_names = {t["name"] for t in resp_list["result"]["tools"]}
        for expected in (
            "list_loot_items",
            "list_ephemeral_joins",
            "list_proxy_pool",
            "list_alpha_drops",
            "propose_workflow_heal",
        ):
            assert expected in read_names
        for write_tool in (
            "cleanup_ephemeral_joins",
            "check_proxy_pool",
            "apply_workflow_heal",
            "trigger_daily_catchup",
        ):
            assert write_tool not in read_names

        # 2. Read tool calls succeed
        r_loot, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_loot_items", "arguments": {}}},
                granted_scope="read",
            )
        )
        assert not r_loot["result"].get("isError")
        assert "CDK-TEST-1" in r_loot["result"]["content"][0]["text"]

        r_alpha, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_alpha_drops", "arguments": {"min_score": 8}}},
                granted_scope="read",
            )
        )
        assert not r_alpha["result"].get("isError")
        assert "MCP Drop" in r_alpha["result"]["content"][0]["text"]

        # 3. Read token is strictly rejected on write tools
        r_denied, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "cleanup_ephemeral_joins", "arguments": {}}},
                granted_scope="read",
            )
        )
        assert r_denied["result"].get("isError") is True
        assert "INSUFFICIENT_SCOPE" in r_denied["result"]["content"][0]["text"]

    # 4. Write token can invoke trigger_daily_catchup
    with patch(
        "backend.services.workflow_modules.catchup.run_daily_catchup_sweep",
        new=AsyncMock(return_value={"checked": 2, "triggered": 1}),
    ):
        r_catchup, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "trigger_daily_catchup", "arguments": {}}},
                granted_scope="write",
            )
        )
        assert not r_catchup["result"].get("isError")
        assert '"triggered": 1' in r_catchup["result"]["content"][0]["text"]


def test_save_global_settings_triggers_live_reload():
    from backend.api.routes import config as config_routes
    from backend.core.auth import get_current_user

    app = FastAPI()
    app.include_router(config_routes.router, prefix="/api/config")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="admin")

    fake_cfg = MagicMock()
    fake_cfg.get_global_settings.return_value = {}
    mock_sync_jobs = AsyncMock()
    mock_restart_monitor = AsyncMock()
    fake_monitor = MagicMock(restart_from_tasks=mock_restart_monitor)

    with (
        patch("backend.api.routes.config.get_config_service", return_value=fake_cfg),
        patch("backend.scheduler.sync_jobs", mock_sync_jobs),
        patch("backend.services.keyword_monitor.get_keyword_monitor_service", return_value=fake_monitor),
    ):
        client = TestClient(app)
        resp = client.post(
            "/api/config/settings",
            json={
                "daily_catchup_enabled": True,
                "alpha_radar_enabled": True,
                "alpha_radar_chats": "@alpha_test",
                "proxy_strict_no_direct": True,
            },
        )

    assert resp.status_code == 200
    assert mock_sync_jobs.await_count >= 1
    assert mock_restart_monitor.await_count >= 1
