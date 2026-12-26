from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, List

import pytest
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.database import Base, get_db, get_engine
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.config import ConfigService
from backend.services.push_notifications import send_system_notification
from backend.services.telegram import TelegramService
from backend.services.web_chat import WebChatService
from backend.services.workflows import WorkflowService


class _FakeAuthFixture:
    @staticmethod
    def build_client():
        engine = get_engine()
        Base.metadata.create_all(bind=engine)
        db = next(get_db())
        user = db.query(User).filter(User.username == "opt_test_user").first()
        if not user:
            user = User(username="opt_test_user", password_hash=hash_password("ValidPass123!"))
            db.add(user)
            db.commit()
            db.refresh(user)
        token = create_access_token(data={"sub": user.username})
        headers = {"Authorization": f"Bearer {token}"}
        return TestClient(app), headers


class _FlakyExtractClient:
    def __init__(self):
        self.send_attempts = 0
        self._msg_id = 100

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def get_me(self):
        return SimpleNamespace(id=1, username="tester", first_name="Tester")

    async def get_chat(self, peer):
        return SimpleNamespace(id=9001, username="demo_bot", first_name="DemoBot")

    async def send_message(self, chat_id, text):
        self.send_attempts += 1
        if text == "/flaky" and self.send_attempts == 1:
            raise RuntimeError("transient network error")
        if text == "/always_fail":
            raise RuntimeError("fatal step failure")
        self._msg_id += 1
        return SimpleNamespace(id=self._msg_id, text=text)

    async def get_chat_history(self, chat_id, limit=6):
        yield SimpleNamespace(
            id=self._msg_id + 1,
            text="签到成功！当前积分：2580 分",
            caption=None,
            from_user=SimpleNamespace(id=9001, is_self=False),
        )


@pytest.mark.asyncio
async def test_workflow_retry_continue_extract_logs_cleanup_and_failure_notify(
    tmp_path, monkeypatch
):
    from backend.services import workflows as wf_module
    from backend.services import push_notifications as push_mod

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    fake_client = _FlakyExtractClient()
    wf_service = WorkflowService(client_factory=lambda _acc: fake_client)
    monkeypatch.setattr(wf_module, "_workflow_service", wf_service)

    # Override workflow dirs to tmp_path so test is isolated
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)

    # 1. Create workflow using retry_count, on_error=continue, and check_result extract_regex
    wf = wf_service.create_workflow(
        name="每日积分工作流",
        target_bot="@demo_bot",
        account_names=["acc_opt"],
        account_interval="0",
        steps=[
            {
                "type": "send_message",
                "text": "/flaky",
                "wait_reply_seconds": 0,
                "retry_count": 1,
                "on_error": "stop",
            },
            {
                "type": "send_message",
                "text": "/always_fail",
                "wait_reply_seconds": 0,
                "retry_count": 0,
                "on_error": "continue",
            },
            {
                "type": "check_result",
                "success_keywords": "签到成功",
                "extract_regex": r"积分[：:]\s*(\d+)",
                "wait_timeout": 2,
            },
        ],
    )

    # Run workflow and wait for completion
    await wf_service.start_workflow_run(wf["id"])
    for _ in range(40):
        st = wf_service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.1)

    st = wf_service.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is True
    assert fake_client.send_attempts == 3  # 1 fail + 1 retry ok + 1 always_fail ignored
    assert st["account_results"][0]["extracted"] == "2580"

    # 2. Unified logs merge & detail lookup
    unified = wf_service.get_unified_history_logs(account_name="acc_opt", limit=10)
    assert len(unified) == 1
    assert unified[0]["task_name"] == "每日积分工作流"
    assert "2580" in unified[0]["message"]
    detail = wf_service.get_unified_history_log_detail(
        account_name="acc_opt",
        task_name="每日积分工作流",
        created_at=unified[0]["time"],
    )
    assert detail is not None
    assert len(detail["flow_logs"]) > 0

    # 3. Export & Import workflows through ConfigService
    cfg = ConfigService()
    cfg.workdir = tmp_path
    cfg.signs_dir = tmp_path / "signs"
    cfg.monitors_dir = tmp_path / "monitors"
    cfg.signs_dir.mkdir(exist_ok=True)
    cfg.monitors_dir.mkdir(exist_ok=True)

    exported_json = cfg.export_all_configs()
    exported_obj = json.loads(exported_json)
    assert len(exported_obj["workflows"]) == 1
    assert exported_obj["workflows"][0]["name"] == "每日积分工作流"

    # Delete original workflow and re-import
    assert wf_service.delete_workflow(wf["id"]) is True
    assert wf_service.list_workflows() == []
    imp = cfg.import_all_configs(exported_json, overwrite=False)
    assert imp["workflows_imported"] == 1
    assert len(wf_service.list_workflows()) == 1

    # 4. Old run cleanup respects retention_days
    imported_wf_id = wf_service.list_workflows()[0]["id"]
    old_ts = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
    fresh_ts = datetime.now(timezone.utc).isoformat()
    wf_service._save_history_entry(
        imported_wf_id,
        {"run_id": "old1", "finished_at": old_ts, "success": True, "account_results": [], "logs": []},
    )
    wf_service._save_history_entry(
        imported_wf_id,
        {"run_id": "new1", "finished_at": fresh_ts, "success": True, "account_results": [], "logs": []},
    )
    removed = wf_service.cleanup_old_runs(retention_days=7)
    assert removed == 1
    assert [h["run_id"] for h in wf_service.get_history(imported_wf_id)] == ["new1"]

    # 5. Failure notification triggered when workflow fails
    notified: list[dict[str, Any]] = []

    async def _fake_fail_notify(settings, *, workflow_name, failed_accounts, total_accounts):
        notified.append(
            {
                "workflow_name": workflow_name,
                "failed_count": len(failed_accounts),
                "total": total_accounts,
            }
        )
        return True

    monkeypatch.setattr(push_mod, "send_workflow_failure_notification", _fake_fail_notify)
    failing_wf = wf_service.create_workflow(
        name="必败工作流",
        target_bot="@demo_bot",
        account_names=["acc_opt"],
        account_interval="0",
        steps=[
            {
                "type": "send_message",
                "text": "/always_fail",
                "wait_reply_seconds": 0,
                "retry_count": 0,
                "on_error": "stop",
            }
        ],
    )
    await wf_service.start_workflow_run(failing_wf["id"])
    for _ in range(40):
        if wf_service.get_run_status(failing_wf["id"])["state"] != "running":
            break
        await asyncio.sleep(0.1)
    assert len(notified) == 1
    assert notified[0]["workflow_name"] == "必败工作流"
    assert notified[0]["failed_count"] == 1


@pytest.mark.asyncio
async def test_unified_push_channels_and_test_push_endpoint(monkeypatch):
    from backend.services import push_notifications as push_mod

    sent_calls: list[tuple[str, str, Any]] = []

    class _FakeResp:
        def raise_for_status(self):
            return None

    class _FakeHttp:
        async def post(self, url, json=None):
            sent_calls.append(("POST", url, json))
            return _FakeResp()

        async def get(self, url):
            sent_calls.append(("GET", url, None))
            return _FakeResp()

    monkeypatch.setattr(push_mod, "_get_http_client", lambda: _FakeHttp())

    # Bark channel
    ok_bark = await send_system_notification(
        {"notify_channel": "bark", "notify_bark_url": "https://api.day.app/demo_key/"},
        title="Test",
        body="Body",
    )
    assert ok_bark is True
    assert sent_calls[-1][0] == "POST"
    assert "api.day.app/demo_key" in sent_calls[-1][1]

    # Webhook GET template channel
    ok_hook = await send_system_notification(
        {
            "notify_channel": "webhook",
            "notify_webhook_url": "https://hook.example.com/notify?t={title}&b={body}",
        },
        title="Hello",
        body="World",
    )
    assert ok_hook is True
    assert sent_calls[-1][0] == "GET"
    assert "t=Hello&b=World" in sent_calls[-1][1]

    # HTTP route /api/config/settings/test-push
    client, headers = _FakeAuthFixture.build_client()
    res = client.post(
        "/api/config/settings/test-push",
        json={
            "notify_channel": "bark",
            "notify_bark_url": "https://api.day.app/route_test/",
        },
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["success"] is True


def test_session_string_import_and_export_roundtrip(tmp_path, monkeypatch):
    from backend.services import telegram as tg_mod

    monkeypatch.setattr(
        "backend.utils.tg_session._account_store_path",
        lambda: tmp_path / "accounts.json",
    )
    tg_service = TelegramService()
    tg_service.session_dir = tmp_path
    tg_service._accounts_cache = None
    monkeypatch.setattr(tg_mod, "_telegram_service", tg_service)

    client, headers = _FakeAuthFixture.build_client()
    fake_session = "1" + "A" * 64

    # Invalid short session rejected
    bad = client.post(
        "/api/accounts/import-session",
        json={"account_name": "bad_acc", "session_string": "short"},
        headers=headers,
    )
    assert bad.status_code == 400

    # Valid import succeeds
    imp = client.post(
        "/api/accounts/import-session",
        json={
            "account_name": "imported_acc",
            "session_string": fake_session,
            "remark": "backup",
            "proxy": "socks5://127.0.0.1:1080",
        },
        headers=headers,
    )
    assert imp.status_code == 200
    assert imp.json()["account"]["name"] == "imported_acc"
    assert tg_service.account_exists("imported_acc") is True

    # Security invariant: exporting account session strings via API is permanently forbidden
    exp = client.get("/api/accounts/imported_acc/session-string", headers=headers)
    assert exp.status_code == 403
    assert fake_session not in exp.text


class _FakeMediaWebChatClient:
    def __init__(self):
        self.forwarded: list[tuple[int, int, int]] = []
        self.pinned: list[tuple[int, bool]] = []
        self.muted: list[tuple[int, bool]] = []
        self.sent_photos: list[tuple[int, str, bytes]] = []
        self.sent_docs: list[tuple[int, str, bytes]] = []
        self.download_calls = 0

    async def start(self):
        return None

    async def stop(self):
        return None

    async def get_me(self):
        return SimpleNamespace(id=55555)

    async def get_messages(self, chat_id, message_id):
        return SimpleNamespace(
            id=message_id,
            text=None,
            caption="photo caption",
            photo=SimpleNamespace(file_id="ph_1", file_size=128),
            document=None,
            date=datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
            from_user=SimpleNamespace(id=777, is_self=False, first_name="Bot"),
        )

    async def download_media(self, msg, in_memory=True):
        self.download_calls += 1
        return b"\xff\xd8\xff\xe0FAKEJPEG"

    async def send_photo(self, chat_id, buf, **kwargs):
        data = buf.getvalue()
        self.sent_photos.append((chat_id, getattr(buf, "name", ""), data))
        return SimpleNamespace(
            id=301,
            text=None,
            caption=kwargs.get("caption", ""),
            photo=SimpleNamespace(file_id="ph_out", file_size=len(data)),
            outgoing=True,
            date=datetime(2026, 11, 29, 12, 1, tzinfo=timezone.utc),
            from_user=SimpleNamespace(id=55555, is_self=True, first_name="Me"),
        )

    async def send_document(self, chat_id, buf, **kwargs):
        data = buf.getvalue()
        self.sent_docs.append((chat_id, getattr(buf, "name", ""), data))
        return SimpleNamespace(
            id=302,
            text=None,
            caption=kwargs.get("caption", ""),
            document=SimpleNamespace(file_name=getattr(buf, "name", "a.txt"), mime_type="text/plain", file_size=len(data)),
            outgoing=True,
            date=datetime(2026, 11, 29, 12, 2, tzinfo=timezone.utc),
            from_user=SimpleNamespace(id=55555, is_self=True, first_name="Me"),
        )

    async def forward_messages(self, chat_id, from_chat_id, message_ids):
        self.forwarded.append((from_chat_id, message_ids, chat_id))
        return SimpleNamespace(
            id=401,
            text="forwarded body",
            outgoing=True,
            date=datetime(2026, 11, 29, 12, 3, tzinfo=timezone.utc),
            from_user=SimpleNamespace(id=55555, is_self=True, first_name="Me"),
        )

    async def search_messages(self, chat_id, query, limit=20):
        yield SimpleNamespace(
            id=501,
            text=f"hit: {query}",
            chat=SimpleNamespace(id=chat_id, title="TestGroup", type="supergroup"),
            date=datetime(2026, 11, 29, 12, 4, tzinfo=timezone.utc),
            from_user=SimpleNamespace(id=777, is_self=False, first_name="Alice"),
        )

    async def toggle_dialog_pin(self, chat_id, pinned=True):
        self.pinned.append((chat_id, pinned))

    async def mute_chat(self, chat_id, muted=True):
        self.muted.append((chat_id, muted))


def test_web_chat_media_forward_search_pin_mute_routes(monkeypatch):
    from backend.services import web_chat as wc_mod

    fake_client = _FakeMediaWebChatClient()
    wc_service = WebChatService(client_factory=lambda _acc: fake_client, idle_ttl_seconds=60.0)
    monkeypatch.setattr(wc_mod, "_web_chat_service", wc_service)

    client, headers = _FakeAuthFixture.build_client()

    # Retired WebChat messaging/media/mutation HTTP routes must return 410 Gone
    assert client.get(
        "/api/web-chat/media?account_name=acc_m&chat_id=777&message_id=10",
        headers=headers,
    ).status_code == 410
    assert client.post(
        "/api/web-chat/send-media",
        data={"account_name": "acc_m", "chat_id": "777", "caption": "pic"},
        files={"file": ("demo.jpg", b"\xff\xd8\xff\xe0IMG", "image/jpeg")},
        headers=headers,
    ).status_code == 410
    assert client.post(
        "/api/web-chat/forward",
        json={"account_name": "acc_m", "from_chat_id": 777, "message_id": 10, "to_chat_id": 888},
        headers=headers,
    ).status_code == 410
    assert client.get(
        "/api/web-chat/search?account_name=acc_m&chat_id=777&query=hello",
        headers=headers,
    ).status_code == 410
    assert client.post(
        "/api/web-chat/pin",
        json={"account_name": "acc_m", "chat_id": 777, "pinned": True},
        headers=headers,
    ).status_code == 410
    assert client.post(
        "/api/web-chat/mute",
        json={"account_name": "acc_m", "chat_id": 777, "muted": True},
        headers=headers,
    ).status_code == 410
    assert fake_client.download_calls == 0
    assert fake_client.sent_photos == []
    assert fake_client.forwarded == []


class _FakeMonitorActionClient:
    def __init__(self):
        self.forwarded: list[tuple[Any, Any, int]] = []
        self.sent: list[tuple[Any, str, Any]] = []
        self._msg_id = 900

    async def get_me(self):
        return SimpleNamespace(id=55555, username="me_user", first_name="Me")

    async def get_chat(self, peer):
        return SimpleNamespace(id=-100777888, username=str(peer).lstrip("@"), title=str(peer))

    async def forward_messages(self, chat_id, from_chat_id, message_ids):
        self.forwarded.append((chat_id, from_chat_id, message_ids))
        return SimpleNamespace(id=999)

    async def send_message(self, chat_id, text, **kwargs):
        self._msg_id += 1
        self.sent.append((chat_id, text, kwargs))
        return SimpleNamespace(id=self._msg_id, text=text)


class _FakeAITools:
    async def get_reply(self, prompt: str) -> str:
        return "AI摘要：兑换码 VIP2026"


@pytest.mark.asyncio
async def test_monitor_workflow_matching_actions_and_api(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod
    from backend.services import push_notifications as push_mod
    from backend.services.workflows import match_monitor_message

    # 1. Pure matching rules & edge cases
    cfg = {
        "keywords": r"兑换码[:：]\s*([A-Z0-9]+)",
        "exclude_keywords": "已过期, 广告",
        "match_mode": "regex",
        "ignore_self": True,
        "ignore_bots": True,
    }
    assert match_monitor_message(cfg, "兑换码：VIP2026", is_self=True) is None
    assert match_monitor_message(cfg, "兑换码：VIP2026", is_bot=True) is None
    assert match_monitor_message(cfg, "兑换码：VIP2026（已过期）") is None
    m = match_monitor_message(cfg, "福利来了 兑换码：VIP2026 快领")
    assert m is not None
    assert m["group1"] == "VIP2026"

    # 2. Isolated WorkflowService + push capture
    wf_service = WorkflowService(ai_tools_factory=lambda: _FakeAITools())
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    pushes: list[dict[str, Any]] = []

    async def _fake_push(settings, *, title, body, url="", channel_override=None):
        pushes.append({"title": title, "body": body, "url": url, "channel": channel_override})
        return True

    monkeypatch.setattr(push_mod, "send_system_notification", _fake_push)

    # 3. API create for all 3 categories: scheduled, monitor, workflow
    client, headers = _FakeAuthFixture.build_client()

    # Monitor with empty keywords rejected (422)
    bad_mon = client.post(
        "/api/workflows",
        json={
            "name": "空关键词监控",
            "category": "monitor",
            "trigger_mode": "monitor",
            "monitor_config": {"keywords": ""},
            "steps": [{"type": "forward_message", "target_chat": "me"}],
        },
        headers=headers,
    )
    assert bad_mon.status_code == 422

    # Create valid monitor workflow with all 4 new action nodes
    mon_res = client.post(
        "/api/workflows",
        json={
            "name": "福利监控转发",
            "category": "monitor",
            "trigger_mode": "monitor",
            "account_names": ["acc_mon"],
            "monitor_config": {
                "listen_chats": "-100123456",
                "keywords": r"兑换码[:：]\s*([A-Z0-9]+)",
                "exclude_keywords": "广告",
                "match_mode": "regex",
                "cooldown_seconds": 5,
            },
            "steps": [
                {"type": "forward_message", "target_chat": "me", "mode": "forward"},
                {"type": "forward_message", "target_chat": "@archive_ch", "mode": "copy", "copy_prefix": "【{chat_title}】"},
                {"type": "push_notify", "channel": "bark", "title": "命中 {group1}", "body": "来自 {sender}: {text}"},
                {"type": "reply_message", "text": "已领 {group1}", "quote_trigger": True},
                {"type": "ai_reply", "prompt": "提取核心信息", "action": "push"},
            ],
        },
        headers=headers,
    )
    assert mon_res.status_code == 201
    mon_wf = mon_res.json()
    assert mon_wf["category"] == "monitor"
    assert mon_wf["trigger_mode"] == "monitor"

    # Test monitor rule endpoint
    test_res = client.post(
        f"/api/workflows/{mon_wf['id']}/test-monitor",
        json={"sample_text": "限时兑换码：VIP2026"},
        headers=headers,
    )
    assert test_res.status_code == 200
    assert test_res.json()["matched"] is True
    assert test_res.json()["match_info"]["group1"] == "VIP2026"

    # Create scheduled category workflow
    sched_res = client.post(
        "/api/workflows",
        json={
            "name": "每日定时签到",
            "category": "scheduled",
            "trigger_mode": "daily",
            "schedule_time": "08:30",
            "target_bot": "@checkin_bot",
            "steps": [{"type": "send_message", "text": "/checkin"}],
        },
        headers=headers,
    )
    assert sched_res.status_code == 201
    assert sched_res.json()["category"] == "scheduled"

    # 4. Execute live monitor trigger and verify all 4 action nodes + history persistence
    fake_client = _FakeMonitorActionClient()
    fake_msg = SimpleNamespace(
        id=88,
        text="限时兑换码：VIP2026",
        caption=None,
        link="https://t.me/promo_group/88",
        chat=SimpleNamespace(id=-100123456, title="福利群", username="promo_group"),
        from_user=SimpleNamespace(id=1001, first_name="Bob", last_name="", username="bob", is_self=False, is_bot=False),
    )
    exec_res = await wf_service.execute_monitor_trigger(
        mon_wf["id"],
        account_name="acc_mon",
        client=fake_client,
        message=fake_msg,
        match_info=m,
    )
    assert exec_res["ok"] is True
    assert exec_res["completed"] == 5
    # forward_message (forward to me)
    assert fake_client.forwarded == [("me", -100123456, 88)]
    # forward_message (copy with prefix) + reply_message (quoted)
    assert any("【福利群】" in text and "VIP2026" in text for _, text, _ in fake_client.sent)
    assert any(text == "已领 VIP2026" and kw.get("reply_to_message_id") == 88 for _, text, kw in fake_client.sent)
    # push_notify + ai_reply(push)
    assert len(pushes) == 2
    assert pushes[0]["title"] == "命中 VIP2026"
    assert pushes[0]["channel"] == "bark"
    assert "AI摘要：兑换码 VIP2026" in pushes[1]["body"]

    # Monitor trigger recorded in unified logs
    logs = wf_service.get_unified_history_logs(account_name="acc_mon", limit=5)
    assert len(logs) == 1
    assert logs[0]["task_name"] == "福利监控转发"


class _FakeInspectClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get_chat(self, peer):
        return SimpleNamespace(id=777001, username=str(peer).lstrip("@"), title="CheckinBot")

    async def get_chat_history(self, chat_id, limit=10):
        # 1. Self message (should be skipped)
        yield SimpleNamespace(
            id=103,
            text="/start",
            caption=None,
            outgoing=True,
            from_user=SimpleNamespace(id=1, is_self=True),
            reply_markup=None,
            date=datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc),
        )
        # 2. Bot inline keyboard message
        yield SimpleNamespace(
            id=102,
            text="欢迎使用签到机器人，当前积分：120",
            caption=None,
            outgoing=False,
            from_user=SimpleNamespace(id=777001, is_self=False),
            reply_markup=SimpleNamespace(
                inline_keyboard=[
                    [SimpleNamespace(text="📅 每日签到"), SimpleNamespace(text="🎁 领取奖励")],
                ],
                keyboard=None,
            ),
            date=datetime(2026, 12, 13, 8, 1, tzinfo=timezone.utc),
        )
        # 3. Bot reply keyboard message
        yield SimpleNamespace(
            id=101,
            text="菜单如下",
            caption=None,
            outgoing=False,
            from_user=SimpleNamespace(id=777001, is_self=False),
            reply_markup=SimpleNamespace(
                inline_keyboard=None,
                keyboard=[
                    [SimpleNamespace(text="查询余额")],
                ],
            ),
            date=datetime(2026, 12, 13, 8, 2, tzinfo=timezone.utc),
        )


def test_beginner_orchestration_features(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod
    from backend.services import sign_tasks as st_mod
    from backend.services.workflows import (
        normalize_schedule_days,
        schedule_days_to_cron_dow,
        compute_next_run_text,
    )

    # 1. Weekday normalization, cron conversion & next run preview
    assert normalize_schedule_days([0, 2, 4, 2, 9, -1]) == [0, 2, 4]
    assert normalize_schedule_days([0, 1, 2, 3, 4, 5, 6]) == []  # all 7 days => empty (daily)
    assert schedule_days_to_cron_dow([0, 2, 4]) == "mon,wed,fri"
    assert schedule_days_to_cron_dow([]) == "*"

    nxt = compute_next_run_text(
        trigger_mode="daily",
        schedule_time="08:30",
        range_start="08:00",
        schedule_days=[0],
        enabled=True,
    )
    assert nxt is not None and nxt.endswith(" 08:30")
    assert compute_next_run_text(trigger_mode="daily", schedule_time="08:30", range_start="08:00", enabled=False) is None
    assert compute_next_run_text(trigger_mode="manual", schedule_time="08:30", range_start="08:00", enabled=True) is None

    # 2. Isolated WorkflowService
    wf_service = WorkflowService()
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)
    monkeypatch.setattr(wf_service, "_build_client", lambda _acc: _FakeInspectClient())

    client, headers = _FakeAuthFixture.build_client()

    # 3. Live monitor rule preview (no save required)
    prev_ok = client.post(
        "/api/workflows/test-monitor-preview",
        json={
            "monitor_config": {
                "keywords": r"积分[:：]\s*(\d+)",
                "exclude_keywords": "失败",
                "match_mode": "regex",
            },
            "sample_text": "签到成功，获得积分：256",
        },
        headers=headers,
    )
    assert prev_ok.status_code == 200
    assert prev_ok.json()["matched"] is True
    assert prev_ok.json()["match_info"]["group1"] == "256"

    prev_excl = client.post(
        "/api/workflows/test-monitor-preview",
        json={
            "monitor_config": {"keywords": "积分", "exclude_keywords": "失败", "match_mode": "contains"},
            "sample_text": "签到失败，积分不变",
        },
        headers=headers,
    )
    assert prev_excl.status_code == 200
    assert prev_excl.json()["matched"] is False

    # 4. Inspect target bot recent messages & buttons
    insp = client.post(
        "/api/workflows/inspect-target",
        json={"account_name": "acc_demo", "target": "@checkin_bot", "limit": 3},
        headers=headers,
    )
    assert insp.status_code == 200
    insp_data = insp.json()
    assert insp_data["buttons"] == ["📅 每日签到", "🎁 领取奖励", "查询余额"]
    assert len(insp_data["messages"]) == 2
    assert "当前积分：120" in insp_data["messages"][0]["text"]

    # 5. Create workflow with schedule_days + sanitized single-workflow export
    created = client.post(
        "/api/workflows",
        json={
            "name": "工作日签到",
            "category": "scheduled",
            "trigger_mode": "daily",
            "schedule_time": "08:15",
            "schedule_days": [0, 1, 2, 3, 4],
            "target_bot": "@checkin_bot",
            "account_names": ["secret_acc_1", "secret_acc_2"],
            "steps": [{"type": "click_button", "button_text": "每日签到"}],
        },
        headers=headers,
    )
    assert created.status_code == 201
    wf_created = created.json()
    assert wf_created["schedule_days"] == [0, 1, 2, 3, 4]
    assert wf_created["next_run_at"] is not None

    exported = client.get(f"/api/workflows/{wf_created['id']}/export", headers=headers)
    assert exported.status_code == 200
    exp_json = exported.json()
    assert exp_json["account_names"] == ["*"]
    assert exp_json["schedule_days"] == [0, 1, 2, 3, 4]
    assert "id" not in exp_json
    assert "last_run" not in exp_json

    # 6. One-click legacy SignTask migration (scheduled + listen)
    fake_legacy_tasks = {
        "old_daily_sign": {
            "name": "old_daily_sign",
            "execution_mode": "range",
            "range_start": "08:00",
            "range_end": "09:00",
            "account_names": ["acc_1"],
            "chats": [
                {
                    "chat_id": "@old_bot",
                    "actions": [
                        {"action": 1, "text": "/checkin"},
                        {"action": 3, "text": "立即签到"},
                        {"action": 5},
                    ],
                }
            ],
        },
        "old_kw_listen": {
            "name": "old_kw_listen",
            "execution_mode": "listen",
            "account_names": ["acc_1"],
            "chats": [
                {
                    "chat_id": -100999888,
                    "actions": [
                        {
                            "action": 8,
                            "keywords": ["抢红包", "口令"],
                            "exclude_keywords": ["结束"],
                            "forward_to_chat_id": "me",
                            "notify_channel": "bark",
                            "continue_actions": [{"action": 1, "text": "参与"}],
                        }
                    ],
                }
            ],
        },
    }

    class _FakeSignTaskService:
        def get_task(self, task_name: str, account_name=None, aggregate=False):
            return fake_legacy_tasks.get(task_name)

    monkeypatch.setattr(st_mod, "get_sign_task_service", lambda: _FakeSignTaskService())

    mig_sched = client.post(
        "/api/workflows/migrate-legacy",
        json={"task_name": "old_daily_sign"},
        headers=headers,
    )
    assert mig_sched.status_code == 201
    ms = mig_sched.json()
    assert ms["category"] == "scheduled"
    assert ms["trigger_mode"] == "range"
    assert ms["target_bot"] == "@old_bot"
    assert [s["type"] for s in ms["steps"]] == ["send_message", "click_button", "verify_group"]

    mig_mon = client.post(
        "/api/workflows/migrate-legacy",
        json={"task_name": "old_kw_listen"},
        headers=headers,
    )
    assert mig_mon.status_code == 201
    mm = mig_mon.json()
    assert mm["category"] == "monitor"
    assert mm["trigger_mode"] == "monitor"
    assert "抢红包" in mm["monitor_config"]["keywords"]
    assert "结束" in mm["monitor_config"]["exclude_keywords"]
    assert [s["type"] for s in mm["steps"]] == ["forward_message", "push_notify", "send_message"]


@pytest.mark.asyncio
async def test_runtime_proxy_digest_health_and_workflow_log_delete(tmp_path, monkeypatch):
    import socket
    from backend.services import config as cfg_mod
    from backend.services import push_notifications as push_mod
    from backend.services import telegram as tg_mod
    from backend.services import workflows as wf_mod

    # 1. Isolate ConfigService & WorkflowService
    cfg_service = cfg_mod.ConfigService()
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.workdir = cfg_dir
    monkeypatch.setattr(cfg_mod, "_config_service", cfg_service)

    wf_service = WorkflowService()
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()

    # 2. Save digest + health check settings
    save_res = client.post(
        "/api/config/settings",
        json={
            "daily_digest_enabled": True,
            "daily_digest_time": "21:30",
            "account_health_check_enabled": True,
            "account_health_check_time": "07:15",
        },
        headers=headers,
    )
    assert save_res.status_code == 200
    got_cfg = client.get("/api/config/settings", headers=headers).json()
    assert got_cfg["daily_digest_enabled"] is True
    assert got_cfg["daily_digest_time"] == "21:30"
    assert got_cfg["account_health_check_enabled"] is True
    assert got_cfg["account_health_check_time"] == "07:15"

    # 3. Runtime status & manual release (Windows/Linux must report > 0 MB RSS)
    rt = client.get("/api/config/runtime-status", headers=headers)
    assert rt.status_code == 200
    assert rt.json()["rss_mb"] > 0
    rel = client.post("/api/config/runtime-release", headers=headers)
    assert rel.status_code == 200
    assert rel.json()["ok"] is True

    # 4. Proxy connectivity test (invalid scheme + real local TCP listener)
    bad_proxy = client.post(
        "/api/config/proxy/test",
        json={"proxy": "ftp://127.0.0.1:21"},
        headers=headers,
    )
    assert bad_proxy.status_code == 200
    assert bad_proxy.json()["ok"] is False

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        ok_proxy = client.post(
            "/api/config/proxy/test",
            json={"proxy": f"http://127.0.0.1:{port}"},
            headers=headers,
        )
        assert ok_proxy.status_code == 200
        assert ok_proxy.json()["ok"] is True
        assert ok_proxy.json()["latency_ms"] >= 1
    finally:
        sock.close()

    # 5. Seed a workflow history entry -> test daily digest & DELETE /api/logs/tasks/item
    wf_obj = wf_service.create_workflow(
        name="每日积分任务",
        category="scheduled",
        trigger_mode="daily",
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    today_iso = datetime.now(timezone.utc).isoformat()
    wf_service._save_history_entry(
        wf_obj["id"],
        {
            "run_id": "run_001",
            "state": "finished",
            "success": True,
            "total_accounts": 1,
            "success_count": 1,
            "failed_count": 0,
            "started_at": today_iso,
            "finished_at": today_iso,
            "account_results": [
                {
                    "account_name": "acc_1",
                    "status": "success",
                    "steps_completed": 1,
                    "steps_total": 1,
                    "error": "",
                    "extracted": "积分: 888",
                }
            ],
            "logs": ["[acc_1] 签到成功，积分: 888"],
        },
    )

    pushes: list[dict[str, Any]] = []

    async def _fake_push(settings, *, title, body, url="", channel_override=None):
        pushes.append({"title": title, "body": body})
        return True

    monkeypatch.setattr(push_mod, "send_system_notification", _fake_push)

    digest_res = client.post("/api/config/digest/send", headers=headers)
    assert digest_res.status_code == 200
    assert len(pushes) == 1
    assert "每日汇总" in pushes[0]["title"]
    assert "每日积分任务" in pushes[0]["body"]

    # Delete single workflow history log via unified route
    del_res = client.delete(
        "/api/logs/tasks/item",
        params={"account_name": "acc_1", "task_name": "每日积分任务", "created_at": today_iso},
        headers=headers,
    )
    assert del_res.status_code == 200
    assert wf_service.get_unified_history_logs(account_name="acc_1", limit=10) == []

    # 6. Scheduled account health check & expired alert
    class _FakeTgSvc:
        def list_accounts(self):
            return [{"name": "ok_acc"}, {"name": "dead_acc"}]

        async def check_account_status(self, name: str, timeout_seconds: float = 10.0):
            if name == "ok_acc":
                return {"ok": True, "status": "connected", "message": "ok"}
            return {"ok": False, "status": "invalid", "message": "AUTH_KEY_UNREGISTERED"}

    monkeypatch.setattr(tg_mod, "get_telegram_service", lambda: _FakeTgSvc())
    hc = await push_mod.run_account_health_check_and_alert({})
    assert hc["total"] == 2
    assert hc["ok"] == 1
    assert hc["failed"] == 1
    assert hc["alert_sent"] is True
    assert "账号失效告警" in pushes[-1]["title"]
    assert "dead_acc" in pushes[-1]["body"]


@pytest.mark.asyncio
async def test_security_headers_condition_node_quiet_hours_and_auto_retry(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod
    from backend.services.workflows import is_in_quiet_hours

    # 1. Security headers + ResetTOTPRequest (Optional import check)
    client, headers = _FakeAuthFixture.build_client()
    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("referrer-policy") == "same-origin"

    totp_res = client.post(
        "/api/auth/reset-totp",
        json={"username": "admin", "password": "wrong"},
    )
    assert totp_res.status_code in (401, 403)  # must not 500 NameError on Optional

    # 2. Quiet hours helper (normal & overnight)
    assert is_in_quiet_hours("01:00-06:00", now=datetime(2026, 12, 13, 3, 30)) is True
    assert is_in_quiet_hours("01:00-06:00", now=datetime(2026, 12, 13, 8, 0)) is False
    assert is_in_quiet_hours("23:00-07:00", now=datetime(2026, 12, 13, 23, 30)) is True
    assert is_in_quiet_hours("23:00-07:00", now=datetime(2026, 12, 13, 6, 59)) is True
    assert is_in_quiet_hours("23:00-07:00", now=datetime(2026, 12, 13, 12, 0)) is False

    # 3. WorkflowService with condition node + quiet_hours + retry_failed_after_minutes
    from backend.api.routes import workflows as wf_route_mod

    wf_service = WorkflowService()
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "workflows"))
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop_sync():
        return None

    monkeypatch.setattr(wf_route_mod, "_sync_all_runtime", _noop_sync)

    created = client.post(
        "/api/workflows",
        json={
            "name": "带条件与补跑的任务",
            "category": "monitor",
            "trigger_mode": "monitor",
            "retry_failed_after_minutes": 15,
            "monitor_config": {
                "keywords": "福利",
                "quiet_hours": "00:00-07:00",
            },
            "steps": [
                {
                    "type": "condition",
                    "operator": "contains",
                    "keywords": "已结束, 已过期",
                    "on_match": "stop_success",
                },
                {"type": "reply_message", "text": "参与", "quote_trigger": True},
            ],
        },
        headers=headers,
    )
    assert created.status_code == 201
    wf_obj = created.json()
    assert wf_obj["retry_failed_after_minutes"] == 15
    assert wf_obj["monitor_config"]["quiet_hours"] == "00:00-07:00"

    # Execute monitor trigger where message contains "已结束" -> condition stops early, reply_message NOT sent
    fake_client = _FakeMonitorActionClient()
    fake_msg = SimpleNamespace(
        id=55,
        text="本次福利活动已结束",
        caption=None,
        link="",
        chat=SimpleNamespace(id=-100123456, title="福利群", username="promo_group"),
        from_user=SimpleNamespace(id=1001, first_name="Bob", last_name="", username="bob", is_self=False, is_bot=False),
    )
    exec_res = await wf_service.execute_monitor_trigger(
        wf_obj["id"],
        account_name="acc_1",
        client=fake_client,
        message=fake_msg,
        match_info={"keyword": "福利", "match": "福利", "group1": "福利"},
    )
    assert exec_res["ok"] is True
    assert exec_res["completed"] == 1  # stopped after condition node
    assert fake_client.sent == []  # reply_message skipped!

    # Execute monitor trigger where message does NOT contain "已结束" -> reply_message IS sent
    fake_msg_ok = SimpleNamespace(
        id=56,
        text="福利活动进行中",
        caption=None,
        link="",
        chat=SimpleNamespace(id=-100123456, title="福利群", username="promo_group"),
        from_user=SimpleNamespace(id=1001, first_name="Bob", last_name="", username="bob", is_self=False, is_bot=False),
    )
    exec_res2 = await wf_service.execute_monitor_trigger(
        wf_obj["id"],
        account_name="acc_1",
        client=fake_client,
        message=fake_msg_ok,
        match_info={"keyword": "福利", "match": "福利", "group1": "福利"},
    )
    assert exec_res2["ok"] is True
    assert exec_res2["completed"] == 2
    assert len(fake_client.sent) == 1
    assert fake_client.sent[0][1] == "参与"


@pytest.mark.asyncio
async def test_security_hardening_totp_jwt_revocation_media_ssrf_and_ratelimit(tmp_path, monkeypatch):
    import pyotp
    from backend.core import auth as auth_core
    from backend.core.rate_limit import get_client_identifier
    from backend.core.security import hash_password
    from backend.models.user import User
    from backend.services import push_notifications as push_mod
    from backend.services import web_chat as wc_mod
    from backend.services import workflows as wf_mod

    # 1. Rate-limit X-Forwarded-For spoofing defense
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    public_req = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.9"),
        headers={"x-forwarded-for": "1.2.3.4"},
    )
    assert get_client_identifier(public_req) == "203.0.113.9"
    private_proxy_req = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "198.51.100.7"},
    )
    assert get_client_identifier(private_proxy_req) == "198.51.100.7"
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "false")
    assert get_client_identifier(private_proxy_req) == "127.0.0.1"

    # 2. SSRF metadata block in push notifications & proxy test
    assert push_mod._is_valid_url("http://169.254.169.254/latest/meta-data/") is False
    assert push_mod._is_valid_url("http://metadata.google.internal/computeMetadata/v1/") is False
    assert push_mod._is_valid_url("https://api.day.app/mykey/") is True

    client, headers = _FakeAuthFixture.build_client()
    ssrf_proxy = client.post(
        "/api/config/proxy/test",
        json={"proxy": "http://169.254.169.254:80"},
        headers=headers,
    )
    assert ssrf_proxy.status_code == 200
    assert ssrf_proxy.json()["ok"] is False
    assert "元数据" in ssrf_proxy.json()["message"]

    # 3. Retired WebChat media download / upload endpoints strictly blocked (410 Gone)
    svg_res = client.get(
        "/api/web-chat/media?account_name=a&chat_id=1&message_id=1",
        headers=headers,
    )
    assert svg_res.status_code == 410

    oversized = client.post(
        "/api/web-chat/send-media",
        data={"account_name": "a", "chat_id": "1"},
        files={"file": ("big.bin", b"0" * 16, "application/octet-stream")},
        headers=headers,
    )
    assert oversized.status_code == 410

    # 4. TOTP disable returns 200 (not 500) + password change revokes old JWT
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.core.database import Base, get_db
    from backend.main import app

    engine = create_engine(f"sqlite:///{tmp_path / 'sec_auth.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    totp_secret = pyotp.random_base32()
    with SessionLocal() as db:
        u = User(username="secadmin", password_hash=hash_password("OldPass123"), totp_secret=totp_secret)
        db.add(u)
        db.commit()
        old_hash = u.password_hash

    def _override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    old_overrides = dict(app.dependency_overrides)
    try:
        app.dependency_overrides.clear()
        app.dependency_overrides[get_db] = _override_db
        from fastapi.testclient import TestClient

        real_client = TestClient(app)
        old_tok = auth_core.create_access_token(data={"sub": "secadmin"}, password_hash=old_hash)
        old_headers = {"Authorization": f"Bearer {old_tok}"}

        # Disable TOTP must return 200 with DisableTOTPResponse and rotate token
        code = pyotp.TOTP(totp_secret).now()
        dis = real_client.post("/api/user/totp/disable", json={"totp_code": code}, headers=old_headers)
        assert dis.status_code == 200
        assert dis.json()["success"] is True
        rotated_tok = dis.json().get("access_token")
        assert rotated_tok and rotated_tok != old_tok
        assert real_client.get("/api/auth/me", headers=old_headers).status_code == 401
        old_tok = rotated_tok
        old_headers = {"Authorization": f"Bearer {old_tok}"}

        # Change password -> returns fresh token and invalidates old token immediately
        chg = real_client.put(
            "/api/user/password",
            json={"old_password": "OldPass123", "new_password": "NewPass456"},
            headers=old_headers,
        )
        assert chg.status_code == 200
        new_tok = chg.json()["access_token"]
        assert new_tok and new_tok != old_tok

        # Old JWT is now rejected with 401
        assert real_client.get("/api/auth/me", headers=old_headers).status_code == 401
        # New JWT works
        assert real_client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old_overrides)
        engine.dispose()

    # 5. Workflow duplicate preserves retry_failed_after_minutes & delete cancels pending retry
    wf_service = WorkflowService()
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_sec"))
    (tmp_path / "wf_sec").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)
    wf1 = wf_service.create_workflow(
        name="原任务",
        category="scheduled",
        trigger_mode="daily",
        retry_failed_after_minutes=15,
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    dup = wf_service.duplicate_workflow(wf1["id"])
    assert dup is not None
    assert dup["retry_failed_after_minutes"] == 15

    dummy_retry = asyncio.create_task(asyncio.sleep(300))
    wf_service._pending_retry_tasks[wf1["id"]] = dummy_retry
    assert wf_service.delete_workflow(wf1["id"]) is True
    await asyncio.sleep(0)
    assert dummy_retry.cancelled() is True


@pytest.mark.asyncio
async def test_multi_target_batch_and_switch_target_workflow(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod

    class _FakeMultiTargetClient:
        def __init__(self):
            self.start_count = 0
            self.stop_count = 0
            self.sent: list[tuple[Any, str]] = []
            self._msg_id = 100
            self._chat_ids = {
                "bot_a": 1001,
                "bot_b": 1002,
                "bot_c": 1003,
            }
            self._replies = {
                1001: "签到成功，当前积分: 100",
                1002: "系统维护失败",
                1003: "签到成功，当前积分: 300",
            }

        async def __aenter__(self):
            await self.start()
            return self

        async def __aexit__(self, exc_type, exc, tb):
            await self.stop()
            return False

        async def start(self):
            self.start_count += 1

        async def stop(self):
            self.stop_count += 1

        async def get_chat(self, peer):
            key = str(peer).lstrip("@").lower()
            cid = self._chat_ids.get(key, 1099)
            return SimpleNamespace(id=cid, username=key, title=key)

        async def send_message(self, chat_id, text, **kwargs):
            self._msg_id += 1
            if chat_id == 1002 and text == "/checkin":
                raise RuntimeError("bot_b timeout")
            self.sent.append((chat_id, text))
            return SimpleNamespace(id=self._msg_id, text=text)

        async def get_chat_history(self, chat_id, limit=5):
            txt = self._replies.get(chat_id, "ok")
            yield SimpleNamespace(
                id=self._msg_id + 1,
                text=txt,
                caption="",
                from_user=SimpleNamespace(id=chat_id, is_self=False, is_bot=True),
                outgoing=False,
            )

    fake_client = _FakeMultiTargetClient()
    wf_service = WorkflowService(client_factory=lambda _acc: fake_client)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_multi"))
    (tmp_path / "wf_multi").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()

    # 1. Create multi-target batch workflow via API
    create_res = client.post(
        "/api/workflows",
        json={
            "name": "多目标批量签到",
            "category": "scheduled",
            "trigger_mode": "daily",
            "target_bots": ["@bot_a", "https://t.me/bot_b", "@bot_c", "@BOT_A"],
            "target_interval": "0",
            "continue_on_target_error": True,
            "account_names": ["acc1"],
            "steps": [
                {"type": "send_message", "text": "/checkin", "wait_reply_seconds": 0},
                {
                    "type": "check_result",
                    "success_keywords": "签到成功",
                    "failure_keywords": "失败",
                    "extract_regex": r"积分[:：]\s*(\d+)",
                    "wait_timeout": 1,
                },
            ],
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    wf = create_res.json()
    assert wf["target_bot"] == "@bot_a"
    assert wf["target_bots"] == ["@bot_a", "https://t.me/bot_b", "@bot_c"]
    assert wf["target_interval"] == "0"
    assert wf["continue_on_target_error"] is True

    # 2. Export & duplicate preserve multi-target fields
    exported = wf_service.export_single_workflow(wf["id"])
    assert exported is not None
    assert exported["target_bots"] == ["@bot_a", "https://t.me/bot_b", "@bot_c"]
    assert exported["target_interval"] == "0"
    assert exported["continue_on_target_error"] is True

    dup = wf_service.duplicate_workflow(wf["id"])
    assert dup is not None
    assert dup["target_bots"] == ["@bot_a", "https://t.me/bot_b", "@bot_c"]

    # 3. Execute batch multi-target workflow: middle target fails, others still succeed
    logs: list[str] = []
    ok, err_msg, completed, extracted = await wf_service._execute_for_account(
        account_name="acc1",
        workflow=wf,
        steps=wf["steps"],
        log_fn=logs.append,
    )
    assert fake_client.start_count == 1
    assert fake_client.stop_count == 1
    assert ok is False  # 1 of 3 failed
    assert "2/3 目标成功" in err_msg
    assert (1001, "/checkin") in fake_client.sent
    assert (1003, "/checkin") in fake_client.sent
    assert "@bot_a: 100" in extracted
    assert "@bot_c: 300" in extracted

    # 4. Execute switch_target chained workflow (different bots in one workflow)
    fake_client.sent.clear()
    chain_wf = wf_service.create_workflow(
        name="多Bot串联",
        category="workflow",
        trigger_mode="manual",
        target_bot="@bot_a",
        account_names=["acc1"],
        steps=[
            {"type": "send_message", "text": "/step_a", "wait_reply_seconds": 0},
            {"type": "switch_target", "target": "@bot_c", "auto_start": True, "wait_reply_seconds": 0},
            {"type": "send_message", "text": "/step_c", "wait_reply_seconds": 0},
        ],
    )
    chain_logs: list[str] = []
    ok2, err2, completed2, _ = await wf_service._execute_for_account(
        account_name="acc1",
        workflow=chain_wf,
        steps=chain_wf["steps"],
        log_fn=chain_logs.append,
    )
    assert ok2 is True, err2
    assert completed2 == 3
    assert fake_client.sent == [
        (1001, "/step_a"),
        (1003, "/start"),
        (1003, "/step_c"),
    ]

    # 5. Legacy multi-chat SignTask migration inserts switch_target between chats
    migrated = wf_service.migrate_legacy_sign_task(
        {
            "name": "old_multi_chat",
            "execution_mode": "fixed",
            "sign_at": "0 8 * * *",
            "account_names": ["acc1"],
            "chats": [
                {
                    "chat_id": -100111,
                    "actions": [{"action": 1, "text": "/sign1"}],
                },
                {
                    "chat_id": -100222,
                    "actions": [{"action": 1, "text": "/sign2"}],
                },
            ],
        }
    )
    assert migrated["target_bot"] == "-100111"
    assert migrated["target_bots"] == ["-100111"]
    step_types = [s["type"] for s in migrated["steps"]]
    assert step_types == ["send_message", "switch_target", "send_message"]
    assert migrated["steps"][1]["target"] == "-100222"
    assert migrated["steps"][2].get("target", "") == ""


@pytest.mark.asyncio
async def test_ai_generate_workflow_llm_and_local_fallback(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod

    # 1. Local heuristic fallback (when no AI key is configured)
    wf_local = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_local, "_workflows_dir", lambda: (tmp_path / "wf_ai_local"))
    (tmp_path / "wf_ai_local").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_local)

    client, headers = _FakeAuthFixture.build_client()

    # 1a. Multi-bot scheduled check-in with weekdays & verify & extract points
    r1 = client.post(
        "/api/workflows/ai-generate",
        json={
            "prompt": "每周一三五早上 8:30 给 @emby_bot 和 @cloud_bot 点击「签到」并过验证，检查包含签到成功并提取积分",
            "preferred_category": "scheduled",
        },
        headers=headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["mode"] == "local"
    assert d1["draft"]["category"] == "scheduled"
    assert d1["draft"]["trigger_mode"] == "daily"
    assert d1["draft"]["schedule_time"] == "08:30"
    assert d1["draft"]["schedule_days"] == [0, 2, 4]
    assert d1["draft"]["target_bots"] == ["@emby_bot", "@cloud_bot"]
    step_types_1 = [s["type"] for s in d1["draft"]["steps"]]
    assert "click_button" in step_types_1
    assert "verify_group" in step_types_1
    assert "check_result" in step_types_1

    # 1b. Monitor keywords with exclude + forward + push
    r2 = client.post(
        "/api/workflows/ai-generate",
        json={
            "prompt": "监控 @promo_group 群里出现 抽奖、红包、兑换码 时，排除广告，自动转发到收藏夹并推送通知",
        },
        headers=headers,
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["draft"]["category"] == "monitor"
    assert d2["draft"]["trigger_mode"] == "monitor"
    assert "抽奖" in d2["draft"]["monitor_config"]["keywords"]
    assert "广告" in d2["draft"]["monitor_config"]["exclude_keywords"]
    assert [s["type"] for s in d2["draft"]["steps"]] == ["forward_message", "push_notify"]

    # 1c. Chained multi-bot with random window inserts switch_target
    r3 = client.post(
        "/api/workflows/ai-generate",
        json={
            "prompt": "每天 08:00-09:30 随机时段，先给 @bot_a 发送 /checkin，再切到 @bot_b 点击「领奖励」",
        },
        headers=headers,
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["draft"]["trigger_mode"] == "range"
    assert d3["draft"]["range_start"] == "08:00"
    assert d3["draft"]["range_end"] == "09:30"
    assert d3["draft"]["target_bots"] == ["@bot_a"]
    assert any(s["type"] == "switch_target" and s["target"] == "@bot_b" for s in d3["draft"]["steps"])

    # 2. LLM AI path (with fenced JSON output from model)
    class _FakeLLMWorkflowTools:
        async def get_reply(self, system_prompt: str, user_prompt: str) -> str:
            return """```json
{
  "name": "双Bot智能签到",
  "category": "scheduled",
  "trigger_mode": "daily",
  "schedule_time": "09:15",
  "target_bots": ["@alpha_bot", "@beta_bot"],
  "auto_start_target": true,
  "steps": [
    {"type": "click_button", "button_text": "每日签到"},
    {"type": "check_result", "success_keywords": "签到成功"}
  ],
  "summary": "每天 09:15 依次为两个机器人点击每日签到并核验结果"
}
```"""

    wf_ai = WorkflowService(ai_tools_factory=lambda: _FakeLLMWorkflowTools())
    monkeypatch.setattr(wf_ai, "_workflows_dir", lambda: (tmp_path / "wf_ai_llm"))
    (tmp_path / "wf_ai_llm").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_ai)

    r4 = client.post(
        "/api/workflows/ai-generate",
        json={"prompt": "每天九点十五帮我去两个机器人点签到"},
        headers=headers,
    )
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["mode"] == "ai"
    assert d4["draft"]["name"] == "双Bot智能签到"
    assert d4["draft"]["schedule_time"] == "09:15"
    assert d4["draft"]["target_bots"] == ["@alpha_bot", "@beta_bot"]
    assert d4["draft"]["auto_start_target"] is True
    assert len(d4["draft"]["edges"]) == 2


@pytest.mark.asyncio
async def test_conversational_nl_edit_workflow_local_and_llm(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_nl_edit"))
    (tmp_path / "wf_nl_edit").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()
    created = client.post(
        "/api/workflows",
        json={
            "name": "主力签到",
            "category": "scheduled",
            "trigger_mode": "daily",
            "schedule_time": "08:00",
            "target_bots": ["@bot_a"],
            "steps": [{"type": "click_button", "button_text": "签到"}],
        },
        headers=headers,
    )
    assert created.status_code == 201
    wf_id = created.json()["id"]

    # 1. Change time + add target bot + append push notification in one natural sentence
    e1 = client.post(
        f"/api/workflows/{wf_id}/nl-edit",
        json={"prompt": "改成每天 09:30 执行，再加一个目标 @cloud_bot，最后加一步推送通知"},
        headers=headers,
    )
    assert e1.status_code == 200
    body1 = e1.json()
    assert body1["mode"] == "local"
    assert body1["applied"] is True
    assert body1["workflow"]["schedule_time"] == "09:30"
    assert body1["workflow"]["target_bots"] == ["@bot_a", "@cloud_bot"]
    assert [s["type"] for s in body1["workflow"]["steps"]] == ["click_button", "push_notify"]

    # 2. Pause + delete last step
    e2 = client.post(
        f"/api/workflows/{wf_id}/nl-edit",
        json={"prompt": "暂停任务并删除最后一步"},
        headers=headers,
    )
    assert e2.status_code == 200
    body2 = e2.json()
    assert body2["workflow"]["enabled"] is False
    assert [s["type"] for s in body2["workflow"]["steps"]] == ["click_button"]

    # 3. Unrecognized instruction returns clean 422 guidance
    e_bad = client.post(
        f"/api/workflows/{wf_id}/nl-edit",
        json={"prompt": "随便聊聊天气"},
        headers=headers,
    )
    assert e_bad.status_code == 422

    # 4. LLM-powered edit preserves workflow ID and applies structured changes
    class _FakeLLMEditor:
        async def get_reply(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps(
                {
                    "name": "主力智能签到",
                    "category": "scheduled",
                    "trigger_mode": "range",
                    "range_start": "08:15",
                    "range_end": "09:45",
                    "target_bots": ["@bot_a", "@cloud_bot"],
                    "enabled": True,
                    "steps": [
                        {"type": "click_button", "button_text": "签到"},
                        {"type": "verify_group", "use_ai": True},
                    ],
                    "change_summary": "已改为 08:15-09:45 随机时段并补充智能过验证",
                },
                ensure_ascii=False,
            )

    wf_service._ai_tools_factory = lambda: _FakeLLMEditor()
    e3 = client.post(
        f"/api/workflows/{wf_id}/nl-edit",
        json={"prompt": "帮我改成早上八点一刻到九点四十五随机并加上过验证"},
        headers=headers,
    )
    assert e3.status_code == 200
    body3 = e3.json()
    assert body3["mode"] == "ai"
    assert body3["workflow"]["id"] == wf_id
    assert body3["workflow"]["trigger_mode"] == "range"
    assert body3["workflow"]["range_start"] == "08:15"
    assert [s["type"] for s in body3["workflow"]["steps"]] == ["click_button", "verify_group"]


@pytest.mark.asyncio
async def test_validate_health_retry_failed_daily_stats_and_scheduled_vars(tmp_path, monkeypatch):
    from datetime import timedelta
    from backend.api.routes import logs as logs_route_mod
    from backend.api.routes import workflows as wf_route_mod
    from backend.services import config as cfg_mod
    from backend.services import push_notifications as push_mod
    from backend.services import workflows as wf_mod

    # 1. Isolate ConfigService & WorkflowService
    cfg_service = cfg_mod.ConfigService()
    cfg_dir = tmp_path / "cfg_iter2"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.workdir = cfg_dir
    monkeypatch.setattr(cfg_mod, "_config_service", cfg_service)

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_iter2"))
    (tmp_path / "wf_iter2").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_discover_all_accounts", lambda: ["acc_ok", "acc_bad"])
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop_sync():
        return None

    monkeypatch.setattr(wf_route_mod, "_sync_all_runtime", _noop_sync)

    client, headers = _FakeAuthFixture.build_client()

    # 2. Pre-flight health check: detects missing target + invalid regex + missing AI/push warnings
    bad_wf = wf_service.create_workflow(
        name="不完整任务",
        category="scheduled",
        trigger_mode="daily",
        account_names=["acc_ok", "acc_missing"],
        steps=[
            {"type": "check_result", "extract_regex": r"\d+"},
            {"type": "ai_reply", "prompt": "总结", "action": "push"},
            {"type": "push_notify", "title": "T", "body": "{account}"},
        ],
    )
    # Simulate a corrupted/hand-edited regex on disk so pre-flight catches it too
    store_path = wf_service._store_path()
    store_data = json.loads(store_path.read_text(encoding="utf-8"))
    for wf_entry in store_data["workflows"]:
        if wf_entry["id"] == bad_wf["id"]:
            wf_entry["steps"][0]["extract_regex"] = "[unclosed("
    store_path.write_text(json.dumps(store_data, ensure_ascii=False), encoding="utf-8")
    val_bad = client.post(f"/api/workflows/{bad_wf['id']}/validate", headers=headers)
    assert val_bad.status_code == 200
    rep_bad = val_bad.json()
    assert rep_bad["ok"] is False
    levels = [c["level"] for c in rep_bad["checks"]]
    titles = " | ".join(c["title"] for c in rep_bad["checks"])
    assert "error" in levels
    assert "warning" in levels
    assert "缺少目标" in titles
    assert "提取正则无效" in titles
    assert "未配置 AI API Key" in titles
    assert "未配置通知推送渠道" in titles

    # Healthy workflow passes pre-flight with ok=True
    good_wf = wf_service.create_workflow(
        name="健康签到任务",
        category="scheduled",
        trigger_mode="daily",
        account_names=["acc_ok"],
        target_bots=["@healthy_bot"],
        steps=[{"type": "send_message", "text": "/checkin"}],
    )
    val_good = client.post(f"/api/workflows/{good_wf['id']}/validate", headers=headers)
    assert val_good.status_code == 200
    assert val_good.json()["ok"] is True

    # 3. Retry-failed endpoint: 400 when no failed accounts, retries ONLY failed accounts when present
    no_fail = client.post(f"/api/workflows/{good_wf['id']}/run/retry-failed", headers=headers)
    assert no_fail.status_code == 400

    today_iso = datetime.now().strftime("%Y-%m-%dT09:00:00+00:00")
    yesterday_iso = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT09:00:00+00:00")
    # Save older run first, then latest run (today) so history[0] is today's run with acc_bad failed
    wf_service._save_history_entry(
        good_wf["id"],
        {
            "run_id": "run_yest",
            "state": "finished",
            "success": True,
            "total_accounts": 1,
            "success_count": 1,
            "failed_count": 0,
            "started_at": yesterday_iso,
            "finished_at": yesterday_iso,
            "account_results": [
                {"account_name": "acc_ok", "status": "success", "steps_completed": 1, "steps_total": 1, "error": ""},
            ],
            "logs": ["[acc_ok] ok"],
        },
    )
    wf_service._save_history_entry(
        good_wf["id"],
        {
            "run_id": "run_prev",
            "state": "finished",
            "success": False,
            "total_accounts": 2,
            "success_count": 1,
            "failed_count": 1,
            "started_at": today_iso,
            "finished_at": today_iso,
            "account_results": [
                {"account_name": "acc_ok", "status": "success", "steps_completed": 1, "steps_total": 1, "error": ""},
                {"account_name": "acc_bad", "status": "failed", "steps_completed": 0, "steps_total": 1, "error": "timeout"},
            ],
            "logs": ["[acc_bad] timeout"],
        },
    )

    retried_calls: list[tuple[str, list[str] | None]] = []

    async def _fake_start_run(wf_id: str, account_names=None):
        retried_calls.append((wf_id, account_names))
        return {"workflow_id": wf_id, "run_id": "run_retry", "state": "running", "total_accounts": len(account_names or [])}

    monkeypatch.setattr(wf_service, "start_workflow_run", _fake_start_run)
    retry_res = client.post(f"/api/workflows/{good_wf['id']}/run/retry-failed", headers=headers)
    assert retry_res.status_code == 200
    assert retried_calls == [(good_wf["id"], ["acc_bad"])]

    # 4. GET /api/logs/stats/daily?days=7 aggregates real workflow + sign-task counts accurately
    class _EmptySignTaskSvc:
        def get_filtered_history_logs(self, limit=1000):
            return []

    monkeypatch.setattr(logs_route_mod, "get_sign_task_service", lambda: _EmptySignTaskSvc())
    stats_res = client.get("/api/logs/stats/daily?days=7", headers=headers)
    assert stats_res.status_code == 200
    daily = stats_res.json()
    assert len(daily) == 7
    by_date = {d["date"]: d for d in daily}
    today_key = datetime.now().strftime("%Y-%m-%d")
    yest_key = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    assert by_date[today_key]["success"] == 1
    assert by_date[today_key]["failed"] == 1
    assert by_date[today_key]["total"] == 2
    assert by_date[yest_key]["success"] == 1
    assert by_date[yest_key]["failed"] == 0

    # 5. Scheduled trigger_vars interpolation in push_notify & 2-arg AITools.get_reply fix in ai_reply
    captured_pushes: list[dict[str, str]] = []

    async def _cap_push(settings, *, title, body, url="", channel_override=None):
        captured_pushes.append({"title": title, "body": body})
        return True

    monkeypatch.setattr(push_mod, "send_system_notification", _cap_push)

    ai_calls: list[tuple[str, str]] = []

    class _TwoArgAITools:
        async def get_reply(self, prompt: str, query: str) -> str:
            ai_calls.append((prompt, query))
            return f"AI摘要:{query}"

    wf_service._ai_tools_factory = lambda: _TwoArgAITools()

    ctx = {
        "account_name": "acc_ok",
        "current_chat_id": 12345,
        "current_bot_username": "healthy_bot",
        "current_start_param": None,
        "last_sent_msg_id": 0,
        "last_callback_answer": "",
        "extracted": "积分 128",
        "trigger_vars": {
            "account": "acc_ok",
            "workflow": "健康签到任务",
            "target": "@healthy_bot",
            "chat_title": "HealthyBot",
            "date": today_key,
            "time": "09:00:00",
            "last_reply": "签到成功，获得 128 积分",
            "text": "签到成功，获得 128 积分",
            "extracted": "积分 128",
        },
    }
    step_logs: list[str] = []
    await wf_service._execute_step(
        client=SimpleNamespace(),
        step={
            "type": "push_notify",
            "title": "{workflow} ({account})",
            "body": "目标:{target} 结果:{extracted} 回复:{last_reply}",
            "include_url": False,
        },
        ctx=ctx,
        log_fn=step_logs.append,
    )
    assert len(captured_pushes) == 1
    assert captured_pushes[0]["title"] == "健康签到任务 (acc_ok)"
    assert "@healthy_bot" in captured_pushes[0]["body"]
    assert "积分 128" in captured_pushes[0]["body"]

    await wf_service._execute_step(
        client=SimpleNamespace(),
        step={
            "type": "ai_reply",
            "prompt": "提取重点",
            "action": "push",
        },
        ctx=ctx,
        log_fn=step_logs.append,
    )
    assert len(ai_calls) == 1
    assert ai_calls[0][0] == "提取重点"
    assert "签到成功" in ai_calls[0][1]
    assert captured_pushes[-1]["body"].startswith("AI摘要:")


@pytest.mark.asyncio
async def test_workflow_template_gallery_and_instantiation(tmp_path, monkeypatch):
    from backend.api.routes import workflows as wf_route_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_tpl"))
    (tmp_path / "wf_tpl").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop_sync():
        return None

    monkeypatch.setattr(wf_route_mod, "_sync_all_runtime", _noop_sync)
    client, headers = _FakeAuthFixture.build_client()

    res = client.get("/api/workflows/templates", headers=headers)
    assert res.status_code == 200
    tpls = res.json()
    assert len(tpls) >= 8
    ids = {t["id"] for t in tpls}
    assert {"daily_bot_checkin", "captcha_checkin_notify", "monitor_keyword_forward", "monitor_grab_code"} <= ids

    # Instantiate scheduled template with custom targets
    c1 = client.post(
        "/api/workflows/from-template/daily_bot_checkin",
        json={"name": "我的Emby签到", "target_bots": ["@emby1_bot", "@emby2_bot"]},
        headers=headers,
    )
    assert c1.status_code == 201
    wf1 = c1.json()
    assert wf1["name"] == "我的Emby签到"
    assert wf1["category"] == "scheduled"
    assert wf1["target_bots"] == ["@emby1_bot", "@emby2_bot"]
    assert wf1["auto_start_target"] is True
    assert [s["type"] for s in wf1["steps"]] == ["click_button", "check_result"]

    # Instantiate monitor template with custom keywords
    c2 = client.post(
        "/api/workflows/from-template/monitor_keyword_forward",
        json={"keywords": "内测码, 抽奖"},
        headers=headers,
    )
    assert c2.status_code == 201
    wf2 = c2.json()
    assert wf2["trigger_mode"] == "monitor"
    assert wf2["monitor_config"]["keywords"] == "内测码, 抽奖"

    # Nonexistent template -> 404
    c404 = client.post("/api/workflows/from-template/does_not_exist", json={}, headers=headers)
    assert c404.status_code == 404


@pytest.mark.asyncio
async def test_http_request_node_ssrf_guard_and_variable_passing(tmp_path, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from backend.utils.url_safety import extract_json_path, is_safe_outbound_url

    # 1. Shared SSRF guard + JSON path extractor checks
    assert is_safe_outbound_url("http://169.254.169.254/latest/meta-data/") is False
    assert is_safe_outbound_url("http://169.254.10.20/test") is False
    assert is_safe_outbound_url("ftp://example.com/a") is False
    assert is_safe_outbound_url("https://api.example.com/hook") is True
    assert extract_json_path({"data": {"items": [{"code": "VIP-99"}]}}, "data.items.0.code") == "VIP-99"

    # 2. Spin up a tiny local HTTP test server
    received: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            received.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": raw})
            resp = json.dumps({"ok": True, "data": {"ticket": "TKT-2026"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        monkeypatch.setenv("APP_BLOCK_PRIVATE_WEBHOOKS", "false")
        wf_service = WorkflowService(ai_tools_factory=lambda: None)
        monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_http"))
        (tmp_path / "wf_http").mkdir(parents=True, exist_ok=True)

        # Normalize rejects SSRF metadata URL
        with pytest.raises(ValueError, match="云元数据"):
            wf_service.create_workflow(
                name="恶意URL",
                steps=[{"type": "http_request", "method": "GET", "url": "http://169.254.169.254/latest/"}],
            )

        # Execute http_request with template vars + JSON path extraction -> downstream variable
        ctx = {
            "account_name": "acc_demo",
            "extracted_values": ["88积分"],
            "trigger_vars": {
                "account": "acc_demo",
                "points": "88",
                "extracted": "88积分",
            },
        }
        logs: list[str] = []
        await wf_service._execute_step(
            client=SimpleNamespace(),
            step={
                "type": "http_request",
                "method": "POST",
                "url": f"http://127.0.0.1:{port}/report/{{account}}",
                "headers": "Authorization: Bearer secret_tok",
                "body": '{"acc": "{account}", "pts": "{points}"}',
                "extract_path": "data.ticket",
                "save_as": "ticket_id",
                "expect_status": "2xx",
            },
            ctx=ctx,
            log_fn=logs.append,
        )
        assert len(received) == 1
        assert received[0]["path"] == "/report/acc_demo"
        assert received[0]["auth"] == "Bearer secret_tok"
        assert json.loads(received[0]["body"]) == {"acc": "acc_demo", "pts": "88"}
        assert ctx["trigger_vars"]["http_status"] == "200"
        assert ctx["trigger_vars"]["ticket_id"] == "TKT-2026"
        assert "TKT-2026" in ctx["trigger_vars"]["extracted"]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.asyncio
async def test_points_ledger_streaks_delta_and_csv_export(tmp_path, monkeypatch):
    from datetime import timedelta
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_ledger"))
    (tmp_path / "wf_ledger").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    wf = wf_service.create_workflow(
        name="=EvilTaskName",
        category="scheduled",
        trigger_mode="daily",
        target_bots=["@pts_bot"],
        steps=[{"type": "send_message", "text": "/checkin"}],
    )

    today = datetime.now()
    for offset, pts in [(2, "100 积分"), (1, "115 积分"), (0, "132.5 积分")]:
        iso = (today - timedelta(days=offset)).strftime("%Y-%m-%dT08:00:00+00:00")
        wf_service._save_history_entry(
            wf["id"],
            {
                "run_id": f"r_{offset}",
                "state": "finished",
                "success": True,
                "total_accounts": 1,
                "success_count": 1,
                "failed_count": 0,
                "started_at": iso,
                "finished_at": iso,
                "account_results": [
                    {
                        "account_name": "acc_gold",
                        "status": "success",
                        "steps_completed": 1,
                        "steps_total": 1,
                        "error": "",
                        "extracted": pts,
                    }
                ],
                "logs": [f"获得 {pts}"],
            },
        )

    client, headers = _FakeAuthFixture.build_client()
    res = client.get("/api/logs/ledger", headers=headers)
    assert res.status_code == 200
    rows = res.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["account_name"] == "acc_gold"
    assert row["latest_raw"] == "132.5 积分"
    assert row["latest_num"] == 132.5
    assert row["previous_num"] == 115.0
    assert row["delta"] == 17.5
    assert row["streak_days"] == 3
    assert row["success_runs"] == 3
    assert len(row["recent_points"]) == 3

    # Account filter mismatch returns empty list
    res_other = client.get("/api/logs/ledger?account_name=other_acc", headers=headers)
    assert res_other.status_code == 200
    assert res_other.json() == []

    # CSV export includes UTF-8 BOM and escapes leading '=' formula injection
    csv_res = client.get("/api/logs/ledger/export", headers=headers)
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers.get("content-type", "")
    body_text = csv_res.content.decode("utf-8-sig")
    assert "'=EvilTaskName" in body_text
    assert "132.5 积分" in body_text
    assert "+17.5" in body_text


@pytest.mark.asyncio
async def test_account_tags_batch_update_and_workflow_tag_binding(tmp_path, monkeypatch):
    from backend.api.routes import accounts as acc_route_mod
    from backend.services import workflows as wf_mod
    from backend.utils import tg_session as sess_mod

    # Isolate account store JSON in tmp_path
    store_file = tmp_path / "account_store.json"
    monkeypatch.setattr(sess_mod, "_account_store_path", lambda: store_file)
    sess_mod.set_account_profile("acc_a", remark="A", tags=["Emby", "主力"])
    sess_mod.set_account_profile("acc_b", remark="B", tags=["小号"])
    sess_mod.set_account_profile("acc_c", remark="C", tags=["Emby"])

    assert sess_mod.get_accounts_by_tag("emby") == ["acc_a", "acc_c"]

    # Fake TelegramService for batch-tags endpoint
    class _FakeAccSvc:
        def list_accounts(self, force_refresh: bool = False):
            return [
                {"name": n, **sess_mod.get_account_profile(n)}
                for n in ("acc_a", "acc_b", "acc_c")
            ]

    monkeypatch.setattr(acc_route_mod, "get_telegram_service", lambda: _FakeAccSvc())
    client, headers = _FakeAuthFixture.build_client()

    # Batch add tag 'VIP' to acc_a and acc_b
    b1 = client.post(
        "/api/accounts/batch-tags",
        json={"account_names": ["acc_a", "acc_b"], "tags": ["VIP"], "mode": "add"},
        headers=headers,
    )
    assert b1.status_code == 200
    assert b1.json()["updated"] == 2
    assert "VIP" in sess_mod.get_account_profile("acc_b")["tags"]

    # Batch remove tag '小号' from acc_b
    b2 = client.post(
        "/api/accounts/batch-tags",
        json={"account_names": ["acc_b"], "tags": ["小号"], "mode": "remove"},
        headers=headers,
    )
    assert b2.status_code == 200
    assert "小号" not in sess_mod.get_account_profile("acc_b")["tags"]

    # Workflow bound to @tag:Emby resolves dynamically to acc_a & acc_c
    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_tags"))
    (tmp_path / "wf_tags").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_discover_all_accounts", lambda: ["acc_a", "acc_b", "acc_c"])
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    wf = wf_service.create_workflow(
        name="Emby分组签到",
        category="scheduled",
        trigger_mode="daily",
        account_names=["@tag:Emby"],
        target_bots=["@emby_bot"],
        steps=[{"type": "click_button", "button_text": "签到"}],
    )
    assert wf["account_names"] == ["@tag:Emby"]
    assert wf_service._resolve_execution_accounts(wf) == ["acc_a", "acc_c"]

    health = wf_service.validate_workflow_health(wf["id"])
    assert health["ok"] is True
    assert any("关联账号就绪 (2 个)" in c["title"] for c in health["checks"])

    # Empty tag group produces warning in pre-flight check
    wf_empty = wf_service.create_workflow(
        name="空分组",
        account_names=["@tag:NonExistentGroup"],
        target_bots=["@emby_bot"],
        steps=[{"type": "click_button", "button_text": "签到"}],
    )
    h_empty = wf_service.validate_workflow_health(wf_empty["id"])
    assert any(c["level"] == "warning" and "暂无匹配账号" in c["title"] for c in h_empty["checks"])


@pytest.mark.asyncio
async def test_workflow_dry_run_simulator_scheduled_and_monitor(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: (tmp_path / "wf_dryrun"))
    (tmp_path / "wf_dryrun").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_discover_all_accounts", lambda: ["acc_sim"])
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()

    # 1. Scheduled workflow: check_result extracts {pts} -> push_notify renders {pts} & {account}
    wf = wf_service.create_workflow(
        name="模拟签到",
        category="scheduled",
        trigger_mode="daily",
        target_bots=["@sim_bot"],
        steps=[
            {"type": "click_button", "button_text": "签到"},
            {
                "type": "check_result",
                "success_keywords": "签到成功",
                "failure_keywords": "失败",
                "extract_regex": r"(\d+)\s*积分",
                "save_as": "pts",
            },
            {
                "type": "push_notify",
                "title": "打卡 {account}",
                "body": "获得 {pts} 分，目标 {target}",
            },
        ],
    )

    r1 = client.post(
        f"/api/workflows/{wf['id']}/dry-run",
        json={"sample_reply": "签到成功，获得 99 积分！", "account_name": "acc_sim"},
        headers=headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["final_vars"]["pts"] == "99"
    assert d1["steps"][1]["status"] == "pass"
    assert "获得 99 分" in d1["steps"][2]["rendered_preview"]
    assert "@sim_bot" in d1["steps"][2]["rendered_preview"]

    # Failure sample halts downstream push_notify
    r_fail = client.post(
        f"/api/workflows/{wf['id']}/dry-run",
        json={"sample_reply": "操作失败，今日上限"},
        headers=headers,
    )
    assert r_fail.status_code == 200
    df = r_fail.json()
    assert df["ok"] is False
    assert df["steps"][1]["status"] == "error"
    assert df["steps"][2]["status"] == "skipped"

    # 2. Monitor workflow: regex group1 capture flows into reply_message
    mon_wf = wf_service.create_workflow(
        name="监控口令",
        category="monitor",
        trigger_mode="monitor",
        monitor_config={"keywords": r"口令[:：]\s*(\S+)", "match_mode": "regex"},
        steps=[{"type": "reply_message", "text": "抢 {group1}"}],
    )
    rm = client.post(
        f"/api/workflows/{mon_wf['id']}/dry-run",
        json={"sample_reply": "发福利啦 口令：PULSE888"},
        headers=headers,
    )
    assert rm.status_code == 200
    dm = rm.json()
    assert dm["triggered"] is True
    assert dm["steps"][0]["rendered_preview"] == "抢 PULSE888"


@pytest.mark.asyncio
async def test_web_chat_quick_snippets_crud(tmp_path, monkeypatch):
    del tmp_path, monkeypatch
    client, headers = _FakeAuthFixture.build_client()

    # Retired WebChat snippets endpoints must return 410 Gone
    assert client.get("/api/web-chat/snippets", headers=headers).status_code == 410
    assert (
        client.post(
            "/api/web-chat/snippets",
            json={"label": "查余额", "text": "/my_balance"},
            headers=headers,
        ).status_code
        == 410
    )
    assert client.delete("/api/web-chat/snippets/def_start", headers=headers).status_code == 410


@pytest.mark.asyncio
async def test_config_snapshots_rollback_security_and_task_logs_csv_export(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.api.routes import logs as logs_route_mod
    from backend.services import config as cfg_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import sign_tasks as st_mod
    from backend.services import workflows as wf_mod

    # 1. Isolate ConfigService & WorkflowService & SignTaskService
    cfg_service = cfg_mod.ConfigService()
    cfg_dir = tmp_path / "cfg_snap"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.workdir = cfg_dir
    cfg_service.signs_dir = cfg_dir / "signs"
    cfg_service.monitors_dir = cfg_dir / "monitors"
    cfg_service.signs_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.monitors_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg_mod, "_config_service", cfg_service)

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_snap"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop_async(*_a, **_kw):
        return None

    monkeypatch.setattr(sched_mod, "sync_jobs", _noop_async)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _noop_async)

    class _FakeSignService:
        _tasks_cache = None

        def get_filtered_history_logs(self, **_kw):
            return [
                {
                    "account_name": "acc_csv",
                    "task_name": "=HYPERLINK(\"http://evil\",\"bad\")",
                    "message": "+SUM(1,2)",
                    "last_target_message": "@bot_reply",
                    "success": True,
                    "time": "2026-12-13T10:00:00",
                    "flow_line_count": 2,
                }
            ]

    fake_sign = _FakeSignService()
    monkeypatch.setattr(st_mod, "get_sign_task_service", lambda: fake_sign)
    monkeypatch.setattr(logs_route_mod, "get_sign_task_service", lambda: fake_sign)

    client, headers = _FakeAuthFixture.build_client()

    # 2. Seed workflow & global setting, then take a snapshot
    wf = wf_service.create_workflow(
        name="快照测试任务",
        description="原始版本描述",
        target_bots=["@snap_bot"],
        steps=[{"type": "send_message", "text": "/checkin"}],
    )
    cfg_service.save_global_settings({"log_retention_days": 14})

    r_create = client.post(
        "/api/config/backups",
        json={"label": "大改前备份"},
        headers=headers,
    )
    assert r_create.status_code == 200
    snap = r_create.json()
    assert snap["label"] == "大改前备份"
    assert snap["workflows_count"] == 1
    assert snap["size_bytes"] > 0

    # List snapshots
    r_list = client.get("/api/config/backups", headers=headers)
    assert r_list.status_code == 200
    assert any(item["id"] == snap["id"] for item in r_list.json())

    # 3. Mutate workflow & setting, then rollback
    wf_service.update_workflow(wf["id"], description="改坏了的描述")
    cfg_service.save_global_settings({"log_retention_days": 99})
    assert wf_service.get_workflow(wf["id"])["description"] == "改坏了的描述"

    r_restore = client.post(f"/api/config/backups/{snap['id']}/restore", headers=headers)
    assert r_restore.status_code == 200
    assert r_restore.json()["workflows_imported"] >= 1
    assert wf_service.get_workflow(wf["id"])["description"] == "原始版本描述"
    assert cfg_service.get_global_settings()["log_retention_days"] == 14

    # 4. Path traversal & invalid snapshot ID rejection
    r_bad = client.post("/api/config/backups/bad.id.evil/restore", headers=headers)
    assert r_bad.status_code == 400
    r_bad_del = client.delete("/api/config/backups/..evil..", headers=headers)
    assert r_bad_del.status_code == 400

    # 5. Delete snapshot & verify 404 afterwards
    r_del = client.delete(f"/api/config/backups/{snap['id']}", headers=headers)
    assert r_del.status_code == 200
    r_del_again = client.delete(f"/api/config/backups/{snap['id']}", headers=headers)
    assert r_del_again.status_code == 404

    # 6. Task logs CSV export with UTF-8 BOM & formula-injection neutralization
    r_csv = client.get("/api/logs/tasks/export?status_filter=success", headers=headers)
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers.get("content-type", "")
    body = r_csv.content.decode("utf-8-sig")
    assert "时间,账号,任务名称,结果,执行摘要,目标回复" in body
    assert "'=HYPERLINK" in body
    assert "'+SUM(1,2)" in body
    assert "'@bot_reply" in body


@pytest.mark.asyncio
async def test_workflow_atomic_batch_action_enable_disable_export_delete(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_batch"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    sync_calls = 0

    async def _count_sync(*_a, **_kw):
        nonlocal sync_calls
        sync_calls += 1

    monkeypatch.setattr(sched_mod, "sync_jobs", _count_sync)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _count_sync)

    client, headers = _FakeAuthFixture.build_client()

    w1 = wf_service.create_workflow(
        name="批量任务1",
        target_bots=["@bot_one"],
        account_names=["secret_a"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    w2 = wf_service.create_workflow(
        name="批量任务2",
        target_bots=["@bot_two"],
        account_names=["secret_b"],
        steps=[{"type": "click_button", "button_text": "签到"}],
    )

    # 1. Atomic disable (only 1 runtime sync cycle, not N)
    sync_calls = 0
    r_off = client.post(
        "/api/workflows/batch-action",
        json={"workflow_ids": [w1["id"], w2["id"], "wf_missing"], "action": "disable"},
        headers=headers,
    )
    assert r_off.status_code == 200
    d_off = r_off.json()
    assert d_off["affected"] == 2
    assert d_off["missing"] == ["wf_missing"]
    assert wf_service.get_workflow(w1["id"])["enabled"] is False
    assert wf_service.get_workflow(w2["id"])["enabled"] is False
    assert sync_calls == 2  # 1x sync_jobs + 1x restart_from_tasks total

    # 2. Atomic enable
    r_on = client.post(
        "/api/workflows/batch-action",
        json={"workflow_ids": [w1["id"], w2["id"]], "action": "enable"},
        headers=headers,
    )
    assert r_on.status_code == 200
    assert wf_service.get_workflow(w1["id"])["enabled"] is True

    # 3. Sanitized batch export (strips account bindings)
    r_exp = client.post(
        "/api/workflows/batch-action",
        json={"workflow_ids": [w1["id"], w2["id"]], "action": "export"},
        headers=headers,
    )
    assert r_exp.status_code == 200
    exp = r_exp.json()
    assert exp["affected"] == 2
    assert len(exp["items"]) == 2
    assert all(item["account_names"] == ["*"] for item in exp["items"])

    # 4. Invalid action rejected with 422
    r_bad = client.post(
        "/api/workflows/batch-action",
        json={"workflow_ids": [w1["id"]], "action": "nuke"},
        headers=headers,
    )
    assert r_bad.status_code == 422

    # 5. Atomic delete
    r_del = client.post(
        "/api/workflows/batch-action",
        json={"workflow_ids": [w1["id"], w2["id"]], "action": "delete"},
        headers=headers,
    )
    assert r_del.status_code == 200
    assert r_del.json()["affected"] == 2
    assert wf_service.list_workflows() == []


@pytest.mark.asyncio
async def test_workflow_schedule_overview_conflicts_and_smart_stagger(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_sched"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop(*_a, **_kw):
        return None

    monkeypatch.setattr(sched_mod, "sync_jobs", _noop)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _noop)

    client, headers = _FakeAuthFixture.build_client()

    # Create 3 colliding daily tasks at 08:00, 08:00, 08:02 + 1 range task + 1 disabled task
    w1 = wf_service.create_workflow(
        name="A_签到1",
        trigger_mode="daily",
        schedule_time="08:00",
        target_bots=["@sched_bot1"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    w2 = wf_service.create_workflow(
        name="B_签到2",
        trigger_mode="daily",
        schedule_time="08:00",
        target_bots=["@sched_bot2"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    w3 = wf_service.create_workflow(
        name="C_签到3",
        trigger_mode="daily",
        schedule_time="08:02",
        target_bots=["@sched_bot3"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    wf_service.create_workflow(
        name="D_随机",
        trigger_mode="range",
        range_start="09:00",
        range_end="10:00",
        target_bots=["@sched_bot4"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    wf_service.create_workflow(
        name="E_已暂停",
        trigger_mode="daily",
        schedule_time="08:00",
        enabled=False,
        target_bots=["@sched_bot5"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )

    # 1. Overview detects 1 burst conflict cluster at 08:00–08:02 with 3 workflows
    r_ov = client.get("/api/workflows/schedule-overview", headers=headers)
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["total_scheduled"] == 4
    assert ov["daily_count"] == 3
    assert ov["range_count"] == 1
    assert ov["peak_hour"] == 8
    assert ov["peak_count"] == 3
    assert len(ov["conflicts"]) == 1
    assert ov["conflicts"][0]["count"] == 3

    # 2. Smart stagger with 10-minute gap spreads them to 08:00, 08:10, 08:20
    r_stg = client.post(
        "/api/workflows/stagger-schedules",
        json={"gap_minutes": 10},
        headers=headers,
    )
    assert r_stg.status_code == 200
    stg = r_stg.json()
    assert stg["updated_count"] == 2
    assert wf_service.get_workflow(w1["id"])["schedule_time"] == "08:00"
    assert wf_service.get_workflow(w2["id"])["schedule_time"] == "08:10"
    assert wf_service.get_workflow(w3["id"])["schedule_time"] == "08:20"

    # 3. Conflicts now cleared!
    r_ov2 = client.get("/api/workflows/schedule-overview", headers=headers)
    assert r_ov2.status_code == 200
    assert r_ov2.json()["conflicts"] == []


@pytest.mark.asyncio
async def test_accounts_batch_proxy_and_diagnostics_matrix(tmp_path, monkeypatch):
    from backend.api.routes import accounts as acc_route_mod
    from backend.services import sign_tasks as st_mod
    from backend.services import telegram as tg_mod
    from backend.services import workflows as wf_mod
    from backend.utils import tg_session as tgs_mod

    store_file = tmp_path / "account_store.json"
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    (sessions_dir / "diag_a.session").write_bytes(b"x" * 2048)
    (sessions_dir / "diag_b.session").write_bytes(b"y" * 1024)

    monkeypatch.setattr(tgs_mod, "_account_store_path", lambda: store_file)
    tgs_mod.set_account_profile("diag_a", tags=["Emby"])
    tgs_mod.set_account_profile("diag_b", tags=[])

    class _FakeTgService:
        def __init__(self):
            self.sessions_dir = sessions_dir

        def list_accounts(self, force_refresh=False):
            del force_refresh
            pa = tgs_mod.get_account_profile("diag_a")
            pb = tgs_mod.get_account_profile("diag_b")
            return [
                {"name": "diag_a", "tags": pa.get("tags", []), "proxy": pa.get("proxy"), "status": "connected", "needs_relogin": False},
                {"name": "diag_b", "tags": pb.get("tags", []), "proxy": pb.get("proxy"), "status": "invalid", "needs_relogin": True},
            ]

    fake_tg = _FakeTgService()
    monkeypatch.setattr(tg_mod, "get_telegram_service", lambda: fake_tg)
    monkeypatch.setattr(acc_route_mod, "get_telegram_service", lambda: fake_tg)

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_diag"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    wf_service.create_workflow(
        name="Emby分组签到",
        account_names=["@tag:Emby"],
        target_bots=["@emby_diag_bot"],
        steps=[{"type": "click_button", "button_text": "签到"}],
    )

    from datetime import datetime, timedelta

    recent_day_1 = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT08:00:00")
    recent_day_2 = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%dT08:00:00")

    class _FakeSignLogs:
        def get_filtered_history_logs(self, **_kw):
            return [
                {"account_name": "diag_a", "success": True, "time": recent_day_1},
                {"account_name": "diag_a", "success": True, "time": recent_day_2},
            ]

    monkeypatch.setattr(st_mod, "get_sign_task_service", lambda: _FakeSignLogs())

    client, headers = _FakeAuthFixture.build_client()

    # 1. Batch proxy update rejects invalid scheme
    r_bad = client.post(
        "/api/accounts/batch-proxy",
        json={"account_names": ["diag_a"], "proxy": "ftp://1.2.3.4:21"},
        headers=headers,
    )
    assert r_bad.status_code == 400

    # 2. Batch proxy apply with auth credentials (masked in diagnostics!)
    r_ok = client.post(
        "/api/accounts/batch-proxy",
        json={"account_names": ["diag_a", "diag_b"], "proxy": "socks5://user:pass@127.0.0.1:1080"},
        headers=headers,
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["updated"] == 2

    # 3. Diagnostics matrix accurately reflects @tag bound workflows, masked proxy, 7d rate, session size & warnings
    r_diag = client.get("/api/accounts/diagnostics", headers=headers)
    assert r_diag.status_code == 200
    diag = r_diag.json()
    assert diag["diag_a"]["bound_workflows"] == 1
    assert diag["diag_a"]["success_rate"] == 100
    assert diag["diag_a"]["has_proxy"] is True
    assert "user:pass" not in diag["diag_a"]["proxy_label"]
    assert diag["diag_a"]["proxy_label"] == "socks5://127.0.0.1:1080"
    assert diag["diag_a"]["session_size_kb"] == 2.0
    assert diag["diag_a"]["warnings"] == []

    assert diag["diag_b"]["bound_workflows"] == 0
    assert "登录已失效需重登" in diag["diag_b"]["warnings"]
    assert "暂未绑定启用任务" in diag["diag_b"]["warnings"]

    # 4. Clear proxy cleanly
    r_clr = client.post(
        "/api/accounts/batch-proxy",
        json={"account_names": ["diag_b"], "proxy": None},
        headers=headers,
    )
    assert r_clr.status_code == 200
    assert client.get("/api/accounts/diagnostics", headers=headers).json()["diag_b"]["has_proxy"] is False


@pytest.mark.asyncio
async def test_workflow_action_macros_crud_and_builtin_protection(tmp_path, monkeypatch):
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_macros"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()

    # 1. Built-in macros returned by default
    r_init = client.get("/api/workflows/macros", headers=headers)
    assert r_init.status_code == 200
    builtins = r_init.json()
    assert len(builtins) >= 4
    assert all(m["builtin"] is True for m in builtins)

    # 2. Cannot delete built-in macro
    r_prot = client.delete(f"/api/workflows/macros/{builtins[0]['id']}", headers=headers)
    assert r_prot.status_code == 400

    # 3. Create custom macro with validated/normalized steps
    r_add = client.post(
        "/api/workflows/macros",
        json={
            "name": "我的签到套餐",
            "description": "点按钮并提取积分",
            "category": "scheduled",
            "steps": [
                {"type": "click_button", "button_text": "每日签到"},
                {"type": "check_result", "success_keywords": "成功", "extract_regex": r"(\d+)", "save_as": "score"},
            ],
        },
        headers=headers,
    )
    assert r_add.status_code == 201
    created = r_add.json()
    assert created["builtin"] is False
    assert created["name"] == "我的签到套餐"
    assert len(created["steps"]) == 2

    # 4. Persisted in list
    r_list = client.get("/api/workflows/macros", headers=headers)
    assert any(m["id"] == created["id"] for m in r_list.json())

    # 5. Delete custom macro cleanly
    r_del = client.delete(f"/api/workflows/macros/{created['id']}", headers=headers)
    assert r_del.status_code == 200
    assert all(m["id"] != created["id"] for m in client.get("/api/workflows/macros", headers=headers).json())


@pytest.mark.asyncio
async def test_vps_storage_stats_and_safe_cleanup(tmp_path, monkeypatch):
    from backend.services import config as cfg_mod
    from backend.services import workflows as wf_mod

    cfg_service = cfg_mod.ConfigService()
    workdir = tmp_path / "vps_workdir"
    workdir.mkdir(parents=True, exist_ok=True)
    cfg_service.workdir = workdir
    cfg_service.signs_dir = workdir / "signs"
    cfg_service.monitors_dir = workdir / "monitors"
    cfg_service.signs_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.monitors_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg_mod, "_config_service", cfg_service)

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = workdir / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    # Seed protected session, cache file, and old/new workflow history
    sess_file = workdir / "acc_keep.session"
    sess_file.write_bytes(b"S" * 4096)
    cache_dir = workdir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp_cache = cache_dir / "avatar_old.jpg"
    tmp_cache.write_bytes(b"C" * 8192)

    hist_dir = wf_dir / "history"
    hist_dir.mkdir(parents=True, exist_ok=True)
    (hist_dir / "wf_demo.json").write_text(
        json.dumps(
            [
                {"finished_at": "2020-01-01T00:00:00", "success": True},
                {"finished_at": "2099-01-01T00:00:00", "success": True},
            ]
        ),
        encoding="utf-8",
    )

    client, headers = _FakeAuthFixture.build_client()

    # 1. Storage stats report all categories accurately
    r_stats = client.get("/api/config/storage-stats", headers=headers)
    assert r_stats.status_code == 200
    st = r_stats.json()
    assert st["total_bytes"] >= 12288
    assert st["reclaimable_bytes"] >= 8192
    cats = {c["key"]: c for c in st["categories"]}
    assert cats["sessions"]["bytes"] == 4096
    assert cats["cache"]["bytes"] == 8192

    # 2. Safe cleanup removes cache & old history, NEVER deletes .session
    r_clean = client.post(
        "/api/config/storage-cleanup",
        json={"clear_cache": True, "trim_history_days": 30, "vacuum_db": False},
        headers=headers,
    )
    assert r_clean.status_code == 200
    cl = r_clean.json()
    assert cl["ok"] is True
    assert cl["removed_files"] >= 1
    assert cl["pruned_entries"] == 1
    assert cl["freed_bytes"] >= 8192
    assert sess_file.exists()
    assert not tmp_cache.exists()
    remaining_hist = json.loads((hist_dir / "wf_demo.json").read_text(encoding="utf-8"))
    assert len(remaining_hist) == 1
    assert remaining_hist[0]["finished_at"].startswith("2099")

    # 3. Runtime status exposes uptime_seconds & storage_mb
    r_rt = client.get("/api/config/runtime-status", headers=headers)
    assert r_rt.status_code == 200
    rt = r_rt.json()
    assert rt["uptime_seconds"] >= 0
    assert rt["storage_mb"] >= 0.0


@pytest.mark.asyncio
async def test_workflow_failure_triage_and_one_click_auto_fix(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_triage"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop(*_a, **_kw):
        return None

    monkeypatch.setattr(sched_mod, "sync_jobs", _noop)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _noop)

    wf = wf_service.create_workflow(
        name="排障测试任务",
        trigger_mode="daily",
        schedule_time="08:00",
        auto_start_target=False,
        target_bots=["@triage_bot"],
        steps=[{"type": "click_button", "button_text": "签到", "wait_timeout": 10}],
    )

    # Seed realistic failure history across multiple root causes
    hist_path = wf_service._history_file(wf["id"])
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    hist_path.write_text(
        json.dumps(
            [
                {
                    "run_id": "r1",
                    "success": False,
                    "account_results": [
                        {"account_name": "acc_1", "status": "failed", "error": "FloodWait: wait 30 seconds"},
                        {"account_name": "acc_2", "status": "failed", "error": "未找到按钮「签到」"},
                        {"account_name": "acc_3", "status": "failed", "error": "请先加入频道后完成人机验证"},
                        {"account_name": "acc_4", "status": "failed", "error": "Connection timeout via proxy"},
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client, headers = _FakeAuthFixture.build_client()

    # 1. Diagnose identifies all 4 distinct root causes with 1-click patches
    r_diag = client.get(f"/api/workflows/{wf['id']}/diagnose", headers=headers)
    assert r_diag.status_code == 200
    diag = r_diag.json()
    assert diag["healthy"] is False
    codes = {f["code"] for f in diag["findings"]}
    assert {"flood_wait", "button_not_found", "group_verify_required", "network_proxy"}.issubset(codes)

    # 2. Apply enable_auto_start_and_timeout patch
    r_f1 = client.post(
        f"/api/workflows/{wf['id']}/auto-fix",
        json={"patch_id": "enable_auto_start_and_timeout"},
        headers=headers,
    )
    assert r_f1.status_code == 200
    wf1 = wf_service.get_workflow(wf["id"])
    assert wf1["auto_start_target"] is True
    assert wf1["steps"][0]["wait_timeout"] >= 25

    # 3. Apply insert_auto_join_verify patch -> prepends auto_join_required as first step
    r_f2 = client.post(
        f"/api/workflows/{wf['id']}/auto-fix",
        json={"patch_id": "insert_auto_join_verify"},
        headers=headers,
    )
    assert r_f2.status_code == 200
    wf2 = wf_service.get_workflow(wf["id"])
    assert wf2["steps"][0]["type"] == "auto_join_required"

    # 4. Apply increase_intervals + enable_auto_retry patches
    r_f3 = client.post(
        f"/api/workflows/{wf['id']}/auto-fix",
        json={"patch_id": "increase_intervals"},
        headers=headers,
    )
    assert r_f3.status_code == 200
    r_f4 = client.post(
        f"/api/workflows/{wf['id']}/auto-fix",
        json={"patch_id": "enable_auto_retry"},
        headers=headers,
    )
    assert r_f4.status_code == 200
    wf4 = wf_service.get_workflow(wf["id"])
    assert wf4["account_interval"] == "5-10"
    assert wf4["trigger_mode"] == "range"
    assert wf4["retry_failed_after_minutes"] == 15

    # 5. Unknown patch_id rejected with 422
    r_bad = client.post(
        f"/api/workflows/{wf['id']}/auto-fix",
        json={"patch_id": "magic_unknown"},
        headers=headers,
    )
    assert r_bad.status_code == 422


@pytest.mark.asyncio
async def test_global_notify_quiet_hours_prefix_and_validation(tmp_path, monkeypatch):
    from datetime import datetime
    from backend.services import config as cfg_mod
    from backend.services import push_notifications as push_mod

    # 1. Pure overnight & daytime quiet-hours evaluation
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 12, 13, 23, 30)) is True
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 12, 13, 6, 45)) is True
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 12, 13, 12, 0)) is False
    assert push_mod.is_within_quiet_hours("01:00-06:00", datetime(2026, 12, 13, 3, 15)) is True
    assert push_mod.is_within_quiet_hours("01:00-06:00", datetime(2026, 12, 13, 8, 0)) is False

    # 2. send_system_notification applies prefix & respects quiet hours when requested
    sent_messages: list[str] = []

    async def _fake_tg_send(*, bot_token, chat_id, text, message_thread_id=None):
        del bot_token, chat_id, message_thread_id
        sent_messages.append(text)

    monkeypatch.setattr(push_mod, "send_telegram_bot_message", _fake_tg_send)
    monkeypatch.setattr(push_mod, "is_within_quiet_hours", lambda qh, now_dt=None: bool(qh))

    base_settings = {
        "notify_channel": "telegram",
        "telegram_bot_token": "123:abc",
        "telegram_bot_chat_id": "999",
        "notify_title_prefix": "[VPS-SG]",
        "notify_quiet_hours": "23:00-07:00",
    }

    suppressed = await push_mod.send_system_notification(
        base_settings,
        title="告警",
        body="详情",
        respect_quiet_hours=True,
    )
    assert suppressed is False
    assert sent_messages == []

    # Test push ignores quiet hours and applies prefix
    delivered = await push_mod.send_test_notification(base_settings)
    assert delivered is True
    assert len(sent_messages) == 1
    assert sent_messages[0].startswith("[VPS-SG] TG-SignPulse 测试通知")

    # 3. API validation persists valid quiet_hours & rejects malformed input
    cfg_service = cfg_mod.ConfigService()
    cfg_dir = tmp_path / "cfg_qh"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.workdir = cfg_dir
    cfg_service.signs_dir = cfg_dir / "signs"
    cfg_service.monitors_dir = cfg_dir / "monitors"
    cfg_service.signs_dir.mkdir(parents=True, exist_ok=True)
    cfg_service.monitors_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cfg_mod, "_config_service", cfg_service)

    client, headers = _FakeAuthFixture.build_client()
    r_bad_qh = client.post(
        "/api/config/settings",
        json={"notify_quiet_hours": "25:99-bad"},
        headers=headers,
    )
    assert r_bad_qh.status_code == 400

    r_ok_qh = client.post(
        "/api/config/settings",
        json={"notify_quiet_hours": "23:00-07:00", "notify_title_prefix": "[Node-A]"},
        headers=headers,
    )
    assert r_ok_qh.status_code == 200
    g = client.get("/api/config/settings", headers=headers).json()
    assert g["notify_quiet_hours"] == "23:00-07:00"
    assert g["notify_title_prefix"] == "[Node-A]"


@pytest.mark.asyncio
async def test_workflow_smart_import_batch_conflict_modes(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_import"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    async def _noop(*_a, **_kw):
        return None

    monkeypatch.setattr(sched_mod, "sync_jobs", _noop)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _noop)

    seed = wf_service.create_workflow(
        name="每日签到A",
        description="原描述",
        target_bots=["@seed_bot"],
        steps=[{"type": "send_message", "text": "/old"}],
    )

    client, headers = _FakeAuthFixture.build_client()

    payload_items = [
        {
            "name": "每日签到A",
            "description": "新描述",
            "target_bots": ["@seed_bot"],
            "steps": [{"type": "send_message", "text": "/new"}],
        },
        {
            "name": "新增任务B",
            "target_bots": ["@new_bot_b"],
            "steps": [{"type": "click_button", "button_text": "签到"}],
        },
    ]

    # 1. Skip mode: skips duplicate, imports new one
    r_skip = client.post(
        "/api/workflows/import-batch",
        json={"workflows": payload_items, "conflict_mode": "skip"},
        headers=headers,
    )
    assert r_skip.status_code == 200
    d_skip = r_skip.json()
    assert d_skip["imported"] == 1
    assert d_skip["skipped"] == 1
    assert wf_service.get_workflow(seed["id"])["description"] == "原描述"

    # 2. Rename mode: keeps original and creates renamed copy
    r_ren = client.post(
        "/api/workflows/import-batch",
        json={"workflows": [payload_items[0]], "conflict_mode": "rename"},
        headers=headers,
    )
    assert r_ren.status_code == 200
    d_ren = r_ren.json()
    assert d_ren["imported"] == 1
    assert d_ren["renamed"] == 1
    all_names = [w["name"] for w in wf_service.list_workflows()]
    assert "每日签到A (导入)" in all_names

    # 3. Overwrite mode: updates matching workflow in place
    r_ow = client.post(
        "/api/workflows/import-batch",
        json={"workflows": [payload_items[0]], "conflict_mode": "overwrite"},
        headers=headers,
    )
    assert r_ow.status_code == 200
    assert wf_service.get_workflow(seed["id"])["description"] == "新描述"

    # 4. Invalid conflict_mode rejected with 422
    r_bad = client.post(
        "/api/workflows/import-batch",
        json={"workflows": [payload_items[0]], "conflict_mode": "explode"},
        headers=headers,
    )
    assert r_bad.status_code == 422


def test_round21_auth_guards_path_traversal_and_malformed_inputs(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.main import app as real_app
    from backend.services import workflows as wf_mod

    # 1. All new endpoints MUST reject unauthenticated requests with 401
    saved_overrides = dict(real_app.dependency_overrides)
    real_app.dependency_overrides.clear()
    try:
        unauth_client = TestClient(real_app)
        protected_calls = [
            ("POST", "/api/workflows/batch-action", {"workflow_ids": ["wf_1"], "action": "enable"}),
            ("POST", "/api/workflows/import-batch", {"workflows": [{"name": "x", "steps": [{"type": "delay", "seconds": 1}]}]}),
            ("GET", "/api/workflows/schedule-overview", None),
            ("POST", "/api/workflows/stagger-schedules", {"gap_minutes": 5}),
            ("GET", "/api/workflows/macros", None),
            ("POST", "/api/workflows/macros", {"name": "m", "steps": [{"type": "delay", "seconds": 1}]}),
            ("DELETE", "/api/workflows/macros/mac_1", None),
            ("GET", "/api/workflows/wf_1/diagnose", None),
            ("POST", "/api/workflows/wf_1/auto-fix", {"patch_id": "enable_auto_retry"}),
            ("POST", "/api/workflows/wf_1/dry-run", {"sample_reply": "ok"}),
            ("GET", "/api/accounts/diagnostics", None),
            ("POST", "/api/accounts/batch-proxy", {"account_names": ["a"], "proxy": ""}),
            ("POST", "/api/accounts/batch-tags", {"account_names": ["a"], "tags": ["vip"], "mode": "add"}),
            ("GET", "/api/config/backups", None),
            ("POST", "/api/config/backups", {"label": "test"}),
            ("GET", "/api/config/storage-stats", None),
            ("POST", "/api/config/storage-cleanup", {"clear_cache": True}),
            ("GET", "/api/logs/ledger", None),
            ("GET", "/api/logs/ledger/export", None),
            ("GET", "/api/logs/tasks/export", None),
            ("GET", "/api/web-chat/snippets", None),
            ("POST", "/api/web-chat/snippets", {"label": "hi", "text": "/hi"}),
        ]
        for method, path, body in protected_calls:
            resp = unauth_client.request(method, path, json=body) if body is not None else unauth_client.request(method, path)
            assert resp.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {resp.status_code}"
    finally:
        real_app.dependency_overrides.update(saved_overrides)

    # 2. Authenticated malformed/traversal input guards (must NEVER return 500)
    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_sec"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    client, headers = _FakeAuthFixture.build_client()

    # Path traversal / invalid ID on test-monitor, diagnose, dry-run, macros, backups
    for bad_id in ("..etc", "bad$id", "a;b"):
        r_tm = client.post(
            f"/api/workflows/{bad_id}/test-monitor",
            json={"sample_text": "hello"},
            headers=headers,
        )
        assert r_tm.status_code in (400, 404, 422), f"Unexpected {r_tm.status_code} on test-monitor({bad_id})"

        r_diag = client.get(f"/api/workflows/{bad_id}/diagnose", headers=headers)
        assert r_diag.status_code in (400, 404, 422)

        r_dr = client.post(f"/api/workflows/{bad_id}/dry-run", json={"sample_reply": "ok"}, headers=headers)
        assert r_dr.status_code in (400, 404, 422)

        r_mac = client.delete(f"/api/workflows/macros/{bad_id}", headers=headers)
        assert r_mac.status_code in (400, 404, 422)

        r_bak = client.delete(f"/api/config/backups/{bad_id}", headers=headers)
        assert r_bak.status_code in (400, 404, 422)

    # 3. Retired WebChat snippets endpoint returns 410 Gone
    r_snp = client.post(
        "/api/web-chat/snippets",
        json={"label": "   ", "text": "   "},
        headers=headers,
    )
    assert r_snp.status_code == 410

    # 4. Overlong snapshot label rejected with 422
    r_lbl = client.post(
        "/api/config/backups",
        json={"label": "A" * 200},
        headers=headers,
    )
    assert r_lbl.status_code == 422

    # 5. Invalid regex rejected on create (422) AND handled gracefully in dry-run if present on disk
    r_create_bad_re = client.post(
        "/api/workflows",
        json={
            "name": "畸形正则创建拦截",
            "target_bots": ["@regex_test_bot"],
            "steps": [
                {
                    "type": "check_result",
                    "success_keywords": "成功",
                    "extract_regex": "([unclosed",
                }
            ],
        },
        headers=headers,
    )
    assert r_create_bad_re.status_code == 422

    # Manually corrupt stored extract_regex on disk to verify dry-run never 500s
    import json
    wf_ok = wf_service.create_workflow(
        name="畸形正则沙箱容错",
        target_bots=["@regex_test_bot"],
        steps=[{"type": "check_result", "success_keywords": "成功", "extract_regex": r"(\d+)"}],
    )
    store_path = wf_dir / "workflows.json"
    raw_store = json.loads(store_path.read_text(encoding="utf-8"))
    for item in raw_store["workflows"]:
        if item["id"] == wf_ok["id"]:
            item["steps"][0]["extract_regex"] = "([unclosed"
    store_path.write_text(json.dumps(raw_store, ensure_ascii=False), encoding="utf-8")

    r_bad_re = client.post(
        f"/api/workflows/{wf_ok['id']}/dry-run",
        json={"sample_reply": "签到成功 +10 积分"},
        headers=headers,
    )
    assert r_bad_re.status_code == 200
    assert r_bad_re.json()["ok"] is True


@pytest.mark.asyncio
async def test_workflow_pinning_sorting_and_persistence(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_pin"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    sync_calls = 0

    async def _count_sync(*_a, **_kw):
        nonlocal sync_calls
        sync_calls += 1

    monkeypatch.setattr(sched_mod, "sync_jobs", _count_sync)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _count_sync)

    client, headers = _FakeAuthFixture.build_client()

    w1 = client.post(
        "/api/workflows",
        json={"name": "任务A", "target_bots": ["@pin_bot_a"], "steps": [{"type": "send_message", "text": "/a"}]},
        headers=headers,
    ).json()
    w2 = client.post(
        "/api/workflows",
        json={"name": "任务B", "target_bots": ["@pin_bot_b"], "steps": [{"type": "send_message", "text": "/b"}]},
        headers=headers,
    ).json()
    assert w1["pinned"] is False
    assert w2["pinned"] is False

    # Newly created w2 sits before w1 initially
    before = [w["id"] for w in client.get("/api/workflows", headers=headers).json()]
    assert before == [w2["id"], w1["id"]]

    # Pin w1 -> floats to top WITHOUT triggering scheduler/monitor restart
    calls_before_pin = sync_calls
    r_pin = client.put(f"/api/workflows/{w1['id']}", json={"pinned": True}, headers=headers)
    assert r_pin.status_code == 200
    assert r_pin.json()["pinned"] is True
    assert sync_calls == calls_before_pin

    after_pin = [w["id"] for w in client.get("/api/workflows", headers=headers).json()]
    assert after_pin == [w1["id"], w2["id"]]

    # Unpin w1 -> restores natural order
    r_unpin = client.put(f"/api/workflows/{w1['id']}", json={"pinned": False}, headers=headers)
    assert r_unpin.status_code == 200
    assert r_unpin.json()["pinned"] is False
    after_unpin = [w["id"] for w in client.get("/api/workflows", headers=headers).json()]
    assert after_unpin == [w2["id"], w1["id"]]


def test_runtime_status_health_badge_counters(tmp_path, monkeypatch):
    from backend.services import telegram as tg_mod
    from backend.services import workflows as wf_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_rt_health"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    ok_wf = wf_service.create_workflow(
        name="健康任务",
        target_bots=["@health_ok_bot"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    bad_wf = wf_service.create_workflow(
        name="异常任务",
        target_bots=["@health_bad_bot"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )
    now_iso = datetime.now().strftime("%Y-%m-%dT08:05:00+00:00")
    wf_service._save_history_entry(
        ok_wf["id"],
        {
            "run_id": "ok_1",
            "state": "finished",
            "success": True,
            "total_accounts": 1,
            "success_count": 1,
            "failed_count": 0,
            "started_at": now_iso,
            "finished_at": now_iso,
            "account_results": [],
            "logs": [],
        },
    )
    wf_service._save_history_entry(
        bad_wf["id"],
        {
            "run_id": "bad_1",
            "state": "finished",
            "success": False,
            "total_accounts": 1,
            "success_count": 0,
            "failed_count": 1,
            "started_at": now_iso,
            "finished_at": now_iso,
            "account_results": [],
            "logs": [],
        },
    )

    class _FakeTg:
        def list_accounts(self):
            return [
                {"name": "acc_ok", "status": "connected", "needs_relogin": False},
                {"name": "acc_exp1", "status": "invalid", "needs_relogin": True},
                {"name": "acc_exp2", "status": "connected", "needs_relogin": True},
            ]

    monkeypatch.setattr(tg_mod, "get_telegram_service", lambda: _FakeTg())

    client, headers = _FakeAuthFixture.build_client()
    r = client.get("/api/config/runtime-status", headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["failed_workflows_count"] == 1
    assert data["expired_accounts_count"] == 2


@pytest.mark.asyncio
async def test_flexible_triggers_webhook_account_vars_circuit_breaker_and_dual_branch(tmp_path, monkeypatch):
    from backend import scheduler as sched_mod
    from backend.services import keyword_monitor as km_mod
    from backend.services import workflows as wf_mod
    from backend.utils import tg_session as tg_sess_mod

    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_m14"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)

    store_file = tmp_path / "account_store.json"
    monkeypatch.setattr(tg_sess_mod, "_account_store_path", lambda: store_file)

    async def _noop(*_a, **_kw):
        return None

    monkeypatch.setattr(sched_mod, "sync_jobs", _noop)
    monkeypatch.setattr(km_mod.get_keyword_monitor_service(), "restart_from_tasks", _noop)

    client, headers = _FakeAuthFixture.build_client()

    # 1. Milestone 1: interval trigger + multi daily_times + signed inbound webhook
    r_int = client.post(
        "/api/workflows",
        json={
            "name": "每2小时领水龙头",
            "trigger_mode": "interval",
            "interval_minutes": 120,
            "quiet_hours": "00:00-07:00",
            "target_bots": ["@faucet_demo_bot"],
            "webhook_enabled": True,
            "max_consecutive_failures": 2,
            "steps": [{"type": "send_message", "text": "/claim {var.uid} {webhook.code}"}],
        },
        headers=headers,
    )
    assert r_int.status_code == 201
    wf_int = r_int.json()
    assert wf_int["trigger_mode"] == "interval"
    assert wf_int["interval_minutes"] == 120
    assert wf_int["quiet_hours"] == "00:00-07:00"
    assert wf_int["next_run_at"]
    assert wf_int["webhook_enabled"] is True
    assert len(wf_int["webhook_secret"]) >= 16
    assert wf_int["max_consecutive_failures"] == 2

    # Multi daily_times
    r_multi = client.post(
        "/api/workflows",
        json={
            "name": "早晚双签",
            "trigger_mode": "daily",
            "daily_times": ["21:00", "08:00", "12:30"],
            "target_bots": ["@daily_multi_bot"],
            "steps": [{"type": "send_message", "text": "/sign"}],
        },
        headers=headers,
    )
    assert r_multi.status_code == 201
    wf_multi = r_multi.json()
    assert wf_multi["daily_times"] == ["08:00", "12:30", "21:00"]
    assert wf_multi["schedule_time"] == "08:00"

    # Webhook: wrong secret -> 403; rotate -> old secret fails, new secret succeeds with payload vars
    r_wh_bad = client.post(f"/api/workflows/webhook/{wf_int['id']}/wrong_secret", json={"code": "XYZ"})
    assert r_wh_bad.status_code == 403

    old_secret = wf_int["webhook_secret"]
    r_rot = client.post(f"/api/workflows/{wf_int['id']}/webhook/rotate", headers=headers)
    assert r_rot.status_code == 200
    new_secret = r_rot.json()["webhook_secret"]
    assert new_secret != old_secret
    assert client.post(f"/api/workflows/webhook/{wf_int['id']}/{old_secret}").status_code == 403

    captured_extra: dict[str, str] = {}

    async def _fake_start_run(wf_id_arg, account_names=None, *, is_auto_retry=False, extra_vars=None):
        if extra_vars:
            captured_extra.update(extra_vars)
        return {"workflow_id": wf_id_arg, "state": "running"}

    monkeypatch.setattr(wf_service, "start_workflow_run", _fake_start_run)
    r_wh_ok = client.post(
        f"/api/workflows/webhook/{wf_int['id']}/{new_secret}",
        json={"code": "PROMO888"},
    )
    assert r_wh_ok.status_code == 200
    assert captured_extra.get("webhook.code") == "PROMO888"

    # 2. Milestone 2: Per-account custom variables CRUD & dry-run injection
    from backend.api.routes import accounts as acc_route_mod
    monkeypatch.setattr(acc_route_mod.get_telegram_service(), "account_exists", lambda name: name == "acc_alpha")
    r_vars_missing = client.put(
        "/api/accounts/nonexistent_acc/vars",
        json={"vars": {"uid": "1"}},
        headers=headers,
    )
    assert r_vars_missing.status_code == 404
    r_vars = client.put(
        "/api/accounts/acc_alpha/vars",
        json={"vars": {"uid": "998877", "bad key!": "ignored", "code": "VIP"}},
        headers=headers,
    )
    assert r_vars.status_code == 200
    assert r_vars.json()["vars"] == {"uid": "998877", "code": "VIP"}

    r_dr_var = client.post(
        f"/api/workflows/{wf_int['id']}/dry-run",
        json={"account_name": "acc_alpha", "sample_reply": "ok"},
        headers=headers,
    )
    assert r_dr_var.status_code == 200
    assert "998877" in r_dr_var.json()["steps"][0]["rendered_preview"]

    # 3. Milestone 3: Circuit breaker auto-pauses after max_consecutive_failures & resets on success
    c1, p1 = wf_service._record_circuit_breaker_outcome(wf_int["id"], succeeded=False)
    assert (c1, p1) == (1, False)
    assert wf_service.get_workflow(wf_int["id"])["enabled"] is True

    c2, p2 = wf_service._record_circuit_breaker_outcome(wf_int["id"], succeeded=False)
    assert (c2, p2) == (2, True)
    assert wf_service.get_workflow(wf_int["id"])["enabled"] is False

    # Re-enabling resets counter
    wf_service.update_workflow(wf_int["id"], enabled=True)
    assert wf_service.get_workflow(wf_int["id"])["consecutive_failures"] == 0

    # Fatal auth error helper & FloodWait extraction helper
    from backend.services.workflow_modules.resilience import (
        extract_flood_wait_seconds,
        is_fatal_auth_error,
    )
    assert is_fatal_auth_error(RuntimeError("AUTH_KEY_UNREGISTERED")) is True
    assert is_fatal_auth_error(RuntimeError("timeout")) is False
    assert extract_flood_wait_seconds(RuntimeError("FLOOD_WAIT_17")) == 17

    # 4. Milestone 4: Dual-branch True/False condition routing in dry-run
    r_br = client.post(
        "/api/workflows",
        json={
            "name": "双分支签到测试",
            "target_bots": ["@branch_demo_bot"],
            "steps": [
                {
                    "id": "cond_1",
                    "type": "condition",
                    "operator": "contains",
                    "keywords": "已签到",
                    "true_step_id": "step_true",
                    "false_step_id": "step_false",
                },
                {"id": "step_false", "type": "send_message", "text": "/checkin"},
                {"id": "step_true", "type": "send_message", "text": "/balance"},
            ],
        },
        headers=headers,
    )
    assert r_br.status_code == 201
    wf_br = r_br.json()

    # True path -> skips step_false, executes step_true
    dr_true = client.post(
        f"/api/workflows/{wf_br['id']}/dry-run",
        json={"sample_reply": "今日已签到"},
        headers=headers,
    ).json()
    statuses_t = {s["id"]: s["status"] for s in dr_true["steps"]}
    assert statuses_t["cond_1"] == "pass"
    assert statuses_t["step_false"] == "skipped"
    assert statuses_t["step_true"] == "pass"

    # False path -> enters step_false
    dr_false = client.post(
        f"/api/workflows/{wf_br['id']}/dry-run",
        json={"sample_reply": "尚未签到"},
        headers=headers,
    ).json()
    statuses_f = {s["id"]: s["status"] for s in dr_false["steps"]}
    assert statuses_f["cond_1"] == "pass"
    assert statuses_f["step_false"] == "pass"


@pytest.mark.asyncio
async def test_multichannel_push_presets_cooldown_control_bot_and_sqlite_history(tmp_path, monkeypatch):
    from backend.services import push_notifications as push_mod
    from backend.services import telegram_control_bot as bot_mod
    from backend.services import workflows as wf_mod
    from backend.services.workflow_modules.history_index import (
        index_workflow_run_entry,
        query_indexed_workflow_history,
    )

    # 1. Milestone 6: Webhook presets (Feishu/WeCom/PushPlus/ntfy)
    feishu_json, _, _ = push_mod.build_webhook_preset_payload("feishu", title="T", body="B")
    assert feishu_json["msg_type"] == "text"
    wecom_json, _, _ = push_mod.build_webhook_preset_payload("wecom", title="T", body="B")
    assert wecom_json["msgtype"] == "markdown"
    _, ntfy_text, ntfy_hdrs = push_mod.build_webhook_preset_payload("ntfy", title="Alert", body="Body")
    assert "Body" in (ntfy_text or "") and ntfy_hdrs["Title"] == "Alert"

    # Multi-channel fan-out + cooldown deduplication
    push_mod.clear_alert_cooldown_cache()
    sent_tg: list[str] = []
    sent_http: list[tuple[str, Any]] = []

    async def _fake_tg(bot_token, chat_id, text, message_thread_id=None):
        sent_tg.append(text)

    class _FakeResp:
        def raise_for_status(self):
            return None

    class _FakeHttp:
        async def post(self, url, json=None, content=None, headers=None):
            sent_http.append((url, json or content))
            return _FakeResp()

    monkeypatch.setattr(push_mod, "send_telegram_bot_message", _fake_tg)
    monkeypatch.setattr(push_mod, "_get_http_client", lambda: _FakeHttp())

    multi_settings = {
        "notify_channels": ["telegram", "webhook"],
        "notify_webhook_url": "https://example.com/hook",
        "notify_webhook_preset": "feishu",
        "notify_cooldown_minutes": 15,
        "telegram_bot_token": "123:tok",
        "telegram_bot_chat_id": "999",
    }
    ok1 = await push_mod.send_system_notification(
        multi_settings, title="失败告警", body="detail", dedupe_key="wf_fail:demo"
    )
    assert ok1 is True
    assert len(sent_tg) == 1
    assert len(sent_http) == 1
    assert sent_http[0][1]["msg_type"] == "text"

    # Second alert with same dedupe_key within cooldown window is suppressed
    ok2 = await push_mod.send_system_notification(
        multi_settings, title="失败告警", body="detail", dedupe_key="wf_fail:demo"
    )
    assert ok2 is False
    assert len(sent_tg) == 1

    # 2. Milestone 7: Telegram Control Bot whitelist + commands
    wf_service = WorkflowService(ai_tools_factory=lambda: None)
    wf_dir = tmp_path / "wf_ctrl_bot"
    wf_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: wf_dir)
    monkeypatch.setattr(wf_mod, "_workflow_service", wf_service)
    wf_demo = wf_service.create_workflow(
        name="每日测试签到",
        target_bots=["@ctrl_bot_demo"],
        steps=[{"type": "send_message", "text": "/sign"}],
    )

    ctrl = bot_mod.TelegramControlBotService()
    bot_replies: list[str] = []

    async def _fake_ctrl_send(bot_token, chat_id, text, message_thread_id=None):
        bot_replies.append(f"{chat_id}:{text}")

    monkeypatch.setattr(bot_mod, "send_telegram_bot_message", _fake_ctrl_send)

    # Unauthorized chat_id MUST be strictly ignored
    ignored = await ctrl.process_update(
        {"message": {"chat": {"id": 111111}, "text": "/status"}},
        bot_token="123:tok",
        allowed_chat_id="999999",
    )
    assert ignored is False
    assert bot_replies == []

    # Authorized /tasks, /pause, /resume
    ok_tasks = await ctrl.process_update(
        {"message": {"chat": {"id": 999999}, "text": "/tasks"}},
        bot_token="123:tok",
        allowed_chat_id="999999",
    )
    assert ok_tasks is True
    assert "每日测试签到" in bot_replies[-1]

    await ctrl.process_update(
        {"message": {"chat": {"id": 999999}, "text": "/pause 每日测试签到"}},
        bot_token="123:tok",
        allowed_chat_id="999999",
    )
    assert wf_service.get_workflow(wf_demo["id"])["enabled"] is False

    await ctrl.process_update(
        {"message": {"chat": {"id": 999999}, "text": f"/resume {wf_demo['id']}"}},
        bot_token="123:tok",
        allowed_chat_id="999999",
    )
    assert wf_service.get_workflow(wf_demo["id"])["enabled"] is True

    # 3. Milestone 8: SQLite WorkflowRunHistory indexing & query
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.core import database as db_mod
    from backend.core.database import Base

    eng = create_engine(f"sqlite:///{tmp_path / 'hist_idx.db'}")
    Base.metadata.create_all(bind=eng)
    sess_local = sessionmaker(bind=eng)
    monkeypatch.setattr(db_mod, "get_session_local", lambda: sess_local)

    written = index_workflow_run_entry(
        wf_demo["id"],
        wf_demo["name"],
        {
            "run_id": "r_idx_1",
            "state": "finished",
            "success": True,
            "account_results": [
                {"account_name": "acc_1", "status": "success", "extracted": "+20 积分", "error": ""}
            ],
        },
    )
    assert written == 1
    rows = query_indexed_workflow_history(workflow_id=wf_demo["id"], limit=10)
    assert len(rows) == 1
    assert rows[0]["account_name"] == "acc_1"
    assert rows[0]["extracted"] == "+20 积分"
    eng.dispose()


def test_security_performance_and_workflow_logic_hardening(tmp_path, monkeypatch):
    """Verify SSRF bypass defense, ReDoS guard, webhook rate-limit/409/413, duplicate remap, mtime cache & headers."""
    from types import SimpleNamespace
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.api.routes import auth as auth_route
    from backend.api.routes import workflows as wf_route
    from backend.core import database as db_mod
    from backend.core.database import Base
    from backend.core.rate_limit import get_rate_limiter
    from backend.services.workflow_modules.history_index import (
        index_workflow_run_entry,
        query_indexed_workflow_history,
    )
    from backend.services.workflows import WorkflowService
    from backend.utils.url_safety import is_safe_outbound_url, validate_safe_regex

    # 1. SSRF obfuscated metadata IP & strict private-network block
    assert is_safe_outbound_url("http://[::ffff:169.254.169.254]/latest/") is False
    assert is_safe_outbound_url("http://2852039166/latest/") is False
    assert is_safe_outbound_url("http://0xa9fea9fe/latest/") is False
    assert is_safe_outbound_url("http://0251.0376.0251.0376/") is False
    assert is_safe_outbound_url("https://example.com/ok\r\nX-Inject: 1") is False
    assert is_safe_outbound_url("http://127.0.0.1:8080/hook", block_private=True) is False
    assert is_safe_outbound_url("http://10.0.0.5/hook", block_private=True) is False
    assert is_safe_outbound_url("http://localhost:8080/hook", block_private=True) is False
    assert is_safe_outbound_url("https://api.example.com/hook", block_private=True) is True

    # 2. ReDoS guard rejects catastrophic nested quantifiers while allowing normal regexes
    assert validate_safe_regex(r"积分\s*[:：]\s*(\d+)") == r"积分\s*[:：]\s*(\d+)"
    with pytest.raises(ValueError, match="嵌套量词"):
        validate_safe_regex(r"(a+)+$")
    with pytest.raises(ValueError, match="长度不能超过"):
        validate_safe_regex("a" * 301)

    # 3. Audit IP resolver ignores spoofed X-Forwarded-For from untrusted public peer
    fake_public_req = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.9"),
        headers={"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"},
    )
    assert auth_route._resolve_request_ip(fake_public_req) == "203.0.113.9"

    # 4. Workflow duplicate_workflow remaps dual-branch IDs, keeps new fields, strips webhook secret
    wf_service = WorkflowService()
    monkeypatch.setattr(wf_service, "_workflows_dir", lambda: tmp_path / "workflows")
    monkeypatch.setattr(wf_route, "get_workflow_service", lambda: wf_service)
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)

    eng = create_engine(f"sqlite:///{tmp_path / 'hardening.db'}")
    Base.metadata.create_all(bind=eng)
    sess_local = sessionmaker(bind=eng)
    monkeypatch.setattr(db_mod, "get_session_local", lambda: sess_local)

    src = wf_service.create_workflow(
        name="双分支定时任务",
        target_bot="@demo_bot",
        trigger_mode="interval",
        interval_minutes=45,
        quiet_hours="23:00-07:00",
        daily_times=["08:00", "20:00"],
        max_consecutive_failures=3,
        webhook_enabled=True,
        steps=[
            {"id": "s_cond", "type": "condition", "operator": "contains", "keywords": "已签到", "true_step_id": "s_ok", "false_step_id": "s_go"},
            {"id": "s_ok", "type": "send_message", "text": "/status"},
            {"id": "s_go", "type": "send_message", "text": "/checkin"},
        ],
    )
    dup = wf_service.duplicate_workflow(src["id"])
    assert dup is not None
    assert dup["interval_minutes"] == 45
    assert dup["quiet_hours"] == "23:00-07:00"
    assert dup["max_consecutive_failures"] == 3
    assert dup["webhook_enabled"] is False
    assert dup["webhook_secret"] == ""
    dup_steps = {s["id"]: s for s in dup["steps"]}
    dup_cond = next(s for s in dup["steps"] if s["type"] == "condition")
    assert dup_cond["id"] != "s_cond"
    assert dup_cond["true_step_id"] in dup_steps and dup_cond["true_step_id"] != "s_ok"
    assert dup_cond["false_step_id"] in dup_steps and dup_cond["false_step_id"] != "s_go"

    # export_workflows never leaks webhook_secret
    exported = wf_service.export_workflows()
    assert all("webhook_secret" not in item for item in exported)

    # 5. create_workflow blocks self-loops; validate_workflow_health detects legacy self-loops & missing branch targets
    with pytest.raises(ValueError, match="循环回路"):
        wf_service.create_workflow(
            name="自环拦截检查",
            target_bot="@demo_bot",
            steps=[
                {"id": "c1", "type": "condition", "operator": "contains", "keywords": "ok", "true_step_id": "c1"},
            ],
        )
    bad_wf = wf_service.create_workflow(
        name="异常分支检查",
        target_bot="@demo_bot",
        steps=[
            {"id": "c1", "type": "condition", "operator": "contains", "keywords": "ok", "false_step_id": "missing_node"},
        ],
    )
    # Simulate legacy persisted workflow containing a self-loop to verify health checker still flags it
    store_data = wf_service._load_store_unlocked()
    for item in store_data.get("workflows", []):
        if item.get("id") == bad_wf["id"]:
            item["steps"][0]["true_step_id"] = "c1"
    wf_service._save_store_unlocked(store_data)
    health = wf_service.validate_workflow_health(bad_wf["id"])
    assert health is not None
    assert health["ok"] is False
    titles = [c["title"] for c in health["checks"]]
    assert any("指向自身" in t for t in titles)
    assert any("目标不存在或已禁用" in t for t in titles)

    # 6. mtime+size store cache & history summary cache + delete_workflow cleans SQLite index
    first_list = wf_service.list_workflows()
    assert wf_service._store_cache_sig is not None
    sig_before = wf_service._store_cache_sig
    second_list = wf_service.list_workflows()
    assert len(second_list) == len(first_list)
    assert wf_service._store_cache_sig == sig_before

    wf_service._save_history_entry(
        src["id"],
        {
            "run_id": "r_del_1",
            "state": "finished",
            "success": True,
            "total_accounts": 1,
            "success_count": 1,
            "failed_count": 0,
            "account_results": [{"account_name": "a1", "status": "success", "extracted": "ok", "error": ""}],
        },
    )
    assert wf_service._get_latest_history_summary(src["id"])["run_id"] == "r_del_1"
    assert src["id"] in wf_service._latest_history_cache
    assert len(query_indexed_workflow_history(workflow_id=src["id"])) == 1

    # 7. Webhook security: disabled -> 409, oversized -> 413, brute force -> 429, security headers present
    client, _headers = _FakeAuthFixture.build_client()
    get_rate_limiter().reset_all()

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.headers.get("x-content-type-options") == "nosniff"
    assert r_health.headers.get("x-frame-options") == "DENY"
    assert "camera=()" in (r_health.headers.get("permissions-policy") or "")
    assert r_health.headers.get("cross-origin-opener-policy") == "same-origin"

    # Unknown /api/* routes return JSON 404 instead of SPA index.html
    r_missing_api = client.get("/api/does-not-exist-endpoint")
    assert r_missing_api.status_code == 404
    assert r_missing_api.json().get("detail") == "Not Found"

    # Disable src -> valid webhook must return 409 Conflict
    wf_service.update_workflow(src["id"], enabled=False)
    r_disabled = client.post(f"/api/workflows/webhook/{src['id']}/{src['webhook_secret']}", json={"k": "v"})
    assert r_disabled.status_code == 409

    # Oversized payload (> 64KB) -> 413
    wf_service.update_workflow(src["id"], enabled=True)
    r_big = client.post(
        f"/api/workflows/webhook/{src['id']}/{src['webhook_secret']}",
        json={"blob": "x" * 70000},
    )
    assert r_big.status_code == 413

    # Brute-forcing wrong secret > 10 times triggers 429
    statuses = [
        client.post(f"/api/workflows/webhook/{src['id']}/bad_secret_{i}").status_code
        for i in range(11)
    ]
    assert statuses[:10] == [403] * 10
    assert statuses[10] == 429

    # Deleting workflow removes both JSON cache and SQLite indexed history rows
    assert wf_service.delete_workflow(src["id"]) is True
    assert src["id"] not in wf_service._latest_history_cache
    assert query_indexed_workflow_history(workflow_id=src["id"]) == []
    eng.dispose()


def test_storage_vacuum_wal_checkpoint_and_sse_headers(tmp_path, monkeypatch):
    """Verify SQLite WAL checkpoint + VACUUM actually executes (fixing broken engine import) and SSE sets anti-buffer headers."""
    from pathlib import Path
    from sqlalchemy import create_engine
    from backend.api.routes import config as cfg_route
    from backend.api.routes import events as events_route
    from backend.core import database as db_mod
    from backend.core.database import Base

    # 1. Verify jose & pyotp are NOT shadowed by root stubs
    import jose
    import pyotp

    repo_root = Path(__file__).resolve().parent.parent
    assert not str(Path(jose.__file__).resolve()).startswith(str(repo_root))
    assert not str(Path(pyotp.__file__).resolve()).startswith(str(repo_root))

    # 2. Verify storage cleanup vacuum_db=True actually succeeds against real SQLite engine
    db_file = tmp_path / "wal_test.db"
    eng = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_mod, "get_engine", lambda: eng)

    class _FakeCfgSvc:
        workdir = tmp_path

    monkeypatch.setattr(cfg_route, "get_config_service", lambda: _FakeCfgSvc())
    client, headers = _FakeAuthFixture.build_client()
    r = client.post(
        "/api/config/storage-cleanup",
        json={"clear_cache": False, "prune_history": False, "vacuum_db": True},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["vacuumed"] is True
    eng.dispose()

    # 3. Verify SSE route configures proxy anti-buffering headers and checks disconnect
    import inspect

    src_code = inspect.getsource(events_route.logs_events)
    assert "X-Accel-Buffering" in src_code
    assert "no-cache" in src_code
    stream_code = inspect.getsource(events_route._logs_event_stream)
    assert "is_disconnected" in stream_code


def test_security_hardening_session_encryption_csp_sqlite_ram_and_sse_wakeup(tmp_path):
    from backend.api.routes import events as events_route
    from backend.core import database as db_mod
    from backend.utils.tg_session import (
        _SESSION_ENC_PREFIX,
        load_session_string_file,
        save_session_string_file,
        session_string_file_path,
    )

    # 1. Encrypted .session_string at rest + lossless decrypt
    plain = "1BVtsOH0Bu_test_session_secret_value_1234567890"
    save_session_string_file(tmp_path, "sec_acc", plain)
    raw_disk = session_string_file_path(tmp_path, "sec_acc").read_text(encoding="utf-8")
    assert raw_disk.startswith(_SESSION_ENC_PREFIX)
    assert plain not in raw_disk
    assert load_session_string_file(tmp_path, "sec_acc") == plain

    # 2. Legacy plaintext .session_string transparently migrates to encrypted format on read
    legacy_path = session_string_file_path(tmp_path, "legacy_acc")
    legacy_path.write_text(plain, encoding="utf-8")
    assert load_session_string_file(tmp_path, "legacy_acc") == plain
    migrated_disk = legacy_path.read_text(encoding="utf-8")
    assert migrated_disk.startswith(_SESSION_ENC_PREFIX)
    assert plain not in migrated_disk

    # 3. Content-Security-Policy header attached on HTTP responses
    client, _headers = _FakeAuthFixture.build_client()
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    csp = health_resp.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp

    # 4. SQLite cache_size capped at -8000 (8 MB) for low-RAM VPS
    with db_mod.get_engine().connect() as conn:
        cache_val = conn.exec_driver_sql("PRAGMA cache_size").scalar()
    assert cache_val == -8000

    # 5. Event-driven SSE subscriber wakeup triggers immediately
    ev = asyncio.Event()
    events_route._LOG_SUBSCRIBERS.add(ev)
    try:
        assert not ev.is_set()
        events_route.notify_task_log_event()
        assert ev.is_set()
    finally:
        events_route._LOG_SUBSCRIBERS.discard(ev)


def test_config_secrets_at_rest_encryption_and_bootstrap_password_cleanup(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.core.auth import create_access_token
    from backend.core.database import Base, get_db
    from backend.core.security import hash_password
    from backend.main import app
    from backend.models.user import User
    from backend.services import users as users_mod
    from backend.services.config import ConfigService
    from backend.utils.secret_box import SECRET_ENC_PREFIX

    # 1. ConfigService encrypts AI key, TG api_hash, global secrets, and snapshot payloads at rest
    cfg = ConfigService()
    cfg.workdir = tmp_path
    cfg.signs_dir = tmp_path / "signs"
    cfg.monitors_dir = tmp_path / "monitors"
    cfg.signs_dir.mkdir(parents=True, exist_ok=True)
    cfg.monitors_dir.mkdir(parents=True, exist_ok=True)

    assert cfg.save_ai_config("sk-secret-ai-key-999", "https://api.example.com/v1", "gpt-4o-mini") is True
    ai_raw = cfg._get_ai_config_file().read_text(encoding="utf-8")
    assert SECRET_ENC_PREFIX in ai_raw
    assert "sk-secret-ai-key-999" not in ai_raw
    assert cfg.get_ai_config()["api_key"] == "sk-secret-ai-key-999"

    assert cfg.save_telegram_config("123456", "super_secret_tg_hash_xyz") is True
    tg_raw = cfg._get_telegram_config_file().read_text(encoding="utf-8")
    assert SECRET_ENC_PREFIX in tg_raw
    assert "super_secret_tg_hash_xyz" not in tg_raw
    assert cfg.get_telegram_config()["api_hash"] == "super_secret_tg_hash_xyz"

    assert cfg.save_global_settings(
        {
            "telegram_bot_token": "999:bot_secret_token",
            "notify_bark_url": "https://api.day.app/secret_bark_key/",
            "global_proxy": "socks5://user:pass@127.0.0.1:1080",
        }
    ) is True
    gs_raw = cfg._get_global_settings_file().read_text(encoding="utf-8")
    assert SECRET_ENC_PREFIX in gs_raw
    assert "999:bot_secret_token" not in gs_raw
    assert "secret_bark_key" not in gs_raw
    assert "user:pass" not in gs_raw
    gs_loaded = cfg.get_global_settings()
    assert gs_loaded["telegram_bot_token"] == "999:bot_secret_token"
    assert gs_loaded["notify_bark_url"] == "https://api.day.app/secret_bark_key/"
    assert gs_loaded["global_proxy"] == "socks5://user:pass@127.0.0.1:1080"

    # Legacy plaintext .openai_config.json migrates transparently on read
    cfg._get_ai_config_file().write_text(
        json.dumps({"api_key": "sk-legacy-plain-key", "base_url": None, "model": "gpt-4o"}),
        encoding="utf-8",
    )
    assert cfg.get_ai_config()["api_key"] == "sk-legacy-plain-key"
    migrated_ai = cfg._get_ai_config_file().read_text(encoding="utf-8")
    assert SECRET_ENC_PREFIX in migrated_ai
    assert "sk-legacy-plain-key" not in migrated_ai

    # Local snapshot encrypts payload on disk and restores losslessly
    snap = cfg.create_config_snapshot("sec-snap")
    snap_raw = (tmp_path / "backups" / f"{snap['id']}.json").read_text(encoding="utf-8")
    assert "payload_enc" in snap_raw
    assert "999:bot_secret_token" not in snap_raw
    assert "sk-legacy-plain-key" not in snap_raw
    cfg.save_global_settings({"telegram_bot_token": "000:overwritten"})
    cfg.restore_config_snapshot(snap["id"])
    assert cfg.get_global_settings()["telegram_bot_token"] == "999:bot_secret_token"

    # 2. Changing admin password deletes .admin_bootstrap_password automatically
    boot_file = tmp_path / ".admin_bootstrap_password"
    boot_file.write_text("temp-bootstrap-secret", encoding="utf-8")
    monkeypatch.setattr(users_mod, "_bootstrap_password_file", lambda: boot_file)

    eng = create_engine(f"sqlite:///{tmp_path / 'boot_cleanup.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    with SessionLocal() as db:
        u = User(username="bootadmin", password_hash=hash_password("OldPass123!"))
        db.add(u)
        db.commit()
        db.refresh(u)
        tok = create_access_token(data={"sub": u.username}, password_hash=u.password_hash)

    def _override_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    saved_ov = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        from fastapi.testclient import TestClient

        tc = TestClient(app)
        resp = tc.put(
            "/api/user/password",
            json={"old_password": "OldPass123!", "new_password": "NewStrongPass456!"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 200
        assert not boot_file.exists()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_ov)
        eng.dispose()









