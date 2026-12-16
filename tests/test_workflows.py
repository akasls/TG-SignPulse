from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, List

import pytest
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.config import Settings
from backend.core.database import Base, get_db, get_engine
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.workflows import WorkflowService, get_builtin_templates
from backend.utils.telegram_links import (
    button_text_matches,
    extract_bot_start_links_from_message,
    extract_join_targets_from_message,
    parse_bot_url,
    parse_delay_seconds,
    parse_join_target,
    parse_join_targets_text,
    solve_simple_math_expression,
)


# ---------------------------------------------------------------------------
# 1. Unit tests for Telegram URL / link parser
# ---------------------------------------------------------------------------


def test_parse_bot_url_variants():
    p1 = parse_bot_url("https://t.me/demo_sign_bot?start=ref_123")
    assert p1.username == "demo_sign_bot"
    assert p1.start_param == "ref_123"
    assert p1.peer == "demo_sign_bot"

    p2 = parse_bot_url("t.me/MyBot")
    assert p2.username == "MyBot"
    assert p2.start_param is None

    p3 = parse_bot_url("tg://resolve?domain=tg_helper_bot&start=hello")
    assert p3.username == "tg_helper_bot"
    assert p3.start_param == "hello"

    p4 = parse_bot_url("@simple_bot")
    assert p4.username == "simple_bot"

    p5 = parse_bot_url("-1001234567890")
    assert p5.chat_id == -1001234567890
    assert p5.peer == -1001234567890

    with pytest.raises(ValueError):
        parse_bot_url("https://t.me/+PrivateInviteHash")
    with pytest.raises(ValueError):
        parse_bot_url("https://example.com/not_telegram")
    with pytest.raises(ValueError):
        parse_bot_url("")


def test_parse_join_targets_variants():
    t_invite = parse_join_target("https://t.me/+AbCdEf12345")
    assert t_invite is not None
    assert t_invite.is_invite is True
    assert t_invite.target == "https://t.me/+AbCdEf12345"

    t_legacy = parse_join_target("https://t.me/joinchat/XYZ999")
    assert t_legacy is not None
    assert t_legacy.is_invite is True
    assert t_legacy.target == "https://t.me/joinchat/XYZ999"

    t_tg_join = parse_join_target("tg://join?invite=SecretHash")
    assert t_tg_join is not None
    assert t_tg_join.is_invite is True
    assert t_tg_join.target == "https://t.me/+SecretHash"

    t_public = parse_join_target("https://t.me/public_channel/42")
    assert t_public is not None
    assert t_public.is_invite is False
    assert t_public.target == "public_channel"

    # Non-joinable or bot start links rejected
    assert parse_join_target("https://t.me/share/url?url=abc") is None
    assert parse_join_target("https://t.me/addstickers/pack") is None
    assert parse_join_target("https://t.me/some_bot?start=123", skip_bot_links=True) is None

    # Batch deduplication
    batch = parse_join_targets_text(
        "https://t.me/chan_one\n@CHAN_ONE\nhttps://t.me/+InvHash1, t.me/group_two"
    )
    assert [item.target for item in batch] == [
        "chan_one",
        "https://t.me/+InvHash1",
        "group_two",
    ]


def test_extract_join_targets_from_message():
    msg = SimpleNamespace(
        text="请先加入 @extra_group 和 @demo_sign_bot 还有 https://t.me/chan_from_text/10",
        caption=None,
        entities=[
            SimpleNamespace(type="text_link", url="https://t.me/+HiddenInvite"),
        ],
        caption_entities=[],
        reply_markup=SimpleNamespace(
            inline_keyboard=[
                [
                    SimpleNamespace(text="📢 频道1", url="https://t.me/req_channel", callback_data=None),
                    SimpleNamespace(text="🔒 私密群", url="https://t.me/+PrivateGrp", callback_data=None),
                ],
                [
                    SimpleNamespace(text="✅ 我已加入", url=None, callback_data="verify_join"),
                ],
            ]
        ),
    )

    targets = extract_join_targets_from_message(msg, exclude_usernames=["demo_sign_bot"])
    extracted = [t.target for t in targets]
    assert extracted == [
        "req_channel",
        "https://t.me/+PrivateGrp",
        "https://t.me/+HiddenInvite",
        "chan_from_text",
        "extra_group",
    ]


def test_button_match_and_delay():
    assert button_text_matches("签到", "📅 每日签到")
    assert button_text_matches("我已加入", "✅ 我已加入，立即验证")
    assert not button_text_matches("签到", "个人中心")

    assert parse_delay_seconds("2.5") == 2.5
    r = parse_delay_seconds("1-3")
    assert 1.0 <= r <= 3.0
    assert parse_delay_seconds("bad", default=1.5) == 1.5


# ---------------------------------------------------------------------------
# 2. Fake Telegram client & Workflow execution engine tests
# ---------------------------------------------------------------------------


class UserAlreadyParticipantError(Exception):
    pass


class FakeTelegramClient:
    def __init__(self, account_name: str, *, include_menu: bool = True):
        self.account_name = account_name
        self.include_menu = include_menu
        self.sent_messages: List[tuple[Any, str]] = []
        self.joined_chats: List[str] = []
        self.callbacks: List[tuple[Any, int, Any]] = []
        self._msg_id = 100
        self._history: List[Any] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def get_chat(self, peer):
        if peer == "demo_sign_bot":
            return SimpleNamespace(id=777001, username="demo_sign_bot", first_name="DemoSignBot")
        return SimpleNamespace(id=999001, username=str(peer), first_name=str(peer))

    async def send_message(self, chat_id, text):
        self.sent_messages.append((chat_id, text))
        self._msg_id += 1
        sent = SimpleNamespace(
            id=self._msg_id,
            text=text,
            caption=None,
            from_user=SimpleNamespace(is_self=True),
            reply_markup=None,
        )
        self._history.insert(0, sent)

        # Simulate bot replying to /start with required channels + verify button
        if text.startswith("/start"):
            self._msg_id += 1
            bot_reply = SimpleNamespace(
                id=self._msg_id,
                text="请先加入群组 @extra_group 才能使用机器人",
                caption=None,
                entities=[],
                caption_entities=[],
                from_user=SimpleNamespace(is_self=False),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [
                            SimpleNamespace(text="加入主频道", url="https://t.me/req_chan_a", callback_data=None),
                            SimpleNamespace(text="加入交流群", url="https://t.me/+InviteXYZ", callback_data=None),
                        ],
                        [
                            SimpleNamespace(text="✅ 我已加入", url=None, callback_data="check_sub"),
                        ],
                    ],
                    keyboard=None,
                ),
            )
            self._history.insert(0, bot_reply)
        return sent

    async def join_chat(self, target):
        if target == "already_joined_chan":
            raise UserAlreadyParticipantError("USER_ALREADY_PARTICIPANT")
        self.joined_chats.append(target)
        return SimpleNamespace(id=12345, title=target)

    async def request_callback_answer(self, chat_id, message_id, callback_data):
        self.callbacks.append((chat_id, message_id, callback_data))
        if callback_data == "check_sub" and self.include_menu:
            self._msg_id += 1
            menu_msg = SimpleNamespace(
                id=self._msg_id,
                text="验证通过！欢迎使用",
                caption=None,
                from_user=SimpleNamespace(is_self=False),
                reply_markup=SimpleNamespace(
                    inline_keyboard=None,
                    keyboard=[[SimpleNamespace(text="📅 每日签到"), SimpleNamespace(text="👤 个人中心")]],
                ),
            )
            self._history.insert(0, menu_msg)
        return SimpleNamespace(message="验证通过")

    async def get_chat_history(self, chat_id, limit=10):
        for msg in self._history[:limit]:
            yield msg


@pytest.mark.asyncio
async def test_workflow_end_to_end_multi_account_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    clients: dict[str, FakeTelegramClient] = {}

    def factory(account_name: str):
        client = FakeTelegramClient(account_name)
        clients[account_name] = client
        return client

    service = WorkflowService(client_factory=factory)
    wf = service.create_workflow(
        name="自动激活 DemoBot",
        description="启动机器人、自动加群、点击验证和菜单",
        account_names=["acc_1", "acc_2"],
        account_interval="0",
        steps=[
            {"type": "start_bot", "bot_url": "https://t.me/demo_sign_bot?start=ref_88", "wait_reply_seconds": 0},
            {
                "type": "auto_join_required",
                "verify_button_text": "我已加入",
                "resend_start_after_join": False,
                "join_interval": "0",
                "wait_timeout": 2,
            },
            {"type": "click_button", "button_text": "每日签到", "wait_timeout": 2, "optional": False},
            {"type": "click_button", "button_text": "不存在的可选按钮", "wait_timeout": 1, "optional": True},
            {
                "type": "join_chat",
                "targets": "https://t.me/already_joined_chan\n@manual_chan",
                "join_interval": "0",
            },
            {"type": "send_message", "text": "/balance", "wait_reply_seconds": 0},
            {"type": "wait", "seconds": "0"},
        ],
    )

    await service.start_workflow_run(wf["id"])

    # Wait for background workflow task to complete
    for _ in range(240):
        st = service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    final_status = service.get_run_status(wf["id"])
    assert final_status["state"] == "finished"
    assert final_status["success"] is True
    assert final_status["total_accounts"] == 2
    assert final_status["success_count"] == 2
    assert final_status["failed_count"] == 0

    for acc in ("acc_1", "acc_2"):
        c = clients[acc]
        assert (777001, "/start ref_88") in c.sent_messages
        assert (777001, "📅 每日签到") in c.sent_messages
        assert (777001, "/balance") in c.sent_messages
        assert "req_chan_a" in c.joined_chats
        assert "https://t.me/+InviteXYZ" in c.joined_chats
        assert "extra_group" in c.joined_chats
        assert "manual_chan" in c.joined_chats
        assert any(cb[2] == "check_sub" for cb in c.callbacks)

    history = service.get_history(wf["id"])
    assert len(history) == 1
    assert history[0]["success"] is True


@pytest.mark.asyncio
async def test_workflow_required_button_missing_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    service = WorkflowService(client_factory=lambda acc: FakeTelegramClient(acc, include_menu=False))
    wf = service.create_workflow(
        name="必点按钮失败测试",
        account_names=["acc_fail"],
        account_interval="0",
        steps=[
            {"type": "start_bot", "bot_url": "@demo_sign_bot", "wait_reply_seconds": 0},
            {"type": "click_button", "button_text": "根本不存在的按钮", "wait_timeout": 1, "optional": False},
        ],
    )
    await service.start_workflow_run(wf["id"])
    for _ in range(80):
        st = service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st = service.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is False
    assert st["failed_count"] == 1
    assert "未找到" in st["account_results"][0]["error"]


# ---------------------------------------------------------------------------
# 3. API Route & Auth Integration Tests
# ---------------------------------------------------------------------------


@pytest.fixture
def authed_workflow_client(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    from backend.services import workflows as wf_module

    test_service = WorkflowService(client_factory=lambda acc: FakeTelegramClient(acc))
    monkeypatch.setattr(wf_module, "_workflow_service", test_service)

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
    yield client, headers, token, test_service


def test_workflow_api_crud_security_and_run(authed_workflow_client):
    client, headers, token, _service = authed_workflow_client

    # 1. Auth required
    assert client.get("/api/workflows").status_code == 401

    # 2. Templates endpoint
    tpl_res = client.get("/api/workflows/templates", headers=headers)
    assert tpl_res.status_code == 200
    templates = tpl_res.json()
    assert len(templates) == len(get_builtin_templates())

    # 3. Validation error on invalid bot url
    bad_res = client.post(
        "/api/workflows",
        json={
            "name": "Bad WF",
            "account_names": ["*"],
            "steps": [{"type": "start_bot", "bot_url": "https://example.com/nope"}],
        },
        headers=headers,
    )
    assert bad_res.status_code == 422

    # 4. Create workflow
    create_res = client.post(
        "/api/workflows",
        json={
            "name": "API 测试工作流",
            "description": "自动化测试",
            "account_names": ["acc_api"],
            "account_interval": "0",
            "steps": [
                {"type": "start_bot", "bot_url": "https://t.me/demo_sign_bot?start=api1", "wait_reply_seconds": 0},
                {"type": "auto_join_required", "verify_button_text": "我已加入", "join_interval": "0", "wait_timeout": 2},
            ],
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    wf = create_res.json()
    wf_id = wf["id"]

    # 5. List & Get & Update
    assert any(item["id"] == wf_id for item in client.get("/api/workflows", headers=headers).json())
    assert client.get(f"/api/workflows/{wf_id}", headers=headers).status_code == 200

    upd_res = client.put(
        f"/api/workflows/{wf_id}",
        json={"name": "API 测试工作流-已更新"},
        headers=headers,
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["name"] == "API 测试工作流-已更新"

    # 6. Duplicate
    dup_res = client.post(f"/api/workflows/{wf_id}/duplicate", headers=headers)
    assert dup_res.status_code == 201
    dup_id = dup_res.json()["id"]
    assert dup_id != wf_id

    # 7. Path traversal / illegal ID defense
    assert client.get("/api/workflows/..:evil", headers=headers).status_code == 400
    assert client.get("/api/workflows/con", headers=headers).status_code == 400

    # 8. Start run & WebSocket stream & History
    run_res = client.post(f"/api/workflows/{wf_id}/run/start", json={}, headers=headers)
    assert run_res.status_code == 200

    with client.websocket_connect(f"/api/workflows/ws/{wf_id}") as ws:
        ws.send_json({"type": "auth", "token": token})
        received_done = False
        for _ in range(30):
            data = ws.receive_json()
            if data.get("type") == "done":
                received_done = True
                assert data.get("success") is True
                break
        assert received_done

    hist_res = client.get(f"/api/workflows/{wf_id}/history", headers=headers)
    assert hist_res.status_code == 200
    assert len(hist_res.json()) >= 1
    assert hist_res.json()[0]["success"] is True

    # 9. Delete both
    assert client.delete(f"/api/workflows/{wf_id}", headers=headers).status_code == 200
    assert client.delete(f"/api/workflows/{dup_id}", headers=headers).status_code == 200
    assert client.get(f"/api/workflows/{wf_id}", headers=headers).status_code == 404


# ---------------------------------------------------------------------------
# 4. Group-Join Bot Verification & Canvas Graph Tests
# ---------------------------------------------------------------------------


def test_solve_simple_math_and_guard_links():
    assert solve_simple_math_expression("欢迎入群，请计算 12 + 7 = ?") == "19"
    assert solve_simple_math_expression("6 × 7 = ?") == "42"
    assert solve_simple_math_expression("3 + 4 * 2") == "11"
    assert solve_simple_math_expression("请回答 15 减 6 等于多少") == "9"
    assert solve_simple_math_expression("今天日期是 2026-11-29 12:30") is None

    msg = SimpleNamespace(
        text="请点击下方按钮完成验证",
        caption=None,
        entities=[],
        caption_entities=[],
        reply_markup=SimpleNamespace(
            inline_keyboard=[
                [SimpleNamespace(text="👉 点我验证", url="https://t.me/GuardVerifyBot?start=grp_12345", callback_data=None)]
            ]
        ),
    )
    links = extract_bot_start_links_from_message(msg)
    assert len(links) == 1
    assert links[0].username == "GuardVerifyBot"
    assert links[0].start_param == "grp_12345"


class FakeGroupVerifyClient:
    """Simulates joining groups with 4 different bot verification challenges."""

    def __init__(self, mode: str):
        self.mode = mode
        self.joined: List[str] = []
        self.sent: List[tuple[Any, str]] = []
        self.clicked_callbacks: List[tuple[Any, int, Any]] = []
        self._histories: dict[Any, List[Any]] = {}
        self._msg_id = 500

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def get_me(self):
        return SimpleNamespace(id=55555, username="test_member", first_name="Tester")

    async def get_chat(self, peer):
        if peer == "GuardVerifyBot":
            return SimpleNamespace(id=888001, username="GuardVerifyBot", first_name="GuardBot")
        return SimpleNamespace(id=-1009001, username=str(peer), title=str(peer))

    async def join_chat(self, target):
        self.joined.append(target)
        chat_id = -1009001
        self._msg_id += 1
        if self.mode == "direct_button":
            msg = SimpleNamespace(
                id=self._msg_id,
                text="欢迎 @test_member，请点击下方按钮证明你不是机器人",
                caption=None,
                photo=None,
                entities=[],
                caption_entities=[],
                from_user=SimpleNamespace(is_self=False, is_bot=True),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [SimpleNamespace(text="✅ 我不是机器人", callback_data="human_ok", url=None)]
                    ],
                    keyboard=None,
                ),
            )
            self._histories[chat_id] = [msg]
        elif self.mode == "pm_guard_bot":
            msg = SimpleNamespace(
                id=self._msg_id,
                text="欢迎 @test_member，请点击按钮前往私聊完成入群验证",
                caption=None,
                photo=None,
                entities=[],
                caption_entities=[],
                from_user=SimpleNamespace(is_self=False, is_bot=True),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [SimpleNamespace(text="🔐 前往验证", url="https://t.me/GuardVerifyBot?start=verify_555", callback_data=None)]
                    ],
                    keyboard=None,
                ),
            )
            self._histories[chat_id] = [msg]
        elif self.mode == "math_captcha":
            msg = SimpleNamespace(
                id=self._msg_id,
                text="欢迎 @test_member，入群验证：请计算 14 + 9 = ?",
                caption=None,
                photo=None,
                entities=[],
                caption_entities=[],
                from_user=SimpleNamespace(is_self=False, is_bot=True),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [
                            SimpleNamespace(text="21", callback_data="ans_21", url=None),
                            SimpleNamespace(text="23", callback_data="ans_23", url=None),
                            SimpleNamespace(text="25", callback_data="ans_25", url=None),
                        ]
                    ],
                    keyboard=None,
                ),
            )
            self._histories[chat_id] = [msg]
        elif self.mode == "image_captcha":
            msg = SimpleNamespace(
                id=self._msg_id,
                text=None,
                caption="欢迎 @test_member，请看图选择正确的验证图标",
                photo=SimpleNamespace(file_id="fake_photo_id"),
                entities=[],
                caption_entities=[],
                from_user=SimpleNamespace(is_self=False, is_bot=True),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [
                            SimpleNamespace(text="🍎 苹果", callback_data="img_1", url=None),
                            SimpleNamespace(text="🚗 汽车", callback_data="img_2", url=None),
                            SimpleNamespace(text="🐶 小狗", callback_data="img_3", url=None),
                        ]
                    ],
                    keyboard=None,
                ),
            )
            self._histories[chat_id] = [msg]
        return SimpleNamespace(id=chat_id, title=target)

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))
        self._msg_id += 1
        if chat_id == 888001 and text == "/start verify_555":
            self._histories[888001] = [
                SimpleNamespace(
                    id=self._msg_id + 1,
                    text="请点击确认完成入群验证",
                    caption=None,
                    photo=None,
                    entities=[],
                    caption_entities=[],
                    from_user=SimpleNamespace(is_self=False, is_bot=True),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="点击验证", callback_data="pm_pass", url=None)]
                        ],
                        keyboard=None,
                    ),
                )
            ]
        return SimpleNamespace(id=self._msg_id, text=text)

    async def request_callback_answer(self, chat_id, message_id, callback_data):
        self.clicked_callbacks.append((chat_id, message_id, callback_data))
        return SimpleNamespace(message="验证通过")

    async def download_media(self, file_id, in_memory=True):
        import io

        return io.BytesIO(b"\xff\xd8\xff\xe0FAKEJPEG")

    async def get_chat_history(self, chat_id, limit=10):
        for msg in self._histories.get(chat_id, [])[:limit]:
            yield msg


class FakeAITools:
    async def choose_options_by_image(self, image, query, options, system_prompt=None):
        return [2]  # selects "🚗 汽车"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "expected_cb"),
    [
        ("direct_button", "human_ok"),
        ("pm_guard_bot", "pm_pass"),
        ("math_captcha", "ans_23"),
        ("image_captcha", "img_2"),
    ],
)
async def test_group_join_bot_verification_all_modes(monkeypatch, tmp_path, mode, expected_cb):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    fake_client = FakeGroupVerifyClient(mode)
    service = WorkflowService(
        client_factory=lambda _acc: fake_client,
        ai_tools_factory=lambda: FakeAITools(),
    )
    wf = service.create_workflow(
        name=f"入群验证-{mode}",
        account_names=["acc_verify"],
        account_interval="0",
        steps=[
            {
                "type": "join_chat",
                "targets": "https://t.me/guarded_group",
                "auto_verify_group": True,
                "verify_timeout": 2,
                "use_ai_verify": True,
            }
        ],
    )
    await service.start_workflow_run(wf["id"])
    for _ in range(100):
        st = service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st = service.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is True
    assert any(cb[2] == expected_cb for cb in fake_client.clicked_callbacks)


def test_canvas_edges_resolve_execution_order(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    service = WorkflowService()
    wf = service.create_workflow(
        name="画布连线顺序测试",
        account_names=["*"],
        steps=[
            {"id": "step_b", "type": "wait", "seconds": "1", "x": 600, "y": 170},
            {"id": "step_a", "type": "start_bot", "bot_url": "@demo_sign_bot", "x": 320, "y": 170},
        ],
        edges=[
            {"id": "e1", "source": "trigger", "target": "step_a"},
            {"id": "e2", "source": "step_a", "target": "step_b"},
        ],
    )
    ordered = service._order_steps_from_graph(wf)
    assert [s["id"] for s in ordered] == ["step_a", "step_b"]


def test_workflow_schedule_triggers_validation_and_persistence(authed_workflow_client):
    client, headers, _token, _service = authed_workflow_client

    # Invalid HH:MM rejected
    bad = client.post(
        "/api/workflows",
        json={
            "name": "错误时间测试",
            "trigger_mode": "daily",
            "schedule_time": "25:99",
            "steps": [{"type": "wait", "seconds": "1"}],
        },
        headers=headers,
    )
    assert bad.status_code == 422

    # Valid daily random range task
    res = client.post(
        "/api/workflows",
        json={
            "name": "每日定时签到",
            "trigger_mode": "range",
            "range_start": "08:00",
            "range_end": "09:30",
            "enabled": True,
            "steps": [
                {"type": "start_bot", "bot_url": "@demo_sign_bot"},
                {"type": "click_button", "button_text": "签到"},
            ],
        },
        headers=headers,
    )
    assert res.status_code == 201
    wf = res.json()
    assert wf["trigger_mode"] == "range"
    assert wf["range_start"] == "08:00"
    assert wf["range_end"] == "09:30"
    assert wf["enabled"] is True

    # Pause scheduled workflow
    upd = client.put(
        f"/api/workflows/{wf['id']}",
        json={"enabled": False},
        headers=headers,
    )
    assert upd.status_code == 200
    assert upd.json()["enabled"] is False


# ---------------------------------------------------------------------------
# 5. New 5-Node Workflow Tests: Trigger Target, Delay After, Busy-Group Own
#    Message Filtering, Bot Check-in Smart Verify, Mini App Verify, Check Result
# ---------------------------------------------------------------------------


class FakeBusyGroupAndWebAppClient:
    """Simulates busy group chat with many messages, other users' captchas, and Mini App buttons."""

    def __init__(self, *, mode: str = "busy_own_only", webapp_html: str = "<html><body>Verified OK</body></html>"):
        self.mode = mode
        self.webapp_html = webapp_html
        self.joined: List[str] = []
        self.clicked_callbacks: List[tuple[Any, int, Any]] = []
        self.webapp_requests: List[tuple[Any, Any, str]] = []
        self.fetched_urls: List[str] = []
        self._histories: dict[Any, List[Any]] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def get_me(self):
        return SimpleNamespace(id=778899, username="my_real_user", first_name="MyAccount")

    async def get_chat(self, peer):
        return SimpleNamespace(id=-100888001, username=str(peer), title=str(peer))

    async def join_chat(self, target):
        self.joined.append(target)
        chat_id = -100888001
        if self.mode == "busy_own_only":
            msgs = []
            # 15 recent chatter messages from other users
            for i in range(15):
                msgs.append(
                    SimpleNamespace(
                        id=1000 - i,
                        text=f"群友闲聊消息 #{i}",
                        caption=None,
                        photo=None,
                        entities=[],
                        caption_entities=[],
                        reply_to_message=None,
                        from_user=SimpleNamespace(is_self=False, is_bot=False, id=1000 + i),
                        reply_markup=None,
                    )
                )
            # Another user's verification message (closer to top!) — MUST NOT be clicked
            msgs.insert(
                3,
                SimpleNamespace(
                    id=997,
                    text="欢迎 @other_person，请点击按钮完成入群验证",
                    caption=None,
                    photo=None,
                    entities=[],
                    caption_entities=[],
                    reply_to_message=None,
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=90001),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="✅ 点击验证", callback_data="verify_other_111", url=None, web_app=None)]
                        ],
                        keyboard=None,
                    ),
                ),
            )
            # Our own verification message buried at position 18, identified ONLY via callback_data user_id
            msgs.append(
                SimpleNamespace(
                    id=980,
                    text="新人入群请点击下方按钮验证身份",
                    caption=None,
                    photo=None,
                    entities=[],
                    caption_entities=[],
                    reply_to_message=None,
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=90001),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="✅ 点击验证", callback_data="verify_uid_778899", url=None, web_app=None)]
                        ],
                        keyboard=None,
                    ),
                )
            )
            self._histories[chat_id] = msgs
        elif self.mode == "webapp_verify":
            self._histories[chat_id] = [
                SimpleNamespace(
                    id=1100,
                    text="欢迎 @my_real_user，请打开小程序完成入群验证",
                    caption=None,
                    photo=None,
                    entities=[],
                    caption_entities=[],
                    reply_to_message=None,
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=90002),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(
                                    text="🔐 打开小程序验证",
                                    callback_data=None,
                                    url=None,
                                    web_app=SimpleNamespace(url="https://verify.example.test/check?uid=778899"),
                                )
                            ]
                        ],
                        keyboard=None,
                    ),
                )
            ]
        return SimpleNamespace(id=chat_id, title=target)

    async def request_callback_answer(self, chat_id, message_id, callback_data):
        self.clicked_callbacks.append((chat_id, message_id, callback_data))
        return SimpleNamespace(message="验证通过")

    async def request_web_view(self, *, chat_id, bot_id, url):
        self.webapp_requests.append((chat_id, bot_id, url))
        return SimpleNamespace(url=f"{url}#tgWebAppData=signed_mock_token")

    async def fetch_web_view_url(self, signed_url: str):
        self.fetched_urls.append(signed_url)
        return 200, self.webapp_html

    async def get_chat_history(self, chat_id, limit=30):
        for msg in self._histories.get(chat_id, [])[:limit]:
            yield msg


@pytest.mark.asyncio
async def test_busy_group_strictly_clicks_only_own_verification_message(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    fake_client = FakeBusyGroupAndWebAppClient(mode="busy_own_only")
    service = WorkflowService(client_factory=lambda _acc: fake_client)
    wf = service.create_workflow(
        name="活跃大群精准点自己验证",
        account_names=["acc_busy"],
        account_interval="0",
        steps=[
            {
                "type": "join_chat",
                "targets": "https://t.me/super_busy_group",
                "auto_verify_group": True,
                "verify_timeout": 2,
                "delay_after": "0",
            }
        ],
    )
    await service.start_workflow_run(wf["id"])
    for _ in range(100):
        st = service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st = service.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is True
    assert len(fake_client.clicked_callbacks) == 1
    assert fake_client.clicked_callbacks[0][2] == "verify_uid_778899"


@pytest.mark.asyncio
async def test_webapp_verification_lightweight_succeeds_and_antibot_captcha_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    # 1. Clean lightweight Mini App succeeds
    ok_client = FakeBusyGroupAndWebAppClient(
        mode="webapp_verify",
        webapp_html="<html><body><h1>Welcome, verified!</h1></body></html>",
    )
    service_ok = WorkflowService(client_factory=lambda _acc: ok_client)
    wf_ok = service_ok.create_workflow(
        name="小程序验证-成功",
        account_names=["acc_mini_ok"],
        account_interval="0",
        steps=[
            {
                "type": "join_chat",
                "targets": "https://t.me/miniapp_group",
                "auto_verify_group": True,
                "verify_timeout": 2,
            }
        ],
    )
    await service_ok.start_workflow_run(wf_ok["id"])
    for _ in range(100):
        st = service_ok.get_run_status(wf_ok["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)
    st_ok = service_ok.get_run_status(wf_ok["id"])
    assert st_ok["success"] is True
    assert len(ok_client.webapp_requests) == 1
    assert len(ok_client.fetched_urls) == 1
    assert any("已自动打开小程序验证页" in line for line in st_ok["logs"])

    # 2. Mini App gated by Cloudflare Turnstile MUST be refused cleanly without bypass
    blocked_client = FakeBusyGroupAndWebAppClient(
        mode="webapp_verify",
        webapp_html='<div class="cf-turnstile" data-sitekey="abc"></div><script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>',
    )
    service_blocked = WorkflowService(client_factory=lambda _acc: blocked_client)
    wf_blocked = service_blocked.create_workflow(
        name="小程序验证-Turnstile拦截",
        account_names=["acc_mini_blocked"],
        account_interval="0",
        steps=[
            {
                "type": "join_chat",
                "targets": "https://t.me/miniapp_group",
                "auto_verify_group": True,
                "verify_timeout": 1,
            }
        ],
    )
    await service_blocked.start_workflow_run(wf_blocked["id"])
    for _ in range(100):
        st = service_blocked.get_run_status(wf_blocked["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)
    st_blocked = service_blocked.get_run_status(wf_blocked["id"])
    assert any("第三方人机验证挑战" in line for line in st_blocked["logs"])
    assert not any("已自动打开小程序验证页" in line for line in st_blocked["logs"])


class FakeBotCheckinCaptchaClient:
    """Simulates Trigger target_bot -> send /checkin -> AI/math captcha -> check_result."""

    def __init__(self, *, reply_after_captcha: str = "🎉 签到成功！获得 +10 积分", use_toast_only: bool = False):
        self.reply_after_captcha = reply_after_captcha
        self.use_toast_only = use_toast_only
        self.sent: List[tuple[Any, str]] = []
        self.callbacks: List[tuple[Any, int, Any]] = []
        self.joined: List[str] = []
        self._msg_id = 200
        self._history: List[Any] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def get_me(self):
        return SimpleNamespace(id=66666, username="signer_user", first_name="Signer")

    async def get_chat(self, peer):
        return SimpleNamespace(id=333001, username=str(peer), first_name="CheckinBot")

    async def join_chat(self, target):
        self.joined.append(target)
        return SimpleNamespace(id=-100555, title=target)

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))
        self._msg_id += 1
        sent_msg = SimpleNamespace(
            id=self._msg_id,
            text=text,
            caption=None,
            from_user=SimpleNamespace(is_self=True, id=66666),
            reply_markup=None,
        )
        self._history.insert(0, sent_msg)
        if text == "/checkin":
            self._msg_id += 1
            self._history.insert(
                0,
                SimpleNamespace(
                    id=self._msg_id,
                    text="签到验证：请计算 8 + 7 = ? 并点击下方正确答案",
                    caption=None,
                    photo=None,
                    entities=[],
                    caption_entities=[],
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=333001),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(text="14", callback_data="c_14", url=None, web_app=None),
                                SimpleNamespace(text="15", callback_data="c_15", url=None, web_app=None),
                            ]
                        ],
                        keyboard=None,
                    ),
                ),
            )
        elif text.startswith("/start"):
            self._msg_id += 1
            self._history.insert(
                0,
                SimpleNamespace(
                    id=self._msg_id,
                    text="请先加入官方频道后再签到",
                    caption=None,
                    entities=[],
                    caption_entities=[],
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=333001),
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="📢 官方频道", url="https://t.me/official_chan_x", callback_data=None)],
                            [SimpleNamespace(text="✅ 我已加入", callback_data="joined_ok", url=None)],
                        ],
                        keyboard=None,
                    ),
                ),
            )
        return sent_msg

    async def request_callback_answer(self, chat_id, message_id, callback_data):
        self.callbacks.append((chat_id, message_id, callback_data))
        if callback_data == "c_15":
            if self.use_toast_only:
                return SimpleNamespace(message=self.reply_after_captcha)
            self._msg_id += 1
            self._history.insert(
                0,
                SimpleNamespace(
                    id=self._msg_id,
                    text=self.reply_after_captcha,
                    caption=None,
                    from_user=SimpleNamespace(is_self=False, is_bot=True, id=333001),
                    reply_markup=None,
                ),
            )
            return SimpleNamespace(message="已提交")
        return SimpleNamespace(message="OK")

    async def get_chat_history(self, chat_id, limit=10):
        for msg in self._history[:limit]:
            yield msg


@pytest.mark.asyncio
async def test_trigger_target_bot_smart_checkin_verify_and_check_result(monkeypatch, tmp_path):
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: tmp_path / "workdir")
    monkeypatch.setattr(Settings, "resolve_session_dir", lambda self: tmp_path / "sessions")

    # 1. Success path: Trigger target_bot + send_message(/checkin) + verify_group + check_result(pass)
    ok_client = FakeBotCheckinCaptchaClient(reply_after_captcha="🎉 签到成功！获得 +10 积分")
    service = WorkflowService(client_factory=lambda _acc: ok_client)
    wf = service.create_workflow(
        name="机器人签到过验证并校验结果",
        target_bot="https://t.me/checkin_demo_bot",
        auto_start_target=False,
        account_names=["acc_1"],
        account_interval="0",
        steps=[
            {"type": "send_message", "text": "/checkin", "wait_reply_seconds": 0, "delay_after": "0"},
            {"type": "verify_group", "wait_timeout": 2, "optional": False, "delay_after": "0"},
            {
                "type": "check_result",
                "success_keywords": "签到成功, 积分",
                "failure_keywords": "验证失败, 错误",
                "wait_timeout": 2,
            },
        ],
    )
    await service.start_workflow_run(wf["id"])
    for _ in range(100):
        st = service.get_run_status(wf["id"])
        if st["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st = service.get_run_status(wf["id"])
    assert st["state"] == "finished"
    assert st["success"] is True
    assert any(cb[2] == "c_15" for cb in ok_client.callbacks)
    assert any("结果验证通过" in line for line in st["logs"])

    # 2. Failure keyword path: check_result marks task failed when failure keyword appears
    fail_client = FakeBotCheckinCaptchaClient(reply_after_captcha="❌ 验证失败，请重试")
    service_fail = WorkflowService(client_factory=lambda _acc: fail_client)
    wf_fail = service_fail.create_workflow(
        name="结果验证命中失败词",
        target_bot="@checkin_demo_bot",
        account_names=["acc_2"],
        account_interval="0",
        steps=[
            {"type": "send_message", "text": "/checkin", "wait_reply_seconds": 0},
            {"type": "verify_group", "wait_timeout": 2, "optional": False},
            {
                "type": "check_result",
                "success_keywords": "签到成功",
                "failure_keywords": "验证失败",
                "wait_timeout": 2,
            },
        ],
    )
    await service_fail.start_workflow_run(wf_fail["id"])
    for _ in range(100):
        st2 = service_fail.get_run_status(wf_fail["id"])
        if st2["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st2 = service_fail.get_run_status(wf_fail["id"])
    assert st2["state"] == "finished"
    assert st2["success"] is False
    assert "命中失败关键词" in st2["account_results"][0]["error"]

    # 3. Callback toast match path + unified join_chat(auto_extract_from_reply=True)
    toast_client = FakeBotCheckinCaptchaClient(reply_after_captcha="已签到，明日再来", use_toast_only=True)
    service_toast = WorkflowService(client_factory=lambda _acc: toast_client)
    wf_toast = service_toast.create_workflow(
        name="自动提取加群与弹窗验证",
        target_bot="@checkin_demo_bot",
        auto_start_target=True,
        account_names=["acc_3"],
        account_interval="0",
        steps=[
            {
                "type": "join_chat",
                "auto_extract_from_reply": True,
                "verify_button_text": "我已加入",
                "auto_verify_group": False,
                "join_interval": "0",
            },
            {"type": "send_message", "text": "/checkin", "wait_reply_seconds": 0},
            {"type": "verify_group", "wait_timeout": 2, "optional": False},
            {"type": "check_result", "success_keywords": "已签到", "wait_timeout": 2},
        ],
    )
    await service_toast.start_workflow_run(wf_toast["id"])
    for _ in range(100):
        st3 = service_toast.get_run_status(wf_toast["id"])
        if st3["state"] != "running":
            break
        await asyncio.sleep(0.05)

    st3 = service_toast.get_run_status(wf_toast["id"])
    assert st3["state"] == "finished"
    assert st3["success"] is True
    assert "official_chan_x" in toast_client.joined
    assert any(cb[2] == "joined_ok" for cb in toast_client.callbacks)
    assert any(cb[2] == "c_15" for cb in toast_client.callbacks)

