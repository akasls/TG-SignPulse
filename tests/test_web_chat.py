from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, List

import pytest
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.database import Base, get_db, get_engine
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.web_chat import WebChatService


class FakeWebChatClient:
    def __init__(self, account_name: str):
        self.account_name = account_name
        self.started = False
        self.stopped = False
        self.read_chats: List[int] = []
        self.unread_chats: List[int] = []
        self.archived_chats: List[int] = []
        self.unarchived_chats: List[int] = []
        self.edited: List[tuple[int, int, str]] = []
        self.deleted: List[tuple[int, int]] = []
        self.downloaded_avatars: List[str] = []
        self.sent_thread_ids: List[Any] = []
        self.callbacks: List[tuple[int, int, str]] = []
        self._msg_id = 100
        self._messages: dict[int, List[Any]] = {
            777001: [
                SimpleNamespace(
                    id=100,
                    text="欢迎使用签到机器人",
                    caption=None,
                    date=datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc),
                    outgoing=False,
                    from_user=SimpleNamespace(id=777001, is_self=False, first_name="SignBot", username="sign_bot"),
                    reply_to_message=None,
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(text="📅 每日签到", callback_data="do_checkin", url=None, web_app=None),
                                SimpleNamespace(text="官网", callback_data=None, url="https://example.com", web_app=None),
                            ]
                        ],
                        keyboard=[[SimpleNamespace(text="菜单")]],
                    ),
                ),
                SimpleNamespace(
                    id=99,
                    text="/start",
                    caption=None,
                    date=datetime(2026, 11, 29, 9, 59, tzinfo=timezone.utc),
                    outgoing=True,
                    from_user=SimpleNamespace(id=55555, is_self=True, first_name="Me", username="me"),
                    reply_to_message=None,
                    reply_markup=None,
                ),
            ]
        }

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True
        self.started = False

    async def get_me(self):
        return SimpleNamespace(id=55555, username="me", first_name="Me")

    async def get_dialogs(self, limit=25, from_archive=False):
        if from_archive:
            archived = [
                SimpleNamespace(
                    chat=SimpleNamespace(id=-100999888, title="归档老群", username="old_group", type="supergroup"),
                    top_message=SimpleNamespace(
                        id=10,
                        text="很久以前的消息",
                        caption=None,
                        date=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc),
                    ),
                    unread_messages_count=5,
                    is_pinned=False,
                    folder_id=1,
                )
            ]
            for d in archived[:limit]:
                yield d
            return

        dialogs = [
            SimpleNamespace(
                chat=SimpleNamespace(
                    id=777001,
                    title=None,
                    first_name="SignBot",
                    username="sign_bot",
                    type="bot",
                    photo=SimpleNamespace(small_file_id="thumb_bot_1"),
                    is_forum=False,
                ),
                top_message=self._messages[777001][0],
                unread_messages_count=2,
                is_pinned=True,
                folder_id=0,
            ),
            SimpleNamespace(
                chat=SimpleNamespace(
                    id=-100123456,
                    title="技术交流群",
                    username="dev_group",
                    type="supergroup",
                    photo=None,
                    is_forum=True,
                ),
                top_message=SimpleNamespace(
                    id=50,
                    text=None,
                    caption=None,
                    photo=SimpleNamespace(file_id="p1"),
                    date=datetime(2026, 11, 29, 8, 30, tzinfo=timezone.utc),
                ),
                unread_messages_count=0,
                is_pinned=False,
                folder_id=0,
            ),
        ]
        for d in dialogs[:limit]:
            yield d

    async def get_dialog_filters(self):
        return [
            SimpleNamespace(
                id=2,
                title=SimpleNamespace(text="机器人"),
                emoticon="🤖",
                pinned_peers=[],
                include_peers=[],
                exclude_peers=[],
                contacts=False,
                non_contacts=False,
                groups=False,
                broadcasts=False,
                bots=True,
                exclude_muted=False,
                exclude_read=False,
                exclude_archived=True,
            ),
            SimpleNamespace(
                id=3,
                title=SimpleNamespace(text="群组"),
                emoticon="👥",
                pinned_peers=[],
                include_peers=[],
                exclude_peers=[],
                contacts=False,
                non_contacts=False,
                groups=True,
                broadcasts=False,
                bots=False,
                exclude_muted=False,
                exclude_read=False,
                exclude_archived=True,
            ),
        ]

    async def get_chat(self, peer):
        return SimpleNamespace(id=888002, title=None, first_name="NewBot", username=str(peer), type="bot")

    async def get_chat_history(self, chat_id, limit=30, offset_id=0):
        msgs = list(self._messages.get(chat_id, []))
        if offset_id:
            msgs = [m for m in msgs if m.id < offset_id]
        for m in msgs[:limit]:
            yield m

    async def read_chat_history(self, chat_id, max_id=0):
        self.read_chats.append(chat_id)

    async def mark_chat_unread(self, chat_id):
        self.unread_chats.append(chat_id)

    async def archive_chats(self, chat_ids):
        self.archived_chats.extend(chat_ids)

    async def unarchive_chats(self, chat_ids):
        self.unarchived_chats.extend(chat_ids)

    async def edit_message_text(self, chat_id, message_id, text):
        self.edited.append((chat_id, message_id, text))
        for m in self._messages.get(chat_id, []):
            if m.id == message_id:
                m.text = text
                m.edit_date = datetime(2026, 11, 29, 10, 6, tzinfo=timezone.utc)
                return m
        raise ValueError("Message not found")

    async def download_media(self, file_id, in_memory=True):
        import io

        self.downloaded_avatars.append(file_id)
        return io.BytesIO(b"\xff\xd8\xff\xe0FAKEAVATAR")

    async def get_forum_topics(self, chat_id, limit=25):
        topics = [
            SimpleNamespace(
                id=42,
                title="公告区",
                icon_color="6fb9f0",
                unread_count=3,
                is_pinned=True,
                is_closed=False,
                is_deleted=False,
                date=datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc),
                top_message=SimpleNamespace(text="欢迎阅读群规", caption=None, date=datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)),
            )
        ]
        for t in topics[:limit]:
            yield t

    async def get_discussion_replies(self, chat_id, message_id, limit=20):
        msgs = [
            SimpleNamespace(
                id=501,
                text="请点击 /checkin 查看 <script>alert(1)</script> 规则",
                entities=[
                    SimpleNamespace(type="BOT_COMMAND", offset=4, length=8),
                    SimpleNamespace(type="BOLD", offset=0, length=3),
                ],
                caption=None,
                date=datetime(2026, 11, 29, 9, 10, tzinfo=timezone.utc),
                outgoing=False,
                message_thread_id=message_id,
                from_user=SimpleNamespace(id=20001, is_self=False, first_name="Admin", username="admin"),
                reply_to_message=None,
                reply_markup=None,
            )
        ]
        for m in msgs[:limit]:
            yield m

    async def send_message(self, chat_id, text, reply_to_message_id=None, message_thread_id=None):
        self.sent_thread_ids.append(message_thread_id)
        self._msg_id += 1
        replied = None
        if reply_to_message_id:
            replied = SimpleNamespace(id=reply_to_message_id, text="欢迎使用签到机器人")
        msg = SimpleNamespace(
            id=self._msg_id,
            text=text,
            caption=None,
            date=datetime(2026, 11, 29, 10, 5, tzinfo=timezone.utc),
            outgoing=True,
            from_user=SimpleNamespace(id=55555, is_self=True, first_name="Me", username="me"),
            reply_to_message=replied,
            reply_markup=None,
        )
        self._messages.setdefault(chat_id, []).insert(0, msg)
        return msg

    async def request_callback_answer(self, chat_id, message_id, callback_data):
        self.callbacks.append((chat_id, message_id, callback_data))
        return SimpleNamespace(message="签到成功 +10 积分", url="")

    async def delete_messages(self, chat_id, message_id, revoke=True):
        self.deleted.append((chat_id, message_id))
        self._messages[chat_id] = [m for m in self._messages.get(chat_id, []) if m.id != message_id]


@pytest.mark.asyncio
async def test_web_chat_single_slot_eviction_and_idle_auto_disconnect():
    clients: dict[str, FakeWebChatClient] = {}

    def factory(acc: str):
        c = FakeWebChatClient(acc)
        clients[acc] = c
        return c

    service = WebChatService(
        client_factory=factory,
        idle_ttl_seconds=1.0,
        reaper_interval_seconds=0.1,
    )

    # 1. Initially 0 connections
    assert service.get_status()["connected"] is False

    # 2. Connect acc_a
    dialogs_a = await service.list_dialogs("acc_a")
    assert len(dialogs_a) == 2
    assert service.get_status()["active_account"] == "acc_a"
    assert clients["acc_a"].started is True

    # 3. Switching to acc_b MUST immediately stop acc_a (strict single-slot VPS protection)
    await service.list_dialogs("acc_b")
    assert clients["acc_a"].stopped is True
    assert clients["acc_b"].started is True
    assert service.get_status()["active_account"] == "acc_b"

    # 4. After idle TTL expires, reaper automatically disconnects acc_b
    await asyncio.sleep(1.3)
    assert clients["acc_b"].stopped is True
    assert service.get_status()["connected"] is False
    await service.shutdown()


@pytest.fixture
def authed_web_chat_client(monkeypatch):
    from backend.services import web_chat as wc_module

    fake_clients: dict[str, FakeWebChatClient] = {}

    def factory(acc: str):
        c = FakeWebChatClient(acc)
        fake_clients[acc] = c
        return c

    test_service = WebChatService(client_factory=factory, idle_ttl_seconds=90.0)
    monkeypatch.setattr(wc_module, "_web_chat_service", test_service)

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    db = next(get_db())
    user = db.query(User).filter(User.username == "wf_test_user").first()
    if not user:
        user = User(username="wf_test_user", password_hash=hash_password("ValidPass123!"))
        db.add(user)
        db.commit()
        db.refresh(user)
    token = create_access_token(data={"sub": user.username})
    headers = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    yield client, headers, test_service, fake_clients


def test_web_chat_api_full_flow_and_security(authed_web_chat_client):
    client, headers, _service, fake_clients = authed_web_chat_client

    # 1. Auth required
    assert client.get("/api/web-chat/status").status_code == 401

    # 2. Path traversal / illegal account name rejected
    assert client.get("/api/web-chat/dialogs?account_name=..:evil", headers=headers).status_code == 400

    # 3. List dialogs
    res = client.get("/api/web-chat/dialogs?account_name=acc_chat", headers=headers)
    assert res.status_code == 200
    dialogs = res.json()
    assert len(dialogs) == 2
    assert dialogs[0]["title"] == "SignBot"
    assert dialogs[0]["unread_count"] == 2
    assert dialogs[1]["last_message"] == "[photo]"

    # 4. Resolve @username link
    res_target = client.post(
        "/api/web-chat/resolve",
        json={"account_name": "acc_chat", "target": "https://t.me/new_helper_bot"},
        headers=headers,
    )
    assert res_target.status_code == 200
    assert res_target.json()["chat_id"] == 888002

    # 5. Retired WebChat messaging/mutation/media endpoints must strictly return 410 Gone
    retired_get_paths = [
        "/api/web-chat/messages?account_name=acc_chat&chat_id=777001",
        "/api/web-chat/media?account_name=acc_chat&chat_id=777001&message_id=100",
        "/api/web-chat/search?account_name=acc_chat&query=hello",
        "/api/web-chat/snippets",
    ]
    for path in retired_get_paths:
        assert client.get(path, headers=headers).status_code == 410, path

    # 5b. Read-only avatar thumbnail endpoint for ChatPickerModal (authenticated + LRU cached)
    assert client.get("/api/web-chat/avatar?account_name=acc_chat&file_id=thumb_bot_1").status_code == 401
    avatar_res = client.get(
        "/api/web-chat/avatar?account_name=acc_chat&file_id=thumb_bot_1",
        headers=headers,
    )
    assert avatar_res.status_code == 200
    assert avatar_res.headers["content-type"] == "image/jpeg"
    assert avatar_res.content.startswith(b"\xff\xd8\xff\xe0")
    # Second request hits in-memory LRU cache without downloading again
    avatar_res_cached = client.get(
        "/api/web-chat/avatar?account_name=acc_chat&file_id=thumb_bot_1",
        headers=headers,
    )
    assert avatar_res_cached.status_code == 200
    assert fake_clients["acc_chat"].downloaded_avatars == ["thumb_bot_1"]

    retired_post_paths = [
        "/api/web-chat/send",
        "/api/web-chat/click-button",
        "/api/web-chat/edit",
        "/api/web-chat/mark-read",
        "/api/web-chat/archive",
        "/api/web-chat/delete",
        "/api/web-chat/send-media",
        "/api/web-chat/forward",
        "/api/web-chat/pin",
        "/api/web-chat/mute",
        "/api/web-chat/snippets",
    ]
    for path in retired_post_paths:
        assert client.post(path, json={}, headers=headers).status_code == 410, path
    assert client.delete("/api/web-chat/snippets/def_start", headers=headers).status_code == 410

    # 6. Telegram native folders & folder filtering & lazy archive separation (active picker routes)
    folders_res = client.get("/api/web-chat/folders?account_name=acc_chat", headers=headers)
    assert folders_res.status_code == 200
    folder_items = folders_res.json()
    assert [f["title"] for f in folder_items] == ["机器人", "群组"]

    # Filter dialogs by "机器人" folder (id=2) -> only SignBot returned, not groups or archived
    bot_folder_res = client.get(
        "/api/web-chat/dialogs?account_name=acc_chat&folder_id=2",
        headers=headers,
    )
    assert bot_folder_res.status_code == 200
    assert [d["chat_id"] for d in bot_folder_res.json()] == [777001]

    # Explicit archived=true fetches ONLY archived dialogs; default archived=false never includes them
    arch_res = client.get(
        "/api/web-chat/dialogs?account_name=acc_chat&archived=true",
        headers=headers,
    )
    assert arch_res.status_code == 200
    arch_dialogs = arch_res.json()
    assert len(arch_dialogs) == 1
    assert arch_dialogs[0]["chat_id"] == -100999888
    assert arch_dialogs[0]["is_archived"] is True

    # 7. Forum topics lookup remains active for workflow topic picker
    assert dialogs[1]["is_forum"] is True
    topics_res = client.get("/api/web-chat/topics?account_name=acc_chat&chat_id=-100123456", headers=headers)
    assert topics_res.status_code == 200
    assert topics_res.json()[0]["id"] == 42
    assert topics_res.json()[0]["title"] == "公告区"

    # 8. Explicit disconnect frees connection & clears cache immediately
    disc_res = client.post("/api/web-chat/disconnect", json={}, headers=headers)
    assert disc_res.status_code == 200
    assert disc_res.json()["connected"] is False
    assert fake_clients["acc_chat"].stopped is True
    assert len(_service._avatar_cache) == 0


@pytest.mark.asyncio
async def test_web_chat_never_calls_interactive_start_and_uses_real_session_name(
    tmp_path, monkeypatch
):
    from backend.services import web_chat as web_chat_mod

    class _PyrogramStyleUnauthorizedClient:
        def __init__(self):
            self.is_connected = False
            self.is_initialized = False
            self.start_called = False
            self.disconnected = False

        async def connect(self):
            self.is_connected = True
            return False  # Unauthorized session!

        async def start(self):
            self.start_called = True
            raise AssertionError("Interactive start() must never be called for Pyrogram clients")

        async def disconnect(self):
            self.is_connected = False
            self.disconnected = True

    fake_unauth = _PyrogramStyleUnauthorizedClient()
    svc = WebChatService(client_factory=lambda _acc: fake_unauth)
    with pytest.raises(ValueError, match="登录已失效或未授权"):
        await svc.list_dialogs("expired_acc")
    assert fake_unauth.start_called is False
    assert fake_unauth.disconnected is True

    # File-based .session must pass real account_name (never "webchat_<acc>")
    session_dir = tmp_path / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "real_acc.session").write_bytes(b"sqlite-placeholder")

    captured_kwargs: dict = {}

    def _fake_get_client(**kwargs):
        captured_kwargs.update(kwargs)
        return fake_unauth

    monkeypatch.setattr(
        web_chat_mod,
        "get_settings",
        lambda: SimpleNamespace(resolve_session_dir=lambda: session_dir),
    )
    monkeypatch.setattr(web_chat_mod, "get_session_mode", lambda: "file")
    monkeypatch.setattr(web_chat_mod, "load_session_string_file", lambda _d, _a: None)
    monkeypatch.setattr(web_chat_mod, "get_client", _fake_get_client)
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_telegram_config=lambda: {"api_id": "12345", "api_hash": "hash123"},
            get_global_settings=lambda: {},
        ),
    )

    real_svc = WebChatService()
    real_svc._build_client("real_acc")
    assert captured_kwargs["in_memory"] is False
    assert captured_kwargs["name"] == "real_acc"

