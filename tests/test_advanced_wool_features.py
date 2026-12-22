"""Comprehensive tests for all 7 advanced automation ("自动化薅羊毛") extensions."""

from __future__ import annotations

import asyncio
import json
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401
from backend.core.auth import get_current_user
from backend.core.database import Base, get_db
from backend.main import app
from backend.models.ephemeral_join import EphemeralJoin
from backend.services.ephemeral_joins import (
    cleanup_due_ephemeral_joins,
    mute_and_archive_chat,
    upsert_ephemeral_join,
)
from backend.services.keyword_monitor import KeywordMonitorService
from backend.services.proxy_pool import (
    ProxyCircuitBreakerError,
    add_proxy_node,
    auto_assign_proxies,
    bulk_import_proxies,
    check_proxy_node,
    mask_proxy_url,
    parse_proxy_line,
    resolve_proxy_for_account,
)
from backend.services.workflow_modules.dry_run import run_workflow_dry_run
from backend.services.workflow_modules.ledger import build_extracted_ledger
from backend.services.workflow_modules.self_heal import (
    _heuristic_heal_steps,
    apply_heal_proposal,
    capture_failure_snapshot,
    generate_heal_proposal,
)
from backend.services.workflows import WorkflowService, normalize_monitor_config, normalize_step
from backend.utils import tg_session


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return engine, SessionLocal


def _fake_user():
    return types.SimpleNamespace(id=1, username="admin", is_admin=True)


def _make_wf_service(tmp_path: Path) -> WorkflowService:
    svc = WorkflowService()
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    svc._workflows_dir = lambda: wf_dir  # type: ignore[method-assign]
    return svc


# ---------------------------------------------------------------------------
# Feature 1: Ephemeral join hygiene (mute/archive/auto-leave)
# ---------------------------------------------------------------------------


def test_ephemeral_joins_api_crud_and_due_cleanup():
    engine, SessionLocal = _make_memory_db()

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        db = SessionLocal()
        try:
            due_row = upsert_ephemeral_join(
                db, account_name="acc1", chat_id="-100111", chat_title="Spam A", keep_days=1, auto_muted=True
            )
            due_row.leave_after_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2)

            gone_row = upsert_ephemeral_join(
                db, account_name="acc1", chat_id="-100222", chat_title="Already Left", keep_days=1
            )
            gone_row.leave_after_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)

            keep_row = upsert_ephemeral_join(
                db, account_name="acc1", chat_id="-100333", chat_title="Keep Me", keep_days=1
            )
            db.commit()
            keep_id = keep_row.id
        finally:
            db.close()

        client = TestClient(app)
        res = client.get("/api/hygiene/joins")
        assert res.status_code == 200
        assert res.json()["summary"]["due"] == 2

        kept = client.post(f"/api/hygiene/joins/{keep_id}/keep")
        assert kept.status_code == 200
        assert kept.json()["status"] == "kept"

        fake_tg = MagicMock()
        fake_tg.is_connected = True

        async def _fake_leave(peer):
            if int(peer) == -100222:
                raise RuntimeError("USER_NOT_PARTICIPANT")
            return True

        fake_tg.leave_chat = AsyncMock(side_effect=_fake_leave)
        with patch("backend.services.ephemeral_joins.get_session_local", return_value=SessionLocal):
            cleanup = asyncio.run(cleanup_due_ephemeral_joins(client_factory=lambda _acc: fake_tg))
        assert cleanup["checked"] == 2
        assert cleanup["left"] == 2
        assert cleanup["failed"] == 0

        db = SessionLocal()
        try:
            left_rows = db.query(EphemeralJoin).filter(EphemeralJoin.status == "left").all()
            assert len(left_rows) == 2
        finally:
            db.close()

        deleted = client.delete(f"/api/hygiene/joins/{keep_id}")
        assert deleted.status_code == 200
        assert client.delete(f"/api/hygiene/joins/{keep_id}").status_code == 404
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_mute_and_archive_chat_graceful_on_minimal_client():
    logs: list[str] = []
    # Minimal mock without invoke/resolve_peer should degrade silently
    muted, archived = asyncio.run(mute_and_archive_chat(object(), -10099, logs.append))
    assert (muted, archived) == (False, False)


# ---------------------------------------------------------------------------
# Feature 2: Multi-account referral matrix (star & ring)
# ---------------------------------------------------------------------------


def test_referral_star_and_ring_modes(tmp_path: Path):
    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(
        json.dumps(
            {
                "accounts": {
                    "accA": {"vars": {"ref_link": "SEED_A"}},
                    "accB": {"vars": {"ref_link": "SEED_B"}},
                    "accC": {"vars": {"ref_link": "SEED_C"}},
                }
            }
        ),
        encoding="utf-8",
    )

    with patch.object(tg_session, "_account_store_path", return_value=acc_file):
        svc = _make_wf_service(tmp_path)
        star_wf = svc.create_workflow(
            name="Star Ref",
            account_names=["accA", "accB", "accC"],
            referral_mode="star",
            referral_var="ref_link",
            account_interval="0",
            steps=[{"type": "wait", "seconds": "0"}],
        )
        received_star: list[tuple[str, str, str]] = []

        async def _fake_exec_star(*, account_name, extra_vars=None, **_kw):
            ev = extra_vars or {}
            received_star.append((account_name, ev.get("referral_code", ""), ev.get("referral_source", "")))
            if account_name == "accA":
                tg_session.update_account_var("accA", "ref_link", "LIVE_MASTER")
            return True, "", 1, ""

        async def _run_wf(wf_id, fake_fn):
            with (
                patch.object(svc, "_resolve_execution_accounts", return_value=["accA", "accB", "accC"]),
                patch.object(svc, "_execute_for_account", side_effect=fake_fn),
                patch("backend.api.routes.events.notify_workflow_event"),
                patch("backend.services.push_notifications.send_system_notification", new=AsyncMock()),
            ):
                await svc.start_workflow_run(wf_id)
                task = svc._active_tasks.get(wf_id)
                if task is not None:
                    await task

        asyncio.run(_run_wf(star_wf["id"], _fake_exec_star))
        assert received_star == [
            ("accA", "", ""),
            ("accB", "LIVE_MASTER", "accA"),
            ("accC", "LIVE_MASTER", "accA"),
        ]

        ring_wf = svc.create_workflow(
            name="Ring Ref",
            account_names=["accA", "accB", "accC"],
            referral_mode="ring",
            referral_var="ref_link",
            account_interval="0",
            steps=[{"type": "wait", "seconds": "0"}],
        )
        received_ring: list[tuple[str, str, str]] = []

        async def _fake_exec_ring(*, account_name, extra_vars=None, **_kw):
            ev = extra_vars or {}
            received_ring.append((account_name, ev.get("referral_code", ""), ev.get("referral_source", "")))
            return True, "", 1, ""

        asyncio.run(_run_wf(ring_wf["id"], _fake_exec_ring))
        assert received_ring == [
            ("accA", "SEED_C", "accC"),
            ("accB", "LIVE_MASTER", "accA"),
            ("accC", "SEED_B", "accB"),
        ]


# ---------------------------------------------------------------------------
# Feature 3: run_workflow child chaining & cycle/deadlock safety
# ---------------------------------------------------------------------------


def test_run_workflow_inline_reuses_client_and_blocks_cycles(tmp_path: Path):
    svc = _make_wf_service(tmp_path)
    child = svc.create_workflow(
        name="Child Redeem",
        steps=[{"id": "c1", "type": "set_var", "var_name": "redeem_ok", "value_template": "{bonus_code}", "persist_to_account": False}],
    )
    parent = svc.create_workflow(
        name="Parent Sign",
        steps=[
            {"id": "p1", "type": "set_var", "var_name": "bonus_code", "value_template": "WIN777", "persist_to_account": False},
            {"id": "p2", "type": "run_workflow", "target_workflow_id": child["id"], "pass_vars": "bonus_code", "wait_completion": True},
        ],
    )

    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.get_me = AsyncMock(return_value=types.SimpleNamespace(id=1))

    logs: list[str] = []
    with patch.object(svc, "_build_client", return_value=fake_client):
        ok, err, _cnt, _ext = asyncio.run(
            svc._execute_for_account(
                account_name="acc_chain",
                workflow=parent,
                steps=parent["steps"],
                log_fn=logs.append,
            )
        )
    assert ok is True, f"err={err} logs={logs}"
    # Parent entered context manager ONCE; child reused client without deadlocking
    assert fake_client.__aenter__.await_count == 1
    assert any("子工作流" in line and "执行完成" in line for line in logs)

    # Self-loop detection in executor
    self_ctx = {
        "account_name": "acc_chain",
        "workflow_id": parent["id"],
        "call_stack": [parent["id"]],
        "trigger_vars": {},
    }
    with pytest.raises(RuntimeError, match="循环调用"):
        asyncio.run(
            svc._execute_step(
                fake_client,
                {"type": "run_workflow", "target_workflow_id": parent["id"], "wait_completion": True},
                self_ctx,
                lambda _m: None,
            )
        )

    # Self-loop detection in dry_run
    report = run_workflow_dry_run(
        workflow_id=parent["id"],
        wf={"name": "Self Loop", "steps": [{"id": "s1", "type": "run_workflow", "target_workflow_id": parent["id"]}]},
        resolved_accounts=["acc_chain"],
        targets=["@bot"],
        has_ai_tools=False,
        render_template=lambda tpl, _v: tpl,
        match_monitor=lambda *_a, **_k: None,
    )
    assert report["ok"] is False
    assert report["steps"][0]["status"] == "error"


# ---------------------------------------------------------------------------
# Feature 4: Yield / ROI ledger health status & zombie bot radar
# ---------------------------------------------------------------------------


def test_ledger_classifies_healthy_stagnant_and_zombie():
    now = datetime.now()
    day = lambda d: (now - timedelta(days=d)).isoformat()

    workflows = [
        {"id": "wf_ok", "name": "Growing Bot", "enabled": True},
        {"id": "wf_flat", "name": "Flat Bot", "enabled": True},
        {"id": "wf_dead", "name": "Dead Bot", "enabled": True},
    ]
    histories = {
        "wf_ok": [
            {"finished_at": day(0), "account_results": [{"account_name": "a1", "status": "success", "extracted": "120"}]},
            {"finished_at": day(1), "account_results": [{"account_name": "a1", "status": "success", "extracted": "100"}]},
        ],
        "wf_flat": [
            {"finished_at": day(i), "account_results": [{"account_name": "a1", "status": "success", "extracted": "50"}]}
            for i in range(5)
        ],
        "wf_dead": [
            {"finished_at": day(i), "account_results": [{"account_name": "a1", "status": "failed", "extracted": ""}]}
            for i in range(3)
        ] + [
            {"finished_at": day(4), "account_results": [{"account_name": "a1", "status": "success", "extracted": "10"}]},
        ],
    }

    rows = build_extracted_ledger(workflows, lambda wid, _lim: histories.get(wid, []))
    by_id = {r["workflow_id"]: r for r in rows}

    assert by_id["wf_ok"]["health_status"] == "healthy"
    assert by_id["wf_ok"]["avg_daily_delta"] == 20.0
    assert by_id["wf_ok"]["success_rate"] == 100.0

    assert by_id["wf_flat"]["health_status"] == "stagnant"
    assert by_id["wf_flat"]["avg_daily_delta"] == 0.0

    assert by_id["wf_dead"]["health_status"] == "zombie"
    assert by_id["wf_dead"]["consecutive_failures"] == 3


# ---------------------------------------------------------------------------
# Feature 5: Monitor race & round_robin dispatch
# ---------------------------------------------------------------------------


def test_monitor_race_and_round_robin_dispatch():
    mon_cfg = normalize_monitor_config(
        {
            "keywords": "drop",
            "dispatch_mode": "race",
            "race_max_accounts": 2,
            "rr_once_per_day": True,
        }
    )
    assert mon_cfg["dispatch_mode"] == "race"
    assert mon_cfg["race_max_accounts"] == 2
    assert mon_cfg["rr_once_per_day"] is True

    svc = KeywordMonitorService()
    wf_id = "wf_race"
    wf = {
        "id": wf_id,
        "enabled": True,
        "monitor_config": {
            "keywords": "drop",
            "match_mode": "contains",
            "listen_chats": "",
            "cooldown_seconds": 0,
            "dedup_window_minutes": 0,
            "ignore_self": False,
            "ignore_bots": False,
            "dispatch_mode": "race",
            "race_max_accounts": 2,
        },
    }
    svc._workflow_rules = [
        {"account_name": "a1", "workflow_id": wf_id, "workflow": wf},
        {"account_name": "a2", "workflow_id": wf_id, "workflow": wf},
        {"account_name": "a3", "workflow_id": wf_id, "workflow": wf},
    ]
    svc._handler_refs = [("a1", MagicMock(), None), ("a2", MagicMock(), None), ("a3", MagicMock(), None)]

    msg = types.SimpleNamespace(
        text="drop CODE1",
        caption=None,
        outgoing=False,
        chat=types.SimpleNamespace(id=-1001, username="grp"),
        from_user=types.SimpleNamespace(is_self=False, is_bot=False),
    )

    called_race: list[str] = []

    async def _fake_trigger(_wid, *, account_name, **_kw):
        called_race.append(account_name)
        if account_name == "a1":
            return {"ok": True}
        await asyncio.sleep(0.5)
        return {"ok": True}

    fake_wf_svc = MagicMock()
    fake_wf_svc.get_workflow.return_value = wf
    fake_wf_svc.execute_monitor_trigger = AsyncMock(side_effect=_fake_trigger)

    with patch("backend.services.workflows.get_workflow_service", return_value=fake_wf_svc):
        asyncio.run(svc._on_workflow_message("a1", svc._handler_refs[0][1], msg))
        # Second account seeing exact same drop within 30s should be deduped
        asyncio.run(svc._on_workflow_message("a2", svc._handler_refs[1][1], msg))

    assert len(called_race) == 2
    assert set(called_race) == {"a1", "a2"}

    # Round-robin once per day
    wf["monitor_config"]["dispatch_mode"] = "round_robin"
    wf["monitor_config"]["rr_once_per_day"] = True
    svc._wf_event_dispatch_cache.clear()
    called_rr: list[str] = []

    async def _fake_rr(_wid, *, account_name, **_kw):
        called_rr.append(account_name)
        return {"ok": True}

    fake_wf_svc.execute_monitor_trigger = AsyncMock(side_effect=_fake_rr)
    with patch("backend.services.workflows.get_workflow_service", return_value=fake_wf_svc):
        for i in range(4):
            m = types.SimpleNamespace(
                text=f"drop UNIQUE_{i}",
                caption=None,
                outgoing=False,
                chat=types.SimpleNamespace(id=-1001, username="grp"),
                from_user=types.SimpleNamespace(is_self=False, is_bot=False),
            )
            asyncio.run(svc._on_workflow_message("a1", svc._handler_refs[0][1], m))

    assert len(called_rr) == 3
    assert set(called_rr) == {"a1", "a2", "a3"}


# ---------------------------------------------------------------------------
# Feature 6: Proxy Pool, health check, failover & strict no-direct breaker
# ---------------------------------------------------------------------------


def test_proxy_pool_import_check_failover_and_circuit_breaker(tmp_path: Path):
    engine, SessionLocal = _make_memory_db()
    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(
        json.dumps({"accounts": {"acc1": {}, "acc2": {}}}),
        encoding="utf-8",
    )

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        assert parse_proxy_line("1.2.3.4:8080:user:secret") == ("http", "http://user:secret@1.2.3.4:8080")
        assert "***" in mask_proxy_url("socks5://alice:s3cr3t@9.9.9.9:1080")

        with (
            patch.object(tg_session, "_account_store_path", return_value=acc_file),
            patch("backend.services.proxy_pool.get_session_local", return_value=SessionLocal),
        ):
            db = SessionLocal()
            try:
                imp = bulk_import_proxies(db, "socks5://u:p1@1.1.1.1:1080\n2.2.2.2:8080:u:p2\n")
                assert imp["added"] == 2
                n1 = add_proxy_node(db, url="socks5://u:p1@1.1.1.1:1080")
                n2 = add_proxy_node(db, url="http://u:p2@2.2.2.2:8080")

                # Mark n1 dead and n2 healthy
                asyncio.run(check_proxy_node(db, n1.id, probe_fn=AsyncMock(return_value=(False, 50, "", "timeout"))))
                asyncio.run(check_proxy_node(db, n2.id, probe_fn=AsyncMock(return_value=(True, 35, "2.2.2.2", ""))))

                # Bind acc1 to dead proxy -> auto failover picks n2
                tg_session.set_account_profile("acc1", proxy="socks5://u:p1@1.1.1.1:1080")
                resolved = resolve_proxy_for_account(
                    "acc1",
                    settings={"proxy_strict_no_direct": True, "proxy_auto_failover": True},
                )
                assert resolved == "http://u:p2@2.2.2.2:8080"

                # Mark n2 dead too -> strict no-direct raises ProxyCircuitBreakerError
                asyncio.run(check_proxy_node(db, n2.id, probe_fn=AsyncMock(return_value=(False, 50, "", "refused"))))
                with pytest.raises(ProxyCircuitBreakerError):
                    resolve_proxy_for_account(
                        "acc1",
                        settings={"proxy_strict_no_direct": True, "proxy_auto_failover": True},
                    )

                # Reset n2 healthy and verify auto_assign balances across accounts
                asyncio.run(check_proxy_node(db, n2.id, probe_fn=AsyncMock(return_value=(True, 20, "2.2.2.2", ""))))
                assigned = auto_assign_proxies(db, account_names=["acc1", "acc2"])
                assert assigned["assigned_count"] == 2
            finally:
                db.close()

            client = TestClient(app)
            lst = client.get("/api/proxies")
            assert lst.status_code == 200
            assert lst.json()["summary"]["total"] == 2
            assert all("p1" not in it["masked_url"] and "p2" not in it["masked_url"] for it in lst.json()["items"])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ---------------------------------------------------------------------------
# Feature 7: Bot change failure snapshot & AI/heuristic self-heal
# ---------------------------------------------------------------------------


def test_self_heal_snapshot_heuristic_ai_and_apply(tmp_path: Path):
    svc = _make_wf_service(tmp_path)
    wf = svc.create_workflow(
        name="Drift Bot",
        steps=[{"id": "s_btn", "type": "click_button", "button_text": "签到"}],
    )

    fake_btn = types.SimpleNamespace(text="每日打卡领取", web_app=None)
    fake_msg = types.SimpleNamespace(
        text="点击下方按钮完成今日任务",
        caption=None,
        from_user=types.SimpleNamespace(is_self=False),
        reply_markup=types.SimpleNamespace(inline_keyboard=[[fake_btn]], keyboard=None),
    )
    ctx = {"account_name": "acc1", "current_chat_id": -10077, "trigger_vars": {"target": "@drift_bot"}}
    with patch.object(svc, "_fetch_recent_messages", new=AsyncMock(return_value=[fake_msg])):
        snap = asyncio.run(
            capture_failure_snapshot(svc, MagicMock(), ctx, error_msg="button not found", failed_step_id="s_btn")
        )
    assert snap is not None
    assert snap["messages"][0]["buttons"][0]["text"] == "每日打卡领取"

    healed_steps, summary = _heuristic_heal_steps(wf, snap)
    assert "每日打卡领取" in healed_steps[0]["button_text"]
    assert summary

    svc.save_failure_snapshot(wf["id"], snap)
    proposal = asyncio.run(generate_heal_proposal(svc, wf["id"]))
    assert proposal["mode"] == "heuristic"
    assert len(proposal["changes"]) == 1

    # Mock AI self-heal path
    fake_ai = MagicMock()
    ai_reply = json.dumps(
        {
            "summary": "AI 将按钮文案改为每日打卡领取",
            "steps": [{"id": "s_btn", "type": "click_button", "button_text": "每日打卡领取", "enabled": True}],
        },
        ensure_ascii=False,
    )
    fake_ai.get_reply = AsyncMock(return_value=ai_reply)
    with patch.object(svc, "_get_ai_tools", return_value=fake_ai):
        ai_prop = asyncio.run(generate_heal_proposal(svc, wf["id"]))
    assert ai_prop["mode"] == "ai"
    assert ai_prop["proposed_steps"][0]["button_text"] == "每日打卡领取"

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        with patch("backend.api.routes.workflows.get_workflow_service", return_value=svc):
            client = TestClient(app)
            p_res = client.post(f"/api/workflows/{wf['id']}/heal/propose")
            assert p_res.status_code == 200
            a_res = client.post(
                f"/api/workflows/{wf['id']}/heal/apply",
                json={"steps": ai_prop["proposed_steps"]},
            )
            assert a_res.status_code == 200
            assert a_res.json()["steps"][0]["button_text"] == "每日打卡领取"
            assert svc.get_workflow(wf["id"]).get("last_failure_snapshot") is None
    finally:
        app.dependency_overrides.clear()

    # Also verify direct apply_heal_proposal helper resets failures
    svc._record_circuit_breaker_outcome(wf["id"], succeeded=False)
    apply_heal_proposal(svc, wf["id"], ai_prop["proposed_steps"])
    assert svc.get_workflow(wf["id"])["consecutive_failures"] == 0
    assert normalize_step({"type": "run_workflow", "target_workflow_id": "wf_x"})["wait_completion"] is True
