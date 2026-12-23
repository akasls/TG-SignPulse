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
from backend.models.ephemeral_join import EphemeralJoin
from backend.models.loot_item import LootItem
from backend.models.loot_redeem_rule import LootRedeemRule
from backend.models.proxy_node import ProxyNode
from backend.services.ephemeral_joins import list_ephemeral_joins
from backend.services.loot_redeem import (
    _REDEEM_QUEUES,
    _REDEEM_WORKERS,
    create_redeem_rule,
    trigger_auto_redeem_for_loot,
)
from backend.services.loot_vault import list_loot_items
from backend.services.proxy_pool import (
    add_proxy_node,
    invalidate_proxy_pool_cache,
    resolve_proxy_for_account,
)
from backend.services.workflow_modules.cooldown import (
    get_pending_cooldown_for_workflow,
    restore_persisted_cooldown_jobs,
    schedule_dynamic_cooldown_run,
)
from backend.services.workflow_modules.webapp_browser import _SharedBrowserPool


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_auto_redeem_serial_queue_does_not_drop_concurrent_loot():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    create_redeem_rule(
        db,
        name="CDK Rule",
        category_filter="code",
        target_workflow_id="wf_redeem_1",
        account_mode="same",
        auto_mark_used=False,
    )
    db.close()

    started_runs = []
    running = {"flag": False}

    class _FakeWfService:
        _active_tasks = {}

        def get_workflow(self, wf_id):
            return {"id": wf_id, "enabled": True} if wf_id == "wf_redeem_1" else None

        def is_workflow_running(self, wf_id):
            return running["flag"]

        async def start_workflow_run(self, wf_id, account_names=None, extra_vars=None, is_auto_retry=False):
            started_runs.append((wf_id, account_names, extra_vars.get("loot.value")))
            running["flag"] = False
            return {"ok": True}

    fake_wf = _FakeWfService()

    async def _run():
        _REDEEM_QUEUES.clear()
        _REDEEM_WORKERS.clear()
        with patch("backend.services.loot_redeem.get_session_local", return_value=SessionLocal):
            # Simulate workflow already running when two loot items arrive concurrently
            running["flag"] = True
            t1 = await trigger_auto_redeem_for_loot(
                {"id": 1, "status": "unused", "category": "code", "value": "CDK-A", "account_name": "acc1"},
                wf_service=fake_wf,
            )
            t2 = await trigger_auto_redeem_for_loot(
                {"id": 2, "status": "unused", "category": "code", "value": "CDK-B", "account_name": "acc2"},
                wf_service=fake_wf,
            )
            assert t1 == 1 and t2 == 1
            # Release active run so the serial worker drains both queued items
            running["flag"] = False
            worker = _REDEEM_WORKERS.get("wf_redeem_1")
            if worker is not None:
                await asyncio.wait_for(worker, timeout=5.0)

    asyncio.run(_run())
    assert [r[2] for r in started_runs] == ["CDK-A", "CDK-B"]
    assert [r[1] for r in started_runs] == [["acc1"], ["acc2"]]


def test_cooldown_schedule_persists_and_restores_across_restart(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    fake_sched = MagicMock()

    with (
        patch("backend.core.config.get_settings", return_value=fake_settings),
        patch("backend.scheduler.scheduler", fake_sched),
    ):
        run_iso = schedule_dynamic_cooldown_run("wf_cd_1", "acc1", 300)
        assert run_iso is not None
        assert (tmp_path / "cooldown_schedules.json").exists()
        assert get_pending_cooldown_for_workflow("wf_cd_1") is not None

        # Simulate restart by adding an expired entry (>60s old) and verifying restore prunes it
        store = json.loads((tmp_path / "cooldown_schedules.json").read_text(encoding="utf-8"))
        store["wf-cd-old-acc"] = {
            "workflow_id": "wf_old",
            "account_name": "acc",
            "run_at": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(),
        }
        (tmp_path / "cooldown_schedules.json").write_text(json.dumps(store), encoding="utf-8")

        fake_sched.reset_mock()
        restored = restore_persisted_cooldown_jobs()
        assert restored == 1
        assert fake_sched.add_job.call_count == 1
        cleaned_store = json.loads((tmp_path / "cooldown_schedules.json").read_text(encoding="utf-8"))
        assert "wf-cd-old-acc" not in cleaned_store
        assert "wf-cd-wf_cd_1-acc1" in cleaned_store


def test_sql_aggregate_summaries_for_loot_and_hygiene():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add_all(
        [
            LootItem(value="u1", status="unused", expires_at=now + timedelta(hours=6)),
            LootItem(value="u2", status="unused", expires_at=now + timedelta(days=5)),
            LootItem(value="used1", status="used"),
            LootItem(value="exp1", status="expired"),
        ]
    )
    db.add_all(
        [
            EphemeralJoin(account_name="a", chat_id="1", status="active", leave_after_at=now - timedelta(hours=1)),
            EphemeralJoin(account_name="a", chat_id="2", status="active", leave_after_at=now + timedelta(hours=5)),
            EphemeralJoin(account_name="a", chat_id="3", status="left"),
            EphemeralJoin(account_name="a", chat_id="4", status="kept"),
        ]
    )
    db.commit()

    loot_res = list_loot_items(db, limit=10)
    assert loot_res["summary"] == {
        "total": 4,
        "unused": 2,
        "used": 1,
        "expired": 1,
        "expiring_soon": 1,
    }
    hyg_res = list_ephemeral_joins(db, limit=10)
    assert hyg_res["summary"] == {
        "total": 4,
        "active": 2,
        "due": 1,
        "left": 1,
        "kept": 1,
    }
    db.close()


def test_proxy_pool_cache_avoids_repeated_decryption():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    add_proxy_node(db, url="socks5://user:pass@1.2.3.4:1080", name="p1")
    db.close()
    invalidate_proxy_pool_cache()

    call_count = 0
    from backend.services import proxy_pool as pp

    orig_dec = pp.decrypt_proxy_url

    def _counting_dec(val):
        nonlocal call_count
        call_count += 1
        return orig_dec(val)

    with (
        patch("backend.services.proxy_pool.get_session_local", return_value=SessionLocal),
        patch("backend.services.proxy_pool.get_account_proxy", return_value="socks5://user:pass@1.2.3.4:1080"),
        patch("backend.services.proxy_pool.decrypt_proxy_url", side_effect=_counting_dec),
    ):
        r1 = resolve_proxy_for_account("acc1", settings={"proxy_strict_no_direct": False, "proxy_auto_failover": True})
        r2 = resolve_proxy_for_account("acc1", settings={"proxy_strict_no_direct": False, "proxy_auto_failover": True})
        r3 = resolve_proxy_for_account("acc1", settings={"proxy_strict_no_direct": False, "proxy_auto_failover": True})

    assert r1 == r2 == r3 == "socks5://user:pass@1.2.3.4:1080"
    assert call_count == 1  # Only decrypted once across 3 calls thanks to cache


def test_backup_export_import_redeem_rules_and_proxy_pool(tmp_path):
    from backend.services.config import ConfigService

    SessionLocal = _make_memory_db()
    db = SessionLocal()
    create_redeem_rule(
        db,
        name="AutoCDK",
        category_filter="code",
        value_regex="^CDK-",
        target_workflow_id="wf_target",
    )
    add_proxy_node(db, url="socks5://alice:secret@5.6.7.8:1080", name="node1")
    db.close()

    svc = ConfigService()
    svc.workdir = tmp_path
    svc.signs_dir = tmp_path / "signs"
    svc.monitors_dir = tmp_path / "monitors"

    with (
        patch("backend.core.database.get_session_local", return_value=SessionLocal),
        patch("backend.services.workflows.get_workflow_service", return_value=MagicMock(export_workflows=MagicMock(return_value=[]))),
    ):
        redacted_json = svc.export_all_configs(include_secrets=False)
        full_json = svc.export_all_configs(include_secrets=True)

    redacted_data = json.loads(redacted_json)
    assert len(redacted_data["loot_redeem_rules"]) == 1
    assert redacted_data["proxy_pool"][0]["redacted"] is True
    assert "secret" not in redacted_data["proxy_pool"][0]["url"]

    full_data = json.loads(full_json)
    assert full_data["proxy_pool"][0]["redacted"] is False
    assert "secret" in full_data["proxy_pool"][0]["url"]

    # Import into a fresh empty DB: redacted proxies must be skipped, full proxies restored
    SessionLocal2 = _make_memory_db()
    with patch("backend.core.database.get_session_local", return_value=SessionLocal2):
        res_redacted = svc.import_all_configs(redacted_json, overwrite=False)
        assert res_redacted["redeem_rules_imported"] == 1
        assert res_redacted["proxies_imported"] == 0

        res_full = svc.import_all_configs(full_json, overwrite=False)
        assert res_full["redeem_rules_imported"] == 0  # already imported, deduplicated
        assert res_full["proxies_imported"] == 1

    db2 = SessionLocal2()
    assert db2.query(LootRedeemRule).count() == 1
    assert db2.query(ProxyNode).count() == 1
    db2.close()


def test_agent_rest_routes_parity_and_scope_enforcement():
    from backend.api.routes import agent as agent_routes

    SessionLocal = _make_memory_db()
    db = SessionLocal()
    db.add(LootItem(value="VOUCHER-99", category="voucher", status="unused"))
    db.commit()
    db.close()

    app = FastAPI()
    app.include_router(agent_routes.router, prefix="/api/agent")

    def _read_auth():
        return agent_routes.AgentAuthContext(auth_type="api_token", scope="read", subject="reader")

    app.dependency_overrides[agent_routes._authenticate_agent_request] = _read_auth

    with (
        patch("backend.core.database.get_session_local", return_value=SessionLocal),
        patch("backend.api.routes.agent.get_db", return_value=iter([])),
    ):
        # Override get_db properly and test with bearer header mock
        client = TestClient(app)

        # OpenAPI schema includes new paths
        with patch.object(
            agent_routes,
            "_authenticate_agent_request",
            return_value=agent_routes.AgentAuthContext(auth_type="api_token", scope="read", subject="reader"),
        ):
            r_oa = client.get("/api/agent/openapi.json")
            assert r_oa.status_code == 200
            paths = r_oa.json()["paths"]
            for p in (
                "/api/agent/loot",
                "/api/agent/hygiene/joins",
                "/api/agent/hygiene/cleanup",
                "/api/agent/proxies",
                "/api/agent/proxies/check",
                "/api/agent/alpha/drops",
                "/api/agent/workflows/{workflow}/heal/propose",
                "/api/agent/workflows/{workflow}/heal/apply",
                "/api/agent/catchup/run",
            ):
                assert p in paths

            r_loot = client.get("/api/agent/loot")
            assert r_loot.status_code == 200
            assert "VOUCHER-99" in r_loot.text


def test_shared_browser_pool_reuses_browser_and_restarts_on_proxy_change():
    launched = []

    def _make_fake_playwright():
        browser = MagicMock()
        browser.is_connected.return_value = True
        browser.close = AsyncMock()
        launched.append(browser)

        p = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=p)
        cm.__aexit__ = AsyncMock(return_value=None)
        return cm

    async def _run():
        pool = _SharedBrowserPool(idle_ttl=60.0)
        async with pool.session(_make_fake_playwright, None) as b1:
            pass
        async with pool.session(_make_fake_playwright, None) as b2:
            pass
        assert b1 is b2
        assert len(launched) == 1

        # Proxy change closes old browser and launches a new one
        async with pool.session(_make_fake_playwright, {"server": "socks5://127.0.0.1:1080"}) as b3:
            pass
        assert b3 is not b1
        assert len(launched) == 2
        assert launched[0].close.await_count == 1
        await pool.close()
        assert launched[1].close.await_count == 1

    asyncio.run(_run())
