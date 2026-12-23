from __future__ import annotations

import asyncio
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
from backend.services.push_notifications import send_daily_digest
from backend.services.telegram_control_bot import TelegramControlBotService
from backend.services.workflows import WorkflowService


def _make_memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_ai_generator_local_draft_supports_wave6_nodes():
    svc = WorkflowService()
    res = asyncio.run(
        svc.generate_workflow_draft(
            "每天给 @TestLootBot 签到，顺便点赞频道最新帖子，连续抽5次直到「今日次数已用完」，并把卡密CDK存入战利品库",
            preferred_category="scheduled",
        )
    )
    step_types = [s["type"] for s in res["draft"]["steps"]]
    assert "react_message" in step_types
    assert "loop" in step_types
    assert "check_result" in step_types
    chk = next(s for s in res["draft"]["steps"] if s["type"] == "check_result")
    assert chk["save_to_vault"] is True
    lp = next(s for s in res["draft"]["steps"] if s["type"] == "loop")
    assert lp["max_iterations"] == 5
    assert lp["break_pattern"] == "今日次数已用完"


def test_daily_digest_includes_yield_and_risk_overview():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(LootItem(value="CDK-1", status="unused", expires_at=now + timedelta(hours=6), created_at=now))
    db.add(AlphaDrop(fingerprint="fp-d1", title="Big Airdrop", score=9, status="new", created_at=now))
    db.add(EphemeralJoin(account_name="acc1", chat_id="-1001", status="active", leave_after_at=now - timedelta(hours=1)))
    db.commit()
    db.close()

    sent_bodies = []

    async def _fake_notify(settings, *, title, body):
        sent_bodies.append((title, body))

    fake_wf = MagicMock()
    fake_wf.get_unified_history_logs.return_value = [
        {"success": True, "account_name": "acc1", "task_name": "Daily", "message": "ok"}
    ]
    fake_wf.get_extracted_ledger.return_value = [{"health_status": "zombie"}]

    with (
        patch("backend.core.database.get_session_local", return_value=SessionLocal),
        patch("backend.services.sign_tasks.get_sign_task_service", return_value=MagicMock(get_filtered_history_logs=MagicMock(return_value=[]))),
        patch("backend.services.workflows.get_workflow_service", return_value=fake_wf),
        patch("backend.utils.tg_session.list_account_names", return_value=["acc1", "acc_q"]),
        patch("backend.utils.tg_session.is_account_quarantined", side_effect=lambda a: (a == "acc_q", "flood", None)),
        patch("backend.services.push_notifications.send_system_notification", side_effect=_fake_notify),
    ):
        res = asyncio.run(send_daily_digest({"daily_digest_enabled": True}, force=True))

    assert res["sent"] is True
    assert len(sent_bodies) == 1
    body = sent_bodies[0][1]
    assert "收益与风控总览" in body
    assert "战利品库" in body
    assert "Alpha 雷达" in body
    assert "临时加群" in body
    assert "acc_q" in body
    assert "僵尸任务预警" in body


def test_control_bot_alpha_quarantine_warmup_and_callbacks():
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    drop = AlphaDrop(fingerprint="fp-cb-1", title="HotDrop", score=9, status="new", bot_links_json='["@HotDropBot"]')
    db.add(drop)
    db.commit()
    db.refresh(drop)
    did = drop.id
    db.close()

    bot = TelegramControlBotService()
    with patch("backend.core.database.get_session_local", return_value=SessionLocal):
        txt, markup = asyncio.run(bot.handle_command_rich("/alpha"))
        assert "HotDrop" in txt
        assert markup is not None and f"cb:alpha_draft:{did}" in str(markup)

    with (
        patch("backend.utils.tg_session.list_account_names", return_value=["acc_bad"]),
        patch("backend.utils.tg_session.is_account_quarantined", return_value=(True, "PEER_FLOOD", None)),
    ):
        q_txt, q_markup = asyncio.run(bot.handle_command_rich("/quarantine"))
        assert "acc_bad" in q_txt
        assert q_markup is not None and "cb:unquarantine:acc_bad" in str(q_markup)

    with patch("backend.services.warmup.run_account_warmup_sweep", new=AsyncMock(return_value={"checked": 2, "warmed": 2, "skipped": 0, "failed": 0})):
        w_txt, _ = asyncio.run(bot.handle_command_rich("/warmup"))
        assert "成功 2" in w_txt

    # Callback: unquarantine & alpha_dismiss
    with (
        patch("backend.core.database.get_session_local", return_value=SessionLocal),
        patch("backend.utils.tg_session.clear_account_quarantine") as mock_clear,
        patch("backend.services.telegram_control_bot.answer_telegram_callback_query", new=AsyncMock()),
        patch("backend.services.telegram_control_bot.send_telegram_bot_message", new=AsyncMock()),
    ):
        ok1 = asyncio.run(
            bot._handle_callback_query(
                {"id": "1", "data": "cb:unquarantine:acc_bad", "message": {"chat": {"id": 999}}},
                bot_token="tok",
                allowed_chat_id="999",
            )
        )
        ok2 = asyncio.run(
            bot._handle_callback_query(
                {"id": "2", "data": f"cb:alpha_dismiss:{did}", "message": {"chat": {"id": 999}}},
                bot_token="tok",
                allowed_chat_id="999",
            )
        )
    assert ok1 is True and ok2 is True
    mock_clear.assert_called_once_with("acc_bad")
    db2 = SessionLocal()
    assert db2.query(AlphaDrop).filter(AlphaDrop.id == did).first().status == "dismissed"
    db2.close()


def test_workflow_max_accounts_per_run_wave_sharding(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    with patch("backend.services.workflows.get_settings", return_value=fake_settings):
        svc = WorkflowService()
        wf = svc.create_workflow(
            name="WaveTest",
            target_bot="@TestBot",
            account_names=["acc1", "acc2", "acc3", "acc4"],
            steps=[{"type": "send_message", "text": "/sign"}],
            max_accounts_per_run=2,
            enabled=True,
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        fake_history = [
            {
                "started_at": now_iso,
                "finished_at": now_iso,
                "account_results": [
                    {"account_name": "acc1", "status": "success"},
                    {"account_name": "acc2", "status": "success"},
                ],
            }
        ]

        async def _fake_exec(**kwargs):
            return True, "", 1, ""

        with (
            patch.object(svc, "get_history", return_value=fake_history),
            patch.object(svc, "_execute_for_account", side_effect=_fake_exec),
        ):
            async def _run():
                res = await svc.start_workflow_run(wf["id"])
                task = svc._active_tasks.get(wf["id"])
                if task is not None:
                    await task
                return res

            run_info = asyncio.run(_run())

        picked = [r["account_name"] for r in run_info["account_results"]]
        assert picked == ["acc3", "acc4"]


def test_batch_account_vars_export_and_import():
    from backend.api.routes import accounts as acc_routes
    from backend.core.auth import get_current_user

    store = {"acc1": {"wallet": "0xOLD"}, "acc2": {}}

    def _fake_profile(name):
        return {"vars": dict(store.get(name, {}))}

    def _fake_set(name, vars=None, **kwargs):
        if vars is not None:
            store[name] = dict(vars)

    app = FastAPI()
    app.include_router(acc_routes.router, prefix="/api/accounts")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="admin")

    with (
        patch("backend.utils.tg_session.list_account_names", side_effect=lambda: list(store.keys())),
        patch("backend.utils.tg_session.get_account_profile", side_effect=_fake_profile),
        patch("backend.utils.tg_session.set_account_profile", side_effect=_fake_set),
    ):
        client = TestClient(app)
        # 1. Import with overwrite=False preserves acc1.wallet
        r1 = client.post(
            "/api/accounts/vars/batch-import",
            json={
                "raw_text": "# comment\nacc1,wallet=0xNEW,uid=1001\nacc2,wallet=0xAAA\nbadline\n",
                "overwrite": False,
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["updated_accounts"] == 2
        assert body1["updated_vars"] == 2
        assert len(body1["errors"]) == 1
        assert store["acc1"]["wallet"] == "0xOLD"
        assert store["acc1"]["uid"] == "1001"
        assert store["acc2"]["wallet"] == "0xAAA"

        # 2. Export returns formatted lines
        r2 = client.get("/api/accounts/vars/export")
        assert r2.status_code == 200
        assert "acc1,uid=1001,wallet=0xOLD" in r2.json()["text"]
        assert "acc2,wallet=0xAAA" in r2.json()["text"]
