"""Comprehensive tests for the 6 personal automation feature extensions."""

from __future__ import annotations

import asyncio
import base64
import json
import types
import zlib
from collections import deque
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
from backend.models.loot_item import LootItem
from backend.services.keyword_monitor import KeywordMonitorService
from backend.services.loot_vault import (
    add_loot_item,
    check_and_notify_expiring_loot,
    export_loot_csv,
    list_loot_items,
)
from backend.services.workflow_modules.catchup import (
    find_missed_scheduled_workflows,
    run_daily_catchup_sweep,
)
from backend.services.workflow_modules.dry_run import run_workflow_dry_run
from backend.services.workflow_modules.recipes import (
    RECIPE_PREFIX,
    decode_workflow_recipe,
    encode_workflow_recipe,
)
from backend.services.workflow_modules.webapp_browser import _run_webapp_actions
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


# ---------------------------------------------------------------------------
# Feature 1: Monitor cross-chat deduplication & trigger-message button click
# ---------------------------------------------------------------------------


def test_monitor_config_normalizes_dedup_fields():
    mon = normalize_monitor_config(
        {
            "keywords": "code: (\\w+)",
            "match_mode": "regex",
            "dedup_window_minutes": 99999,
            "dedup_regex": r"code:\s*(\w+)",
        }
    )
    assert mon["dedup_window_minutes"] == 10080
    assert mon["dedup_regex"] == r"code:\s*(\w+)"

    step = normalize_step(
        {
            "type": "click_button",
            "button_text": "Claim, Grab",
            "click_trigger_message": True,
        }
    )
    assert step["click_trigger_message"] is True


def _make_wf_service(tmp_path: Path) -> WorkflowService:
    svc = WorkflowService()
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    svc._workflows_dir = lambda: wf_dir  # type: ignore[method-assign]
    return svc


def test_monitor_cross_chat_dedup_with_low_monotonic_uptime():
    svc = KeywordMonitorService()
    wf_id = "wf_dedup_test"
    wf = {
        "id": wf_id,
        "enabled": True,
        "monitor_config": {
            "keywords": r"code:\s*([A-Z0-9]+)",
            "match_mode": "regex",
            "listen_chats": "",
            "cooldown_seconds": 0,
            "dedup_window_minutes": 10,
            "dedup_regex": r"code:\s*([A-Z0-9]+)",
            "ignore_self": False,
            "ignore_bots": False,
        },
    }
    svc._workflow_rules = [{"account_name": "acc1", "workflow_id": wf_id, "workflow": wf}]

    fake_wf_service = MagicMock()
    fake_wf_service.get_workflow.return_value = wf
    fake_wf_service.execute_monitor_trigger = AsyncMock()

    def _make_msg(chat_id: int, text: str):
        return types.SimpleNamespace(
            text=text,
            caption=None,
            outgoing=False,
            chat=types.SimpleNamespace(id=chat_id, username=f"group_{abs(chat_id)}"),
            from_user=types.SimpleNamespace(is_self=False, is_bot=False),
        )

    # Simulate low system uptime (< 60s) without exhausting asyncio ProactorEventLoop's own time.monotonic calls
    fake_now = [5.0]
    with (
        patch("backend.services.workflows.get_workflow_service", return_value=fake_wf_service),
        patch("backend.services.keyword_monitor.time.monotonic", side_effect=lambda: fake_now[0]),
    ):
        asyncio.run(svc._on_workflow_message("acc1", MagicMock(), _make_msg(-1001, "drop code: ABCD12")))
        fake_now[0] = 20.0
        asyncio.run(svc._on_workflow_message("acc1", MagicMock(), _make_msg(-1002, "repost code: ABCD12")))
        fake_now[0] = 45.0
        asyncio.run(svc._on_workflow_message("acc1", MagicMock(), _make_msg(-1003, "new code: ZZZZ99")))

    assert fake_wf_service.execute_monitor_trigger.await_count == 2


def test_click_button_clicks_trigger_message_inline_button_directly(tmp_path: Path):
    executor = _make_wf_service(tmp_path)
    trigger_btn = types.SimpleNamespace(text="立即领取", callback_data=b"claim:123", web_app=None)
    trigger_msg = types.SimpleNamespace(
        id=77,
        chat=types.SimpleNamespace(id=-100999),
        reply_markup=types.SimpleNamespace(inline_keyboard=[[trigger_btn]], keyboard=None),
        click=AsyncMock(),
    )
    client = MagicMock()
    client.request_callback_answer = AsyncMock(return_value=types.SimpleNamespace(message="claimed"))
    ctx = {
        "current_chat_id": -100111,
        "trigger_message": trigger_msg,
        "trigger_vars": {},
    }
    step = {
        "type": "click_button",
        "button_text": "Claim, 立即领取",
        "click_trigger_message": True,
        "wait_timeout": 1,
    }
    logs: list[str] = []
    with patch.object(executor, "_click_inline_callback", new=AsyncMock(return_value=True)) as mock_cb:
        asyncio.run(executor._execute_step(client, step, ctx, logs.append))

    mock_cb.assert_awaited_once()
    assert any("已直点触发消息按钮" in line for line in logs)


# ---------------------------------------------------------------------------
# Feature 2: Loot / Voucher Vault CRUD, dedup, CSV neutralization, expiry
# ---------------------------------------------------------------------------


def test_loot_vault_api_crud_dedup_csv_and_expiry():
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
        # 1. Service-level 24h dedup
        db = SessionLocal()
        try:
            a1 = add_loot_item(
                db, value="CODE-XYZ-1", category="code", workflow_id="wf_1", account_name="acc1"
            )
            a2 = add_loot_item(
                db, value="CODE-XYZ-1", category="code", workflow_id="wf_1", account_name="acc1"
            )
            db.commit()
            assert a1.id == a2.id
        finally:
            db.close()

        # 2. CSV formula injection neutralization
        csv_text = export_loot_csv(
            [{"id": 1, "category": "code", "status": "unused", "value": "=CMD|'/c calc'!A0"}]
        )
        assert "'=CMD|" in csv_text

        # 3. REST API CRUD
        client = TestClient(app)
        resp = client.post(
            "/api/loot",
            json={
                "value": "+EVIL-CODE",
                "category": "voucher",
                "account_name": "acc2",
                "note": "daily bonus",
                "expire_days": 1,
            },
        )
        assert resp.status_code == 201, resp.text
        created = resp.json()
        item_id = created["id"]
        assert created["status"] == "unused"

        listing = client.get("/api/loot?status=unused&category=voucher")
        assert listing.status_code == 200
        data = listing.json()
        assert data["summary"]["total"] == 2
        assert any(it["id"] == item_id for it in data["items"])

        csv_resp = client.get("/api/loot/export.csv")
        assert csv_resp.status_code == 200
        assert "'+EVIL-CODE" in csv_resp.text

        patched = client.patch(f"/api/loot/{item_id}", json={"status": "used", "note": "redeemed"})
        assert patched.status_code == 200
        assert patched.json()["status"] == "used"
        assert patched.json()["note"] == "redeemed"

        deleted = client.delete(f"/api/loot/{item_id}")
        assert deleted.status_code == 200
        assert client.delete(f"/api/loot/{item_id}").status_code == 404

        # 4. Expiring reminder idempotency + skips stamping on send failure
        db = SessionLocal()
        try:
            soon = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=3)
            exp_item = add_loot_item(
                db, value="EXPIRING-SOON", category="reward", expires_at=soon, dedup_hours=0
            )
            db.commit()
            exp_id = exp_item.id
        finally:
            db.close()

        with (
            patch("backend.services.loot_vault.get_session_local", return_value=SessionLocal),
            patch(
                "backend.services.push_notifications.send_system_notification",
                new=AsyncMock(side_effect=RuntimeError("no channel configured")),
            ),
        ):
            assert asyncio.run(check_and_notify_expiring_loot(within_hours=24)) == 0

        db = SessionLocal()
        try:
            assert db.query(LootItem).filter(LootItem.id == exp_id).first().reminded_at is None
        finally:
            db.close()

        with (
            patch("backend.services.loot_vault.get_session_local", return_value=SessionLocal),
            patch(
                "backend.services.push_notifications.send_system_notification",
                new=AsyncMock(return_value=True),
            ) as mock_notify,
        ):
            assert asyncio.run(check_and_notify_expiring_loot(within_hours=24)) == 1
            assert asyncio.run(check_and_notify_expiring_loot(within_hours=24)) == 0
            assert mock_notify.await_count == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_check_result_save_to_vault_records_loot(tmp_path: Path):
    engine, SessionLocal = _make_memory_db()
    try:
        executor = _make_wf_service(tmp_path)
        msg = types.SimpleNamespace(
            id=1,
            text="恭喜获得兑换码: GIFT-9999",
            caption=None,
            from_user=types.SimpleNamespace(is_self=False),
        )
        client = MagicMock()
        ctx = {
            "workflow_id": "wf_vault",
            "workflow_name": "Vault Flow",
            "account_name": "acc_v",
            "current_chat_id": -100,
            "trigger_vars": {"target": "@bonus_bot"},
        }
        step = {
            "type": "check_result",
            "target": "@bonus_bot",
            "success_keywords": "兑换码",
            "extract_regex": r"兑换码:\s*([A-Z0-9-]+)",
            "save_to_vault": True,
            "vault_category": "code",
            "vault_expire_days": 7,
            "timeout": 2,
        }
        logs: list[str] = []
        with (
            patch("backend.services.loot_vault.get_session_local", return_value=SessionLocal),
            patch.object(executor, "_resolve_step_chat", new=AsyncMock(return_value=(-100, "@bonus_bot"))),
            patch.object(executor, "_fetch_recent_messages", new=AsyncMock(return_value=[msg])),
        ):
            asyncio.run(executor._execute_step(client, step, ctx, logs.append))

        db = SessionLocal()
        try:
            res = list_loot_items(db)
            assert len(res["items"]) == 1
            assert res["items"][0]["value"] == "GIFT-9999"
            assert res["items"][0]["category"] == "code"
        finally:
            db.close()
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Feature 3: Persistent account vars (set_var) & numeric condition operators
# ---------------------------------------------------------------------------


def test_set_var_persists_and_increments_account_var(tmp_path: Path):
    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(json.dumps({"accounts": {"acc1": {"vars": {"streak": "2"}}}}), encoding="utf-8")

    with patch.object(tg_session, "_account_store_path", return_value=acc_file):
        tg_session.update_account_var("acc1", "last_code", "ABC")
        assert tg_session.get_account_vars("acc1")["last_code"] == "ABC"

        executor = _make_wf_service(tmp_path)
        ctx = {
            "account_name": "acc1",
            "trigger_vars": {"var.streak": "2", "streak": "2"},
        }
        step = {
            "type": "set_var",
            "var_name": "streak",
            "value_template": "3",
            "increment": True,
            "persist_to_account": True,
        }
        logs: list[str] = []
        asyncio.run(executor._execute_step(MagicMock(), step, ctx, logs.append))

        assert ctx["trigger_vars"]["streak"] == "5"
        assert ctx["trigger_vars"]["var.streak"] == "5"
        assert tg_session.get_account_vars("acc1")["streak"] == "5"


def test_numeric_conditions_in_live_executor_and_dry_run(tmp_path: Path):
    executor = _make_wf_service(tmp_path)
    for op, lhs, rhs, expected_stop in [
        ("gte", "余额: 150.5 积分", "100", False),
        ("gt", "100", "100", True),
        ("lte", "5", "10", False),
        ("lt", "12", "10", True),
        ("eq_num", "42.0", "42", False),
    ]:
        ctx = {"trigger_vars": {"balance": lhs}, "stop_early": False}
        step = {
            "type": "condition",
            "operator": op,
            "source_template": "{balance}",
            "keywords": rhs,
            "on_match": "continue",
        }
        asyncio.run(executor._execute_step(MagicMock(), step, ctx, lambda _m: None))
        assert ctx["stop_early"] is expected_stop, f"op={op} lhs={lhs} rhs={rhs}"

    wf = {
        "name": "Numeric Dry Run",
        "steps": [
            {
                "id": "s1",
                "type": "set_var",
                "var_name": "points",
                "value_template": "120",
                "persist_to_account": True,
            },
            {
                "id": "s2",
                "type": "condition",
                "operator": "gte",
                "source_template": "{points}",
                "keywords": "100",
                "true_step_id": "s3",
                "false_step_id": "s4",
            },
            {"id": "s3", "type": "wait", "seconds": "1"},
            {"id": "s4", "type": "wait", "seconds": "2"},
        ],
        "edges": [
            {"source": "s1", "target": "s2"},
            {"source": "s2", "target": "s3", "branch": "true"},
            {"source": "s2", "target": "s4", "branch": "false"},
        ],
    }
    report = run_workflow_dry_run(
        workflow_id="wf_num",
        wf=wf,
        resolved_accounts=["acc1"],
        targets=["@demo"],
        has_ai_tools=False,
        render_template=lambda tpl, vs: (
            tpl.format_map({k: v for k, v in vs.items()})
            if "{" in tpl and "}" in tpl and "." not in tpl
            else tpl.replace("{points}", vs.get("points", ""))
        ),
        match_monitor=lambda *_a, **_kw: None,
    )
    assert report["ok"] is True
    by_id = {s["id"]: s["status"] for s in report["steps"]}
    assert by_id["s3"] == "pass"
    assert by_id["s4"] == "skipped"


# ---------------------------------------------------------------------------
# Feature 4: Multi-step open_webapp actions
# ---------------------------------------------------------------------------


def test_run_webapp_actions_extracts_text_and_api_json():
    fake_btn_loc = MagicMock()
    fake_btn_loc.count = AsyncMock(return_value=1)
    fake_btn_loc.click = AsyncMock()
    fake_btn_loc.first = fake_btn_loc

    fake_text_loc = MagicMock()
    fake_text_loc.count = AsyncMock(return_value=1)
    fake_text_loc.inner_text = AsyncMock(return_value="  Reward:   VOUCHER-777  ")
    fake_text_loc.first = fake_text_loc

    fake_page = MagicMock()
    fake_page.get_by_role.return_value = fake_btn_loc
    fake_page.wait_for_load_state = AsyncMock()
    fake_page.locator.return_value = fake_text_loc

    api_responses = deque(
        [("https://app.example.com/api/checkin", {"data": {"reward_code": "API-CODE-88"}})],
        maxlen=30,
    )
    actions = [
        {"type": "click_text", "value": "Claim", "optional": False},
        {"type": "extract_text", "value": ".reward", "save_as": "dom_reward", "optional": False},
        {
            "type": "extract_api_json",
            "value": "/api/checkin",
            "json_path": "data.reward_code",
            "save_as": "api_reward",
            "optional": False,
        },
        {"type": "wait", "value": "0.1", "optional": True},
    ]
    logs: list[str] = []
    extracted = asyncio.run(
        _run_webapp_actions(fake_page, actions, api_responses=api_responses, log_fn=logs.append)
    )
    assert extracted["dom_reward"] == "Reward: VOUCHER-777"
    assert extracted["api_reward"] == "API-CODE-88"
    fake_btn_loc.click.assert_awaited_once()


# ---------------------------------------------------------------------------
# Feature 5: Daily missed check-in catch-up & anti-risk randomization
# ---------------------------------------------------------------------------


def test_daily_catchup_and_shuffle_accounts_with_flood_cooldown():
    fake_wf_service = MagicMock()
    now_dt = datetime(2026, 5, 1, 21, 30, tzinfo=timezone.utc)
    fake_wf_service.list_workflows.return_value = [
        {
            "id": "wf_due",
            "name": "Daily Bonus",
            "enabled": True,
            "trigger_mode": "daily",
            "daily_times": ["08:00"],
            "schedule_days": [],
        },
        {
            "id": "wf_future",
            "name": "Late Task",
            "enabled": True,
            "trigger_mode": "daily",
            "daily_times": ["23:50"],
            "schedule_days": [],
        },
    ]
    fake_wf_service._resolve_execution_accounts.side_effect = lambda wf: (
        ["acc1", "acc2"] if wf["id"] == "wf_due" else ["acc1"]
    )
    fake_wf_service.get_history.return_value = [
        {
            "finished_at": "2026-05-01T08:05:00+00:00",
            "account_results": [
                {"account_name": "acc1", "status": "success", "finished_at": "2026-05-01T08:05:00+00:00"},
                {"account_name": "acc2", "status": "failed", "finished_at": "2026-05-01T08:05:00+00:00"},
            ],
        }
    ]
    fake_wf_service.is_workflow_running.return_value = False
    fake_wf_service.start_workflow_run = AsyncMock(return_value={"run_id": "r1"})

    with patch("backend.services.workflow_modules.catchup.get_settings") as mock_settings:
        mock_settings.return_value = types.SimpleNamespace(timezone="UTC")
        missed = find_missed_scheduled_workflows(fake_wf_service, now_dt=now_dt)
        assert len(missed) == 1
        assert missed[0]["workflow_id"] == "wf_due"
        assert missed[0]["missed_accounts"] == ["acc2"]

        sweep = asyncio.run(run_daily_catchup_sweep(fake_wf_service, now_dt=now_dt))
        assert sweep["triggered"] == 1
        fake_wf_service.start_workflow_run.assert_awaited_once_with(
            "wf_due", account_names=["acc2"], is_auto_retry=True
        )


def test_workflow_service_shuffle_accounts_and_config_catchup_route(tmp_path: Path):
    svc = _make_wf_service(tmp_path)
    wf = svc.create_workflow(
        name="Shuffle WF",
        account_names=["a1", "a2", "a3"],
        shuffle_accounts=True,
        account_interval="0",
        steps=[{"type": "wait", "seconds": "0"}],
    )
    assert wf["shuffle_accounts"] is True
    assert svc.get_workflow(wf["id"])["shuffle_accounts"] is True

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)
        with patch(
            "backend.services.workflow_modules.catchup.run_daily_catchup_sweep",
            new=AsyncMock(return_value={"checked": 1, "triggered": 1, "skipped_running": [], "workflows": []}),
        ):
            resp = client.post("/api/config/catchup/run")
            assert resp.status_code == 200
            assert resp.json()["triggered"] == 1
    finally:
        app.dependency_overrides.clear()


def test_sequential_flood_wait_triggers_adaptive_cooldown(tmp_path: Path):
    svc = _make_wf_service(tmp_path)
    svc._flood_cooldown_override = 0.01
    wf = svc.create_workflow(
        name="Flood Cooldown WF",
        account_names=["acc1", "acc2"],
        account_interval="0",
        shuffle_accounts=False,
        steps=[{"type": "wait", "seconds": "0"}],
    )
    wf_id = wf["id"]
    call_order: list[str] = []

    async def _fake_exec_for_account(*, account_name, log_fn, **_kwargs):
        call_order.append(account_name)
        if account_name == "acc1":
            return False, "FloodWait: 触发 Telegram 限流", 0, ""
        return True, "", 1, ""

    async def _run():
        with (
            patch.object(svc, "_resolve_execution_accounts", return_value=["acc1", "acc2"]),
            patch.object(svc, "_execute_for_account", side_effect=_fake_exec_for_account),
            patch("backend.api.routes.events.notify_workflow_event"),
            patch("backend.services.push_notifications.send_system_notification", new=AsyncMock()),
        ):
            status = await svc.start_workflow_run(wf_id)
            task = svc._active_tasks.get(wf_id)
            if task is not None:
                await task
            return status

    asyncio.run(_run())
    assert call_order == ["acc1", "acc2"]
    hist = svc.get_history(wf_id, limit=1)
    assert hist
    joined_logs = "\n".join(hist[0].get("logs") or [])
    assert "自动追加风控冷却" in joined_logs


# ---------------------------------------------------------------------------
# Feature 6: Shareable redacted recipe code & API roundtrip
# ---------------------------------------------------------------------------


def test_recipe_encode_decode_redacts_secrets_and_blocks_zip_bomb():
    wf = {
        "name": "AirDrop Flow",
        "account_names": ["secret_acc"],
        "webhook_enabled": True,
        "webhook_secret": "super-secret-hook",
        "target_bot": "-1001234567890",
        "monitor_config": {
            "keywords": "bonus",
            "listen_chats": "@public_group, -1009876543210",
        },
        "steps": [
            {
                "id": "s1",
                "type": "http_request",
                "method": "POST",
                "url": "https://api.example.com/claim?token=secret_tok_123",
                "headers": '{"Authorization": "Bearer abc", "X-Custom": "ok"}',
                "body": '{"api_key":"topsecret"}',
            },
            {
                "id": "s2",
                "type": "forward_message",
                "target_chat": "-100555666777",
            },
        ],
    }
    encoded = encode_workflow_recipe(wf)
    recipe = encoded["recipe"]
    assert recipe.startswith(RECIPE_PREFIX)
    assert "account_names" in encoded["redacted_fields"]
    assert "webhook_secret" in encoded["redacted_fields"]
    assert "http_request.headers" in encoded["redacted_fields"]

    decoded = decode_workflow_recipe(recipe)
    assert decoded["account_names"] == ["*"]
    assert decoded["webhook_enabled"] is False
    assert decoded["enabled"] is False
    assert decoded["target_bot"] == ""
    assert decoded["monitor_config"]["listen_chats"] == "@public_group"
    assert "Bearer abc" not in decoded["steps"][0]["headers"]
    assert "<REDACTED>" in decoded["steps"][0]["headers"]
    assert "secret_tok_123" not in decoded["steps"][0]["url"]
    assert decoded["steps"][1]["target_chat"] == "me"

    # Zip-bomb protection
    bomb_bytes = b"A" * 200000
    bomb_b64 = base64.urlsafe_b64encode(zlib.compress(bomb_bytes, level=9)).rstrip(b"=").decode("ascii")
    with pytest.raises(ValueError, match="安全上限"):
        decode_workflow_recipe(f"{RECIPE_PREFIX}{bomb_b64}")


def test_recipe_api_roundtrip(tmp_path: Path):
    svc = _make_wf_service(tmp_path)
    created = svc.create_workflow(
        name="Share Me",
        account_names=["personal_acc"],
        target_bot="@example_bot",
        steps=[{"type": "send_message", "text": "/checkin", "target": "@example_bot"}],
    )
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        with patch("backend.api.routes.workflows.get_workflow_service", return_value=svc):
            client = TestClient(app)
            exp = client.get(f"/api/workflows/{created['id']}/recipe")
            assert exp.status_code == 200, exp.text
            recipe = exp.json()["recipe"]
            assert recipe.startswith(RECIPE_PREFIX)

            imp = client.post("/api/workflows/import-recipe", json={"recipe": recipe})
            assert imp.status_code == 201, imp.text
            imported = imp.json()
            assert imported["id"] != created["id"]
            assert imported["enabled"] is False
            assert imported["account_names"] == ["*"]
            assert len(imported["steps"]) == 1
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Invariants check
# ---------------------------------------------------------------------------


def test_legacy_events_logs_route_stays_unmounted():
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)
        assert client.get("/api/events/logs").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_database_pragma_invariants():
    src = Path("backend/core/database.py").read_text(encoding="utf-8")
    assert "PRAGMA cache_size=-8000" in src
    assert 'execute("PRAGMA foreign_keys=ON")' not in src
