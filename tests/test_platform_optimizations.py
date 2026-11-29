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

    # Export returns exact session string
    exp = client.get("/api/accounts/imported_acc/session-string", headers=headers)
    assert exp.status_code == 200
    assert exp.json()["session_string"] == fake_session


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

    # 1. On-demand media download + LRU cache hit on second call
    m1 = client.get(
        "/api/web-chat/media?account_name=acc_m&chat_id=777&message_id=10",
        headers=headers,
    )
    assert m1.status_code == 200
    assert m1.content.startswith(b"\xff\xd8\xff\xe0")
    m2 = client.get(
        "/api/web-chat/media?account_name=acc_m&chat_id=777&message_id=10",
        headers=headers,
    )
    assert m2.status_code == 200
    assert fake_client.download_calls == 1  # served from bounded LRU cache

    # 2. Send image & document media
    up_img = client.post(
        "/api/web-chat/send-media",
        data={"account_name": "acc_m", "chat_id": "777", "caption": "pic"},
        files={"file": ("demo.jpg", b"\xff\xd8\xff\xe0IMG", "image/jpeg")},
        headers=headers,
    )
    assert up_img.status_code == 200
    assert up_img.json()["id"] == 301
    assert len(fake_client.sent_photos) == 1

    up_doc = client.post(
        "/api/web-chat/send-media",
        data={"account_name": "acc_m", "chat_id": "777", "caption": "doc"},
        files={"file": ("note.txt", b"hello world", "text/plain")},
        headers=headers,
    )
    assert up_doc.status_code == 200
    assert up_doc.json()["id"] == 302
    assert len(fake_client.sent_docs) == 1

    # 3. Forward message
    fwd = client.post(
        "/api/web-chat/forward",
        json={"account_name": "acc_m", "from_chat_id": 777, "message_id": 10, "to_chat_id": 888},
        headers=headers,
    )
    assert fwd.status_code == 200
    assert fake_client.forwarded == [(777, 10, 888)]

    # 4. Remote search
    sr = client.get(
        "/api/web-chat/search?account_name=acc_m&chat_id=777&query=hello",
        headers=headers,
    )
    assert sr.status_code == 200
    assert sr.json()[0]["text"] == "hit: hello"

    # 5. Pin & Mute dialog
    pin_res = client.post(
        "/api/web-chat/pin",
        json={"account_name": "acc_m", "chat_id": 777, "pinned": True},
        headers=headers,
    )
    assert pin_res.status_code == 200
    assert fake_client.pinned == [(777, True)]

    mute_res = client.post(
        "/api/web-chat/mute",
        json={"account_name": "acc_m", "chat_id": 777, "muted": True},
        headers=headers,
    )
    assert mute_res.status_code == 200
    assert fake_client.muted == [(777, True)]
