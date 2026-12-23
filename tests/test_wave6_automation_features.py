from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.database import Base
from backend.services.loot_redeem import (
    _REDEEM_RETRY_COUNTS,
    create_redeem_rule,
    retry_unredeemed_loot_items,
)
from backend.services.loot_vault import add_loot_item, extract_expiry_from_text
from backend.services.warmup import run_account_warmup_sweep
from backend.services.workflows import WorkflowService, normalize_step
from backend.utils.tg_session import (
    clear_account_quarantine,
    is_account_quarantined,
    record_account_run_outcome,
)


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_react_message_and_loop_normalize_step():
    r = normalize_step({"id": "s1", "type": "react_message", "emojis": "👍,🔥", "count": 9, "retry_delay": 5})
    assert r["type"] == "react_message"
    assert r["count"] == 5
    assert r["retry_delay"] == 5.0

    lp = normalize_step({"id": "s2", "type": "loop", "max_iterations": 99, "break_pattern": "用完", "iteration_delay": "2"})
    assert lp["type"] == "loop"
    assert lp["max_iterations"] == 20
    assert lp["break_pattern"] == "用完"


def test_react_message_executor_reacts_and_marks_read():
    svc = WorkflowService()
    client = MagicMock()
    client.read_chat_history = AsyncMock()
    client.send_reaction = AsyncMock()
    msgs = [SimpleNamespace(id=101, text="Post 1"), SimpleNamespace(id=102, text="Post 2")]

    step = {
        "id": "r1",
        "type": "react_message",
        "target": "@testchan",
        "emojis": "👍",
        "count": 2,
        "mark_read": True,
        "react_trigger_message": False,
        "optional": False,
    }
    ctx = {"current_chat_id": -1001, "current_target": "@testchan", "trigger_vars": {}}

    with (
        patch.object(svc, "_resolve_step_chat", new=AsyncMock(return_value=(-1001, "@testchan"))),
        patch.object(svc, "_fetch_recent_messages", new=AsyncMock(return_value=msgs)),
    ):
        asyncio.run(svc._execute_step(client, step, ctx, lambda _m: None))

    assert client.read_chat_history.await_count == 1
    assert client.send_reaction.await_count == 2


def test_loop_step_iterates_and_breaks_on_pattern():
    svc = WorkflowService()
    client = MagicMock()
    wf = {
        "steps": [
            {"id": "s1", "type": "send_message", "text": "/draw"},
            {"id": "lp", "type": "loop", "max_iterations": 5, "target_step_id": "s1", "break_pattern": "已用完"},
        ]
    }
    ctx = {"workflow": wf, "last_reply": "获得 10 积分", "trigger_vars": {}}
    logs = []
    # Iteration 1
    asyncio.run(svc._execute_step(client, wf["steps"][1], ctx, logs.append))
    assert ctx["next_step_id"] == "s1"
    assert ctx["trigger_vars"]["loop.index"] == "1"

    # Iteration 2 hits break_pattern
    ctx["next_step_id"] = None
    ctx["last_reply"] = "今日次数已用完"
    asyncio.run(svc._execute_step(client, wf["steps"][1], ctx, logs.append))
    assert ctx.get("next_step_id") is None
    assert "lp" not in ctx.get("_loop_counts", {})


def test_follow_button_url_deeplink_and_ssrf_block():
    svc = WorkflowService()
    client = MagicMock()
    client.send_message = AsyncMock()
    ctx = {"trigger_vars": {}, "account_name": "acc1"}
    logs = []

    asyncio.run(
        svc._follow_button_url(
            client,
            "https://t.me/CoolRewardBot?start=bonus123",
            "Claim",
            logs.append,
            ctx=ctx,
            follow_url=True,
        )
    )
    client.send_message.assert_awaited_once_with("CoolRewardBot", "/start bonus123")
    assert ctx["trigger_vars"]["button.url"] == "https://t.me/CoolRewardBot?start=bonus123"

    # Private/SSRF URL must be blocked cleanly
    with patch("backend.utils.url_safety.is_safe_outbound_url_async", new=AsyncMock(return_value=False)):
        asyncio.run(
            svc._follow_button_url(
                client,
                "http://169.254.169.254/latest/meta-data/",
                "Evil",
                logs.append,
                ctx=ctx,
                follow_url=True,
            )
        )
    assert any("拦截" in ln for ln in logs)


def test_account_circuit_breaker_quarantine_and_clear(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_session_dir.return_value = tmp_path
    with patch("backend.utils.tg_session.get_settings", return_value=fake_settings):
        r1 = record_account_run_outcome("bad_acc", ok=False, error="timeout", threshold=3, cooldown_hours=12)
        assert r1["quarantined"] is False
        r2 = record_account_run_outcome("bad_acc", ok=False, error="timeout", threshold=3, cooldown_hours=12)
        assert r2["quarantined"] is False
        r3 = record_account_run_outcome("bad_acc", ok=False, error="timeout", threshold=3, cooldown_hours=12)
        assert r3["quarantined"] is True

        qf, reason, until = is_account_quarantined("bad_acc")
        assert qf is True and until is not None and "timeout" in reason

        clear_account_quarantine("bad_acc")
        assert is_account_quarantined("bad_acc")[0] is False

        # Immediate quarantine on PEER_FLOOD
        rp = record_account_run_outcome("flood_acc", ok=False, error="PEER_FLOOD", threshold=5, cooldown_hours=24)
        assert rp["quarantined"] is True
        assert is_account_quarantined("flood_acc")[0] is True


def test_warmup_sweep_skips_quarantined_and_warms_healthy(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    fake_cfg = MagicMock()
    fake_cfg.get_global_settings.return_value = {
        "warmup_channels": "@telegram",
        "warmup_react_enabled": True,
        "daily_account_action_budget": 0,
    }

    async def _fake_dialogs(limit=5):
        yield SimpleNamespace(id=1)

    async def _fake_history(chat, limit=2):
        yield SimpleNamespace(id=55)

    fake_client = MagicMock()
    fake_client.is_connected = True
    fake_client.get_dialogs = _fake_dialogs
    fake_client.read_chat_history = AsyncMock()
    fake_client.get_chat_history = _fake_history
    fake_client.send_reaction = AsyncMock()

    with (
        patch("backend.utils.tg_session.get_settings", return_value=fake_settings),
        patch("backend.services.config.get_config_service", return_value=fake_cfg),
        patch("backend.utils.tg_session.list_account_names", return_value=["good_acc", "quar_acc"]),
        patch("backend.utils.tg_session.get_account_status", return_value={"status": "connected", "needs_relogin": False}),
        patch("backend.utils.tg_session.is_account_quarantined", side_effect=lambda a: (a == "quar_acc", "bad", None)),
    ):
        res = asyncio.run(run_account_warmup_sweep(client_factory=lambda _a: fake_client))

    assert res["checked"] == 2
    assert res["warmed"] == 1
    assert res["skipped"] == 1
    assert fake_client.read_chat_history.await_count == 1
    assert fake_client.send_reaction.await_count == 1


def test_smart_loot_expiry_parsing_and_retry_unredeemed():
    ref = datetime(2026, 12, 23, 12, 0, 0)
    assert extract_expiry_from_text("有效期至 2026-12-31", now=ref) == datetime(2026, 12, 31, 23, 59, 59)
    assert extract_expiry_from_text("请于 24小时内兑换 使用", now=ref) == ref + timedelta(hours=24)
    assert extract_expiry_from_text("Valid for 3 days", now=ref) == ref + timedelta(days=3)
    assert extract_expiry_from_text("无过期说明", now=ref) is None

    SessionLocal = _make_memory_db()
    db = SessionLocal()
    item = add_loot_item(db, value="CDK-SMART-1", category="code", note="3天内有效", expire_days=0)
    db.commit()
    db.refresh(item)
    assert item.expires_at is not None
    assert item.expires_at > datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2)

    create_redeem_rule(
        db,
        name="RetryRule",
        category_filter="code",
        target_workflow_id="wf_retry_1",
        auto_mark_used=False,
    )
    db.close()

    _REDEEM_RETRY_COUNTS.clear()
    fake_wf = MagicMock()
    fake_wf.get_workflow.return_value = {"id": "wf_retry_1", "enabled": True}
    fake_wf.is_workflow_running.return_value = False
    fake_wf.start_workflow_run = AsyncMock(return_value={"ok": True})

    with patch("backend.services.loot_redeem.get_session_local", return_value=SessionLocal):
        for _ in range(3):
            r = asyncio.run(retry_unredeemed_loot_items(max_attempts=3, wf_service=fake_wf))
            assert r["triggered"] == 1
        # 4th attempt must be skipped because max_attempts=3 reached
        r4 = asyncio.run(retry_unredeemed_loot_items(max_attempts=3, wf_service=fake_wf))
        assert r4["checked"] == 0
        assert r4["triggered"] == 0
