from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.api.routes.agent import _build_agent_openapi_schema
from backend.api.routes.workflows import router as workflows_router
from backend.core.auth import get_current_user
from backend.core.database import Base, ensure_schema_migrations
from backend.services.agent_ops import (
    op_batch_unquarantine_accounts,
    op_batch_update_account_tags,
    op_list_accounts,
    op_trigger_account_warmup,
)
from backend.services.mcp_server import handle_mcp_jsonrpc
from backend.services.workflow_modules import cooldown as cooldown_mod
from backend.services.workflow_modules.templates import get_builtin_templates
from backend.services.workflows import WorkflowService
from backend.utils import tg_session


def test_from_template_instantiates_all_builtin_templates_and_preserves_wave_fields(tmp_path):
    app = FastAPI()
    app.include_router(workflows_router, prefix="/api/workflows")
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id=1, username="admin")
    client = TestClient(app)

    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    wf_svc = WorkflowService()

    with (
        patch("backend.services.workflows.get_settings", return_value=fake_settings),
        patch("backend.api.routes.workflows.get_workflow_service", return_value=wf_svc),
        patch("backend.api.routes.workflows._sync_all_runtime", new=AsyncMock()),
    ):
        for tpl in get_builtin_templates():
            res = client.post(
                f"/api/workflows/from-template/{tpl['id']}",
                json={"enabled": False},
            )
            assert res.status_code == 201, f"Template {tpl['id']} failed: {res.text}"

        # Verify Wave 1-7 advanced fields survived instantiation
        res_snipe = client.post(
            "/api/workflows/from-template/precision_snipe_claim",
            json={"name": "SnipeTest", "target_bot": "@SnipeBot", "enabled": False},
        )
        assert res_snipe.status_code == 201
        snipe_data = res_snipe.json()
        assert snipe_data["snipe_enabled"] is True
        assert snipe_data["snipe_time"] == "00:00:00"
        assert snipe_data["auto_reschedule_cooldown"] is True

        res_ref = client.post(
            "/api/workflows/from-template/star_referral_checkin",
            json={"name": "StarTest", "target_bot": "@RefBot", "enabled": False},
        )
        assert res_ref.status_code == 201
        ref_data = res_ref.json()
        assert ref_data["referral_mode"] == "star"
        assert ref_data["referral_var"] == "ref_link"
        assert ref_data["shuffle_accounts"] is True


def test_account_store_mtime_cache_avoids_redundant_json_loads(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_session_dir.return_value = tmp_path
    tg_session.invalidate_account_store_cache()

    with patch("backend.utils.tg_session.get_settings", return_value=fake_settings):
        tg_session.set_account_profile("acc1", remark="r1", tags=["vip"])
        tg_session.set_account_profile("acc2", remark="r2", tags=["farm"])

        real_loads = json.loads
        load_calls = 0

        def counting_loads(*args, **kwargs):
            nonlocal load_calls
            load_calls += 1
            return real_loads(*args, **kwargs)

        with patch("backend.utils.tg_session.json.loads", side_effect=counting_loads):
            # First read populates cache; subsequent reads should reuse cache
            for _ in range(10):
                assert tg_session.get_account_profile("acc1")["remark"] == "r1"
                assert tg_session.get_account_profile("acc2")["tags"] == ["farm"]
                assert len(tg_session.list_account_names()) == 2
            assert load_calls == 1

            # Mutation invalidates cache so fresh write is immediately visible
            tg_session.set_account_profile("acc1", remark="r1_updated")
            assert tg_session.get_account_profile("acc1")["remark"] == "r1_updated"


def test_list_workflows_batches_cooldown_lookup_once(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    future_iso = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()

    with (
        patch("backend.services.workflows.get_settings", return_value=fake_settings),
        patch("backend.core.config.get_settings", return_value=fake_settings),
    ):
        svc = WorkflowService()
        w1 = svc.create_workflow(name="W1", target_bot="@Bot1", steps=[{"type": "send_message", "text": "/sign"}])
        w2 = svc.create_workflow(name="W2", target_bot="@Bot2", steps=[{"type": "send_message", "text": "/sign"}])
        w3 = svc.create_workflow(name="W3", target_bot="@Bot3", steps=[{"type": "send_message", "text": "/sign"}])

        cooldown_mod._record_cooldown_entry("job1", w2["id"], "acc1", future_iso)

        call_count = 0
        real_batch = cooldown_mod.get_all_pending_cooldowns

        def spy_batch():
            nonlocal call_count
            call_count += 1
            return real_batch()

        with patch("backend.services.workflow_modules.cooldown.get_all_pending_cooldowns", side_effect=spy_batch):
            items = svc.list_workflows()
            assert call_count == 1
            by_id = {it["id"]: it for it in items}
            assert by_id[w1["id"]]["next_cooldown_at"] is None
            assert by_id[w2["id"]]["next_cooldown_at"] == future_iso
            assert by_id[w3["id"]]["next_cooldown_at"] is None


def test_database_migrations_create_new_performance_indexes(tmp_path):
    db_file = tmp_path / "idx_test.sqlite3"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)

    with engine.connect() as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='index'")
            ).fetchall()
        }
    engine.dispose()
    assert "ix_alpha_drops_created_at" in indexes
    assert "ix_ephemeral_joins_created_at" in indexes
    assert "ix_alpha_drops_status_score" in indexes
    assert "ix_ephemeral_joins_status_leave" in indexes
    assert "ix_proxy_nodes_enabled_status" in indexes


def test_agent_ops_and_mcp_wave6_8_parity(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_session_dir.return_value = tmp_path
    tg_session.invalidate_account_store_cache()

    fake_tg = MagicMock()
    fake_tg.list_accounts.side_effect = lambda force_refresh=False: [
        {
            "name": "acc_q",
            "remark": "r",
            "tags": tg_session.get_account_profile("acc_q").get("tags", []),
            "status": "connected",
            "is_quarantined": tg_session.is_account_quarantined("acc_q")[0],
            "quarantined_until": tg_session.is_account_quarantined("acc_q")[2],
            "quarantine_reason": tg_session.is_account_quarantined("acc_q")[1],
            "consecutive_failures": tg_session.get_account_profile("acc_q").get("consecutive_failures", 0),
        }
    ]
    fake_wf = MagicMock()
    fake_wf.list_workflows.return_value = []

    with (
        patch("backend.utils.tg_session.get_settings", return_value=fake_settings),
        patch("backend.services.telegram.get_telegram_service", return_value=fake_tg),
        patch("backend.services.agent_ops.get_workflow_service", return_value=fake_wf),
    ):
        tg_session.record_account_run_outcome("acc_q", ok=False, error="FLOOD", threshold=1, cooldown_hours=12)
        accs = op_list_accounts()
        assert accs[0]["is_quarantined"] is True
        assert accs[0]["consecutive_failures"] == 1

        # Batch tags via op & MCP
        tag_res = op_batch_update_account_tags(["acc_q"], ["vip", "farm"], mode="add")
        assert tag_res == {"ok": True, "updated": 1}
        assert tg_session.get_account_profile("acc_q")["tags"] == ["vip", "farm"]

        # Unquarantine via MCP write tool
        rpc_unq, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "unquarantine_accounts", "arguments": {}},
                },
                granted_scope="write",
                actor="tester",
            )
        )
        unq_payload = json.loads(rpc_unq["result"]["content"][0]["text"])
        assert unq_payload["released"] == 1
        assert unq_payload["accounts"] == ["acc_q"]
        assert tg_session.is_account_quarantined("acc_q")[0] is False

        # Read-only scope cannot call write tools
        rpc_denied, _ = asyncio.run(
            handle_mcp_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "trigger_account_warmup", "arguments": {}},
                },
                granted_scope="read",
                actor="reader",
            )
        )
        assert rpc_denied["result"]["isError"] is True

        # Warmup via op & MCP
        with patch(
            "backend.services.warmup.run_account_warmup_sweep",
            new=AsyncMock(return_value={"checked": 1, "warmed": 1, "skipped": 0, "failed": 0}),
        ):
            warm = asyncio.run(op_trigger_account_warmup())
            assert warm["warmed"] == 1

    # OpenAPI schema parity
    schema = _build_agent_openapi_schema("http://localhost:8000")
    assert "/api/agent/accounts/unquarantine" in schema["paths"]
    assert "/api/agent/accounts/batch-tags" in schema["paths"]
    assert "/api/agent/warmup/run" in schema["paths"]
    assert op_batch_unquarantine_accounts is not None
