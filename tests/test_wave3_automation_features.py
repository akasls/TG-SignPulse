"""Comprehensive tests for all 6 wave-3 automation features (NO manual CAPTCHA takeover)."""

from __future__ import annotations

import asyncio
import io
import json
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401
from backend.core.auth import get_current_user
from backend.core.database import Base, get_db
from backend.main import app
from backend.services.alpha_radar import (
    extract_bot_links,
    heuristic_analyze_drop,
    ingest_alpha_message,
    is_likely_spam_ad,
)
from backend.services.anti_ban import (
    check_account_spambot,
    check_and_consume_daily_budget,
    maybe_humanize_typing,
    parse_spambot_reply,
    reset_daily_budgets,
)
from backend.services.captcha_solver import solve_image_to_text
from backend.services.loot_redeem import (
    create_redeem_rule,
    match_redeem_rules,
    trigger_auto_redeem_for_loot,
)
from backend.services.loot_vault import add_loot_item
from backend.services.telegram_control_bot import TelegramControlBotService
from backend.services.workflow_modules.cooldown import (
    parse_cooldown_seconds,
    schedule_dynamic_cooldown_run,
)
from backend.services.workflows import WorkflowService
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
# Feature 1: Dynamic cooldown auto-reschedule & precision snipe
# ---------------------------------------------------------------------------


def test_parse_cooldown_seconds_zh_en_clock_and_bounds():
    assert parse_cooldown_seconds("请 2小时15分 后再来领取", buffer_seconds=10) == 2 * 3600 + 15 * 60 + 10
    assert parse_cooldown_seconds("Cooldown remaining: 01:02:03", buffer_seconds=0) == 3723
    assert parse_cooldown_seconds("Please wait 30m 20s before next claim", buffer_seconds=0) == 1820
    assert parse_cooldown_seconds("今天获得 500 积分") is None
    assert parse_cooldown_seconds("等待 10天", buffer_seconds=0) == 72 * 3600

    fake_sched = MagicMock()
    with patch("backend.scheduler.scheduler", fake_sched):
        run_at = schedule_dynamic_cooldown_run("wf_1", "acc1", 120)
        assert run_at is not None
        fake_sched.add_job.assert_called_once()


# ---------------------------------------------------------------------------
# Feature 2: ImageToText CAPTCHA auto-fallback (ZERO manual takeover)
# ---------------------------------------------------------------------------


def test_image_to_text_and_executor_auto_fallback(tmp_path: Path):
    with patch("backend.services.captcha_solver._run_task", new=AsyncMock(return_value={"text": "AB12"})):
        ans = asyncio.run(
            solve_image_to_text(
                provider="2captcha",
                api_key="test-key",
                image_bytes=b"fake-png-bytes",
            )
        )
        assert ans == "AB12"

    svc = _make_wf_service(tmp_path)
    fake_client = MagicMock()

    async def _fake_download(_fid, in_memory=True):
        assert in_memory is True
        return io.BytesIO(b"fake-img")

    fake_client.download_media = AsyncMock(side_effect=_fake_download)
    fake_msg = types.SimpleNamespace(
        id=10,
        text="请输入图中验证码",
        caption=None,
        photo=types.SimpleNamespace(file_id="fid_1"),
        reply_markup=None,
    )
    logs: list[str] = []
    with (
        patch.object(svc, "_get_ai_tools", return_value=None),
        patch.object(svc, "_has_global_captcha_solver", return_value=True),
        patch(
            "backend.services.captcha_solver.solve_image_captcha_from_settings",
            new=AsyncMock(return_value="Z9X8"),
        ),
        patch.object(svc, "_send_verification_reply", new=AsyncMock()) as mock_reply,
    ):
        solved = asyncio.run(
            svc._solve_verification_message(
                fake_client,
                12345,
                fake_msg,
                extra_keywords=[],
                use_ai=False,
                ai_prompt="",
                allow_pm_redirect=False,
                log_fn=logs.append,
            )
        )
    assert solved is True
    mock_reply.assert_awaited_once_with(fake_client, 12345, fake_msg, "Z9X8", logs.append)


# ---------------------------------------------------------------------------
# Feature 3: Telegram Control Bot mobile closure & inline callbacks
# ---------------------------------------------------------------------------


def test_control_bot_loot_catchup_hygiene_heal_and_callbacks(tmp_path: Path):
    engine, SessionLocal = _make_memory_db()
    try:
        db = SessionLocal()
        try:
            it = add_loot_item(db, value="CODE-MOB-1", category="code", account_name="acc1")
            db.commit()
            loot_id = it.id
        finally:
            db.close()

        bot = TelegramControlBotService()
        svc = _make_wf_service(tmp_path)
        wf = svc.create_workflow(
            name="Mobile Heal",
            steps=[{"id": "s1", "type": "click_button", "button_text": "签到"}],
        )
        svc.save_failure_snapshot(
            wf["id"],
            {
                "captured_at": "2026-12-22T00:00:00Z",
                "account_name": "acc1",
                "failed_step_id": "s1",
                "error": "button missing",
                "target": "@bot",
                "messages": [{"text": "请点击下方按钮", "buttons": [{"text": "立即打卡", "kind": "inline", "has_webapp": False}]}],
            },
        )

        # Unauthorized chat is strictly ignored
        unauth = asyncio.run(
            bot.process_update(
                {"message": {"chat": {"id": 99999}, "text": "/loot"}},
                bot_token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
                allowed_chat_id="11111",
            )
        )
        assert unauth is False

        with (
            patch("backend.core.database.get_session_local", return_value=SessionLocal),
            patch("backend.services.loot_vault.get_session_local", return_value=SessionLocal),
            patch("backend.services.ephemeral_joins.get_session_local", return_value=SessionLocal),
            patch("backend.services.workflows.get_workflow_service", return_value=svc),
            patch(
                "backend.services.workflow_modules.catchup.run_daily_catchup_sweep",
                new=AsyncMock(return_value={"checked": 2, "triggered": 1}),
            ),
            patch("backend.services.telegram_control_bot.send_telegram_bot_message", new=AsyncMock()) as mock_send,
            patch("backend.services.telegram_control_bot.answer_telegram_callback_query", new=AsyncMock()),
            patch("backend.scheduler.sync_jobs", new=AsyncMock()),
        ):
            # /loot returns inline button
            txt, mk = asyncio.run(bot.handle_command_rich("/loot"))
            assert "CODE-MOB-1" in txt
            assert mk["inline_keyboard"][0][0]["callback_data"] == f"cb:loot_used:{loot_id}"

            # Callback marks loot used
            assert asyncio.run(
                bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb1",
                            "data": f"cb:loot_used:{loot_id}",
                            "message": {"chat": {"id": 11111}},
                        }
                    },
                    bot_token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
                    allowed_chat_id="11111",
                )
            ) is True

            # /catchup
            cu_txt = asyncio.run(bot.handle_command("/catchup"))
            assert "待补跑任务: 2" in cu_txt

            # /hygiene
            hy_txt, _ = asyncio.run(bot.handle_command_rich("/hygiene"))
            assert "临时加群清理概况" in hy_txt

            # /heal caches proposal and callback applies it
            heal_txt, heal_mk = asyncio.run(bot.handle_command_rich(f"/heal {wf['id']}"))
            assert "立即打卡" in heal_txt
            assert heal_mk["inline_keyboard"][0][0]["callback_data"] == f"cb:heal_apply:{wf['id']}"

            assert asyncio.run(
                bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb2",
                            "data": f"cb:heal_apply:{wf['id']}",
                            "message": {"chat": {"id": 11111}},
                        }
                    },
                    bot_token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
                    allowed_chat_id="11111",
                )
            ) is True
            assert "立即打卡" in svc.get_workflow(wf["id"])["steps"][0]["button_text"]
            assert mock_send.await_count == 2
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Feature 4: Loot auto-redeem pipeline
# ---------------------------------------------------------------------------


def test_loot_redeem_rules_api_and_trigger(tmp_path: Path):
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
        svc = _make_wf_service(tmp_path)
        redeem_wf = svc.create_workflow(
            name="Auto Redeem Flow",
            steps=[{"type": "wait", "seconds": "0"}],
        )
        redeem_wf_id = redeem_wf["id"]

        client = TestClient(app)
        cr = client.post(
            "/api/loot/redeem-rules",
            json={
                "name": "Gift Rule",
                "category_filter": "code",
                "value_regex": r"^GIFT-",
                "target_workflow_id": redeem_wf_id,
                "account_mode": "same",
                "auto_mark_used": False,
            },
        )
        assert cr.status_code == 201, cr.text
        rule_id = cr.json()["id"]
        assert len(client.get("/api/loot/redeem-rules").json()["items"]) == 1

        # Self-loop guard
        db = SessionLocal()
        try:
            create_redeem_rule(
                db,
                name="Self Loop Guard",
                target_workflow_id="wf_src",
                source_workflow_id="wf_other",
            )
            matched = match_redeem_rules(
                db,
                {"value": "GIFT-123", "category": "code", "workflow_id": "wf_src"},
            )
            assert [r.id for r in matched] == [rule_id]
        finally:
            db.close()

        svc.start_workflow_run = AsyncMock(return_value={"run_id": "r1"})
        with patch("backend.services.loot_redeem.get_session_local", return_value=SessionLocal):
            cnt = asyncio.run(
                trigger_auto_redeem_for_loot(
                    {
                        "id": 9,
                        "value": "GIFT-123",
                        "category": "code",
                        "status": "unused",
                        "workflow_id": "wf_src",
                        "account_name": "acc1",
                    },
                    wf_service=svc,
                )
            )
        assert cnt == 1
        svc.start_workflow_run.assert_awaited_once()
        call_kwargs = svc.start_workflow_run.call_args.kwargs
        assert call_kwargs["account_names"] == ["acc1"]
        assert call_kwargs["extra_vars"]["loot.value"] == "GIFT-123"

        assert client.delete(f"/api/loot/redeem-rules/{rule_id}").status_code == 200
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ---------------------------------------------------------------------------
# Feature 5: Anti-ban @SpamBot probe, daily budget & typing jitter
# ---------------------------------------------------------------------------


def test_anti_ban_spambot_budget_and_typing(tmp_path: Path):
    assert parse_spambot_reply("Good news, no limits are currently applied to your account.")[0] == "clean"
    assert parse_spambot_reply("Your account is limited until 25 Dec 2026.")[0] == "limited"
    assert parse_spambot_reply("Your account was permanently blocked.")[0] == "banned"

    acc_file = tmp_path / "accounts.json"
    acc_file.write_text(json.dumps({"accounts": {"acc1": {}}}), encoding="utf-8")

    fake_tg = MagicMock()
    fake_tg.is_connected = True
    fake_tg.send_message = AsyncMock()

    async def _fake_hist(*_a, **_kw):
        yield types.SimpleNamespace(
            text="Good news, no limits are currently applied to your account. Free as a bird!",
            from_user=types.SimpleNamespace(is_self=False),
        )

    fake_tg.get_chat_history = _fake_hist
    with (
        patch.object(tg_session, "_account_store_path", return_value=acc_file),
        patch("backend.services.anti_ban.asyncio.sleep", new=AsyncMock()),
    ):
        res = asyncio.run(check_account_spambot("acc1", client_factory=lambda _a: fake_tg))
        assert res["status"] == "clean"
        assert tg_session.get_account_profile("acc1")["spambot_status"] == "clean"

    from datetime import datetime

    today_key = datetime.now().strftime("%Y-%m-%d")
    reset_daily_budgets()
    assert check_and_consume_daily_budget("acc1", 2, day_key=today_key) == (True, 1)
    assert check_and_consume_daily_budget("acc1", 2, day_key=today_key) == (True, 2)
    assert check_and_consume_daily_budget("acc1", 2, day_key=today_key) == (False, 2)

    # Graceful no-op when client lacks send_chat_action
    asyncio.run(maybe_humanize_typing(object(), 123, enabled=True))


# ---------------------------------------------------------------------------
# Feature 6: Alpha / Drop Discovery Radar
# ---------------------------------------------------------------------------


def test_alpha_radar_filter_ingest_dedup_and_draft_workflow(tmp_path: Path):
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
        assert is_likely_spam_ad("欢迎加入在线博彩娱乐城") is True
        links = extract_bot_links("快来领空投 https://t.me/free_airdrop_bot?start=ref123 和 @bonus_bot")
        assert "https://t.me/free_airdrop_bot?start=ref123" in links
        assert "@bonus_bot" in links

        info = heuristic_analyze_drop("限时福利空投！兑换码签到领取奖励 https://t.me/gift_bot?start=abc 截止: 12月30日")
        assert info["score"] >= 8
        assert info["deadline_hint"] == "12月30日"

        with (
            patch("backend.services.alpha_radar.get_session_local", return_value=SessionLocal),
            patch("backend.services.push_notifications.send_system_notification", new=AsyncMock()),
        ):
            first = asyncio.run(
                ingest_alpha_message(
                    text="限时福利空投！兑换码签到领取奖励 https://t.me/gift_bot?start=abc",
                    source_chat="@alpha_channel",
                    min_score=5,
                    push_min_score=8,
                )
            )
            dup = asyncio.run(
                ingest_alpha_message(
                    text="限时福利空投！兑换码签到领取奖励 https://t.me/gift_bot?start=abc",
                    source_chat="@alpha_channel",
                    min_score=5,
                    push_min_score=8,
                )
            )
            assert first is not None
            assert dup is None

            client = TestClient(app)
            drops = client.get("/api/alpha/drops")
            assert drops.status_code == 200
            assert len(drops.json()["items"]) == 1
            drop_id = drops.json()["items"][0]["id"]

            svc = _make_wf_service(tmp_path)
            with patch("backend.services.workflows.get_workflow_service", return_value=svc):
                draft_res = client.post(f"/api/alpha/drops/{drop_id}/draft-workflow")
                assert draft_res.status_code == 200, draft_res.text
                assert draft_res.json()["drop"]["status"] == "drafted"
                assert draft_res.json()["draft"]["steps"]

            assert client.delete(f"/api/alpha/drops/{drop_id}").status_code == 200
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
