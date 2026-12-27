from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from jose import jwt

from backend.core.auth import create_access_token
from backend.core.config import get_settings
from backend.core.database import Base, get_db, get_engine, get_session_local, init_engine
from backend.core.security import hash_password
from backend.main import app
from backend.models.login_log import LoginLog
from backend.models.user import User
from backend.services.config import get_config_service
from backend.services.telegram_control_bot import TelegramControlBotService
from backend.services.tg_login import get_tg_login_service, parse_device_name
from backend.services.workflows import _render_wf_template
from backend.utils.tg_session import normalize_account_vars
from backend.utils.url_safety import sanitize_var_name


# ==================== Part A: Chinese Workflow Variables ====================


def test_render_wf_template_chinese_aliases_and_filters():
    vars_map = {
        "account": "acc_main",
        "workflow": "每日签到",
        "target": "@demo_bot",
        "date": "2026-12-27",
        "time": "08:30:00",
        "last_reply": "签到成功！+10 积分",
        "text": "口令: AB-123",
        "extracted": "10",
        "keyword": "口令",
        "group1": "AB-123",
        "chat_title": "测试群",
        "sender": "Alice",
        "url": "https://t.me/test/1",
        "http_cookies": "sid=xyz",
        "webapp.init_data": 'user={"id":1}&auth_date=1',
        "var.累计积分": "99",
        "var.points_total": "100",
        "global.密钥": "sec-zh",
        "global.api_key": "sec-en",
        "今日积分": "18.5",
    }

    assert (
        _render_wf_template("账号={账号}, 目标={目标}, 提取={提取值}, 回复={最新回复}", vars_map)
        == "账号=acc_main, 目标=@demo_bot, 提取=10, 回复=签到成功！+10 积分"
    )
    assert (
        _render_wf_template("{关键词}|{正则提取}|{群名}|{发送者}|{原消息链接}", vars_map)
        == "口令|AB-123|测试群|Alice|https://t.me/test/1"
    )
    assert (
        _render_wf_template("{账号变量.累计积分}|{全局变量.密钥}|{今日积分}|{接口Cookie}", vars_map)
        == "99|sec-zh|18.5|sid=xyz"
    )
    # Filters work on Chinese and English aliases alike
    assert (
        _render_wf_template("?init={小程序凭证|url}", vars_map)
        == "?init=user%3D%7B%22id%22%3A1%7D%26auth_date%3D1"
    )
    assert _render_wf_template('{"d":"{小程序凭证|json}"}', vars_map) == '{"d":"user={\\"id\\":1}&auth_date=1"}'
    # Full backward compatibility with English tokens
    assert (
        _render_wf_template("{account}|{extracted}|{var.points_total}|{global.api_key}|{webapp.init_data|url}", vars_map)
        == "acc_main|10|100|sec-en|user%3D%7B%22id%22%3A1%7D%26auth_date%3D1"
    )
    # Unknown placeholder stays untouched
    assert _render_wf_template("hello {不存在变量}", vars_map) == "hello {不存在变量}"


def test_unicode_var_name_validation(tmp_path):
    assert sanitize_var_name("今日积分") == "今日积分"
    assert sanitize_var_name("points_总计1") == "points_总计1"
    assert sanitize_var_name("bad.name", default="") == ""
    assert sanitize_var_name("bad/name", default="") == ""
    assert sanitize_var_name("bad name", default="") == ""
    assert sanitize_var_name("a" * 33, default="") == ""

    acc_vars = normalize_account_vars(
        {"累计积分": "50", "uid": "123", "bad.key": "nope", "has space": "nope"}
    )
    assert acc_vars == {"累计积分": "50", "uid": "123"}

    cfg_svc = get_config_service()
    orig_path_fn = cfg_svc._global_vars_path
    cfg_svc._global_vars_path = lambda: tmp_path / "global_vars.json"
    cfg_svc._global_vars_cache = None
    try:
        saved = cfg_svc.save_global_vars({"接口密钥": "secret1", "en_key": "secret2"})
        assert saved == {"接口密钥": "secret1", "en_key": "secret2"}
        loaded = cfg_svc.get_global_vars()
        assert loaded == {"接口密钥": "secret1", "en_key": "secret2"}
        with pytest.raises(ValueError):
            cfg_svc.save_global_vars({"bad.key": "x"})
    finally:
        cfg_svc._global_vars_path = orig_path_fn
        cfg_svc._global_vars_cache = None


# ==================== Part B: Telegram Number-Matching Approval Login ====================


_TEST_BOT_TOKEN = "123456789:ABCDEFGHijklmnopQRSTUVwxyz123456"
_TEST_CHAT_ID = "987654321"


def _make_admin(db_session, username: str = "tgadmin") -> User:
    user = db_session.query(User).filter(User.username == username).first()
    if user is None:
        user = User(username=username, password_hash=hash_password("StrongPass!123"))
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
    return user


def _make_client(db_session) -> TestClient:
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app)


def test_parse_device_name():
    assert parse_device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/120.0") == "Chrome · Windows"
    assert parse_device_name("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1") == "Safari · iPhone"
    assert parse_device_name("") == "未知设备"


def test_tg_login_end_to_end_and_security():
    init_engine()
    Base.metadata.create_all(bind=get_engine())
    db_session = get_session_local()()
    svc = get_tg_login_service()
    svc.reset_for_tests()
    _make_admin(db_session, "tgadmin")

    cfg_svc = get_config_service()
    orig_get = cfg_svc.get_global_settings
    orig_save = cfg_svc.save_global_settings

    store = {
        "telegram_bot_token": "",
        "telegram_bot_chat_id": "",
        "telegram_login_enabled": False,
        "telegram_login_temp_minutes": 45,
        "control_bot_enabled": False,
        "global_proxy": "",
    }
    cfg_svc.get_global_settings = lambda include_secrets=True: dict(store)
    cfg_svc.save_global_settings = lambda data: store.update(data) or True

    client = _make_client(db_session)
    try:
        # 1. Public login-methods reflects disabled state
        r = client.get("/api/auth/login-methods")
        assert r.status_code == 200
        assert r.json() == {"telegram_login_enabled": False, "passkey_enabled": False, "preferred_login_method": "password"}

        # 2. Enabling telegram_login_enabled without Bot Token / Chat ID fails with 400
        admin_tok = create_access_token(data={"sub": "tgadmin"})
        r_bad = client.post(
            "/api/config/settings",
            json={"telegram_login_enabled": True},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_bad.status_code == 400

        # 3. Configure valid bot token + chat id + enable telegram login
        store["telegram_bot_token"] = _TEST_BOT_TOKEN
        store["telegram_bot_chat_id"] = _TEST_CHAT_ID
        store["telegram_login_enabled"] = True

        r = client.get("/api/auth/login-methods")
        assert r.status_code == 200
        assert r.json() == {"telegram_login_enabled": True, "passkey_enabled": False, "preferred_login_method": "password"}

        # 4. Anti-enumeration: nonexistent user returns 200 dummy ticket and sends NO message
        send_mock = AsyncMock()
        with patch("backend.services.tg_login.send_telegram_bot_message", send_mock):
            r_fake = client.post(
                "/api/auth/telegram/request",
                json={"username": "no_such_user", "temporary": True},
            )
        assert r_fake.status_code == 200
        assert len(r_fake.json()["request_id"]) == 32
        assert len(r_fake.json()["poll_secret"]) == 64
        assert len(r_fake.json()["verify_code"]) == 2
        send_mock.assert_not_awaited()

        # 5. Real user happy path via ControlBot callback
        sent_payloads = []

        async def _capture_send(**kwargs):
            sent_payloads.append(kwargs)

        with patch("backend.services.tg_login.send_telegram_bot_message", side_effect=_capture_send):
            r_req = client.post(
                "/api/auth/telegram/request",
                json={"username": "tgadmin", "temporary": True},
            )
        assert r_req.status_code == 200
        body = r_req.json()
        req_id = body["request_id"]
        poll_sec = body["poll_secret"]
        code = body["verify_code"]
        assert len(sent_payloads) == 1
        kb = sent_payloads[0]["reply_markup"]["inline_keyboard"]
        digit_btns = kb[0]
        assert len(digit_btns) == 3
        btn_codes = [b["text"] for b in digit_btns]
        assert len(set(btn_codes)) == 3
        assert code in btn_codes
        assert kb[1][0]["callback_data"] == f"tglogin:{req_id}:deny"

        # Unauthorized chat_id MUST be ignored by ControlBot
        bot = TelegramControlBotService()
        ans_mock = AsyncMock()
        edit_mock = AsyncMock()
        with (
            patch("backend.services.telegram_control_bot.answer_telegram_callback_query", ans_mock),
            patch("backend.services.telegram_control_bot.edit_telegram_bot_message_text", edit_mock),
        ):
            ignored = asyncio.run(
                bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb1",
                            "data": f"tglogin:{req_id}:{code}",
                            "message": {"message_id": 10, "text": "approve?", "chat": {"id": 111111}},
                        }
                    },
                    bot_token=_TEST_BOT_TOKEN,
                    allowed_chat_id=_TEST_CHAT_ID,
                )
            )
            assert ignored is False

            # Authorized chat_id approves
            handled = asyncio.run(
                bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb2",
                            "data": f"tglogin:{req_id}:{code}",
                            "message": {"message_id": 10, "text": "approve?", "chat": {"id": int(_TEST_CHAT_ID)}},
                        }
                    },
                    bot_token=_TEST_BOT_TOKEN,
                    allowed_chat_id=_TEST_CHAT_ID,
                )
            )
            assert handled is True
        ans_mock.assert_awaited_once()
        edit_mock.assert_awaited_once()
        assert "已授权" in edit_mock.call_args.kwargs["text"]

        # Poll returns temporary JWT (~45 min exp)
        with patch("backend.services.tg_login.TelegramLoginService.poll_callbacks_on_demand_if_needed", AsyncMock()):
            r_poll = client.post(
                "/api/auth/telegram/poll",
                json={"request_id": req_id, "poll_secret": poll_sec},
            )
        assert r_poll.status_code == 200
        pdata = r_poll.json()
        assert pdata["status"] == "approved"
        token = pdata["access_token"]
        decoded = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        assert decoded["sub"] == "tgadmin"
        ttl_sec = decoded["exp"] - datetime.now(timezone.utc).timestamp()
        assert 40 * 60 < ttl_sec <= 46 * 60

        # Replay of consumed request returns 404
        r_replay = client.post(
            "/api/auth/telegram/poll",
            json={"request_id": req_id, "poll_secret": poll_sec},
        )
        assert r_replay.status_code == 404

        # LoginLog recorded
        logs = db_session.query(LoginLog).filter(LoginLog.detail == "TG_LOGIN_SUCCESS_TEMP").all()
        assert len(logs) == 1

        # 6. Wrong digit rejects & triggers 60s user cooldown
        with patch("backend.services.tg_login.send_telegram_bot_message", AsyncMock()):
            r_req2 = client.post(
                "/api/auth/telegram/request",
                json={"username": "tgadmin", "temporary": False},
            )
        b2 = r_req2.json()
        wrong_code = "11" if b2["verify_code"] != "11" else "22"
        cb_res = svc.handle_callback(f"tglogin:{b2['request_id']}:{wrong_code}")
        assert cb_res["status"] == "rejected"
        r_rej = client.post(
            "/api/auth/telegram/poll",
            json={"request_id": b2["request_id"], "poll_secret": b2["poll_secret"]},
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["status"] == "rejected"

        # 7. Per-IP rate limit (already made 3 requests above; 4 & 5 succeed, 6th hits 429)
        with patch("backend.services.tg_login.send_telegram_bot_message", AsyncMock()):
            assert client.post("/api/auth/telegram/request", json={"username": "tgadmin"}).status_code == 200
            assert client.post("/api/auth/telegram/request", json={"username": "tgadmin"}).status_code == 200
            r_rl = client.post("/api/auth/telegram/request", json={"username": "tgadmin"})
        assert r_rl.status_code == 429
    finally:
        app.dependency_overrides.clear()
        cfg_svc.get_global_settings = orig_get
        cfg_svc.save_global_settings = orig_save
        svc.reset_for_tests()
        db_session.close()


def test_builtin_templates_use_chinese_vars_and_valid_push_fields():
    import re
    from backend.services.workflow_modules.templates import get_builtin_templates

    templates = get_builtin_templates()
    assert len(templates) >= 15
    english_var_re = re.compile(r"\{(?:account|account_name|workflow|target|extracted|last_reply|keyword|group1|chat_title|sender|text|referral_code)\}")
    for tpl in templates:
        for st in tpl.get("steps") or []:
            if st.get("type") == "push_notify":
                assert "message" not in st, f"{tpl['id']} push_notify still uses 'message' instead of 'body'"
                assert st.get("body"), f"{tpl['id']} push_notify missing body"
            for field in ("title", "body", "text"):
                val = str(st.get(field) or "")
                assert not english_var_re.search(val), f"{tpl['id']}.{field} still has English var: {val}"


def test_preferred_login_sessions_and_emergency_kickall():
    init_engine()
    Base.metadata.create_all(bind=get_engine())
    db_session = get_session_local()()
    svc = get_tg_login_service()
    svc.reset_for_tests()
    _make_admin(db_session, "sessadmin")
    _make_admin(db_session, "otheradmin")

    cfg_svc = get_config_service()
    orig_get = cfg_svc.get_global_settings
    orig_save = cfg_svc.save_global_settings
    store = {
        "telegram_bot_token": _TEST_BOT_TOKEN,
        "telegram_bot_chat_id": _TEST_CHAT_ID,
        "telegram_bot_notify_enabled": True,
        "telegram_bot_login_notify_enabled": True,
        "telegram_login_enabled": False,
        "telegram_login_temp_minutes": 30,
        "preferred_login_method": "password",
        "notify_channel": "telegram",
    }
    cfg_svc.get_global_settings = lambda include_secrets=True: dict(store)
    cfg_svc.save_global_settings = lambda data: store.update(data) or True
    client = _make_client(db_session)
    try:
        # 1. Preferred login validation
        tok_init = create_access_token(data={"sub": "sessadmin"})
        r_bad_pref = client.post(
            "/api/config/settings",
            json={"preferred_login_method": "telegram"},
            headers={"Authorization": f"Bearer {tok_init}"},
        )
        assert r_bad_pref.status_code == 400

        r_ok_pref = client.post(
            "/api/config/settings",
            json={"telegram_login_enabled": True, "preferred_login_method": "telegram"},
            headers={"Authorization": f"Bearer {tok_init}"},
        )
        assert r_ok_pref.status_code == 200
        assert client.get("/api/auth/login-methods").json() == {
            "telegram_login_enabled": True,
            "passkey_enabled": False,
            "preferred_login_method": "telegram",
        }

        # Disabling TG login auto-resets preferred_login_method to password
        r_disable = client.post(
            "/api/config/settings",
            json={"telegram_login_enabled": False},
            headers={"Authorization": f"Bearer {tok_init}"},
        )
        assert r_disable.status_code == 200
        assert store["preferred_login_method"] == "password"

        # 2. Two password logins (one temporary, one standard) register active sessions
        with patch("backend.services.push_notifications.send_telegram_bot_message", AsyncMock()) as mock_tg_send:
            r1 = client.post(
                "/api/auth/login",
                json={"username": "sessadmin", "password": "StrongPass!123", "temporary": True},
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120.0"},
            )
            r2 = client.post(
                "/api/auth/login",
                json={"username": "sessadmin", "password": "StrongPass!123", "temporary": False},
                headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari/604.1"},
            )
        assert r1.status_code == 200 and r2.status_code == 200
        tok1 = r1.json()["access_token"]
        tok2 = r2.json()["access_token"]

        # Login alert carries cb:kickall:sessadmin inline button
        assert mock_tg_send.await_count >= 1
        sent_kb = mock_tg_send.call_args.kwargs["reply_markup"]["inline_keyboard"]
        assert sent_kb[0][0]["callback_data"] == "cb:kickall:sessadmin"

        # List sessions from tok1 -> marks tok1 as current, lists both devices
        s_resp = client.get("/api/auth/sessions", headers={"Authorization": f"Bearer {tok1}"})
        assert s_resp.status_code == 200
        sess_list = s_resp.json()["sessions"]
        assert len(sess_list) >= 2
        cur_item = next(s for s in sess_list if s["is_current"])
        other_item = next(s for s in sess_list if not s["is_current"])
        assert cur_item["is_temporary"] is True
        assert cur_item["device_name"] == "Chrome · Windows"

        # Cross-user revoke is blocked with 404
        other_tok = create_access_token(data={"sub": "otheradmin"})
        r_cross = client.delete(
            f"/api/auth/sessions/{other_item['jti']}",
            headers={"Authorization": f"Bearer {other_tok}"},
        )
        assert r_cross.status_code == 404

        # Single-device revoke kicks ONLY other_item; tok1 still works
        r_rev = client.delete(
            f"/api/auth/sessions/{other_item['jti']}",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_rev.status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401

        # 3. Emergency kick-all callback via ControlBot revokes remaining tok1
        bot = TelegramControlBotService()
        ans_mock = AsyncMock()
        edit_mock = AsyncMock()
        with (
            patch("backend.services.telegram_control_bot.answer_telegram_callback_query", ans_mock),
            patch("backend.services.telegram_control_bot.edit_telegram_bot_message_text", edit_mock),
        ):
            ok = asyncio.run(
                bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb_kick",
                            "data": "cb:kickall:sessadmin",
                            "message": {"message_id": 99, "text": "login alert", "chat": {"id": int(_TEST_CHAT_ID)}},
                        }
                    },
                    bot_token=_TEST_BOT_TOKEN,
                    allowed_chat_id=_TEST_CHAT_ID,
                )
            )
            assert ok is True
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok1}"}).status_code == 401
        assert "已强制踢下线" in edit_mock.call_args.kwargs["text"]

        # 4. /kickall command works
        reply, _markup = asyncio.run(bot.handle_command_rich("/kickall sessadmin"))
        assert "已强制踢下线" in reply
    finally:
        app.dependency_overrides.clear()
        cfg_svc.get_global_settings = orig_get
        cfg_svc.save_global_settings = orig_save
        svc.reset_for_tests()
        db_session.close()


def test_control_bot_callback_only_mode():
    bot = TelegramControlBotService()
    ans_mock = AsyncMock()
    edit_mock = AsyncMock()

    async def _run():
        # In callback-only mode, slash commands & unrelated callbacks are ignored
        assert (
            await bot.process_update(
                {"message": {"text": "/status", "chat": {"id": int(_TEST_CHAT_ID)}}},
                bot_token=_TEST_BOT_TOKEN,
                allowed_chat_id=_TEST_CHAT_ID,
                commands_enabled=False,
            )
            is False
        )
        assert (
            await bot.process_update(
                {
                    "callback_query": {
                        "id": "cb_loot",
                        "data": "cb:loot_used:1",
                        "message": {"message_id": 1, "text": "loot", "chat": {"id": int(_TEST_CHAT_ID)}},
                    }
                },
                bot_token=_TEST_BOT_TOKEN,
                allowed_chat_id=_TEST_CHAT_ID,
                commands_enabled=False,
            )
            is False
        )
        # cb:kickall: and tglogin: ARE handled in callback-only mode
        with (
            patch("backend.services.telegram_control_bot.answer_telegram_callback_query", ans_mock),
            patch("backend.services.telegram_control_bot.edit_telegram_bot_message_text", edit_mock),
        ):
            assert (
                await bot.process_update(
                    {
                        "callback_query": {
                            "id": "cb_kick_only",
                            "data": "cb:kickall:nobody_user",
                            "message": {"message_id": 2, "text": "alert", "chat": {"id": int(_TEST_CHAT_ID)}},
                        }
                    },
                    bot_token=_TEST_BOT_TOKEN,
                    allowed_chat_id=_TEST_CHAT_ID,
                    commands_enabled=False,
                )
                is True
            )

        # sync_from_settings starts callback-only loop when TG login or login notify is on
        async def _fake_poll(*args, **kwargs):
            await asyncio.sleep(10)

        with patch.object(bot, "_poll_loop", side_effect=_fake_poll):
            await bot.sync_from_settings(
                {
                    "control_bot_enabled": False,
                    "telegram_login_enabled": True,
                    "telegram_bot_notify_enabled": False,
                    "telegram_bot_login_notify_enabled": False,
                    "telegram_bot_token": _TEST_BOT_TOKEN,
                    "telegram_bot_chat_id": _TEST_CHAT_ID,
                    "global_proxy": "",
                }
            )
            assert bot.is_running() is True
            assert bot._signature is not None and bot._signature[3] is False

            # Stops when all three flags are off
            await bot.sync_from_settings(
                {
                    "control_bot_enabled": False,
                    "telegram_login_enabled": False,
                    "telegram_bot_notify_enabled": False,
                    "telegram_bot_login_notify_enabled": False,
                    "telegram_bot_token": _TEST_BOT_TOKEN,
                    "telegram_bot_chat_id": _TEST_CHAT_ID,
                    "global_proxy": "",
                }
            )
            assert bot.is_running() is False

    asyncio.run(_run())
