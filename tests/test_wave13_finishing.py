from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.api.routes import accounts as accounts_route
from backend.api.routes import config as config_route
from backend.core.auth import get_current_user
from backend.core.database import Base, get_db
from backend.models.proxy_node import ProxyNode
from backend.services.config import ConfigService
from backend.services.proxy_pool import _encrypt_proxy_url
from backend.services.telegram_control_bot import TelegramControlBotService
from backend.services.workflow_modules.templates import get_builtin_templates


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def test_global_vars_encryption_validation_and_routes(tmp_path: Path, monkeypatch):
    fake_settings = SimpleNamespace(
        resolve_data_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        resolve_session_dir=lambda: tmp_path / "sessions",
    )
    monkeypatch.setattr("backend.services.config.get_settings", lambda: fake_settings)

    svc = ConfigService()
    secret_val = "tok_super_secret_123456"
    saved = svc.save_global_vars({"api_token": secret_val, "site_url": "https://example.com"})
    assert saved == {"api_token": secret_val, "site_url": "https://example.com"}

    raw_file = tmp_path / "global_vars.json"
    assert raw_file.exists()
    raw_text = raw_file.read_text(encoding="utf-8")
    assert secret_val not in raw_text
    raw_json = json.loads(raw_text)
    assert raw_json["vars"]["api_token"].startswith("enc:")

    loaded = svc.get_global_vars()
    assert loaded["api_token"] == secret_val
    assert loaded["site_url"] == "https://example.com"

    with pytest.raises(ValueError):
        svc.save_global_vars({"bad-key!": "x"})

    # Test GET / PUT routes
    monkeypatch.setattr(config_route, "get_config_service", lambda: svc)
    app = FastAPI()
    app.include_router(config_route.router, prefix="/api/config")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
    client = TestClient(app)

    r_get = client.get("/api/config/global-vars")
    assert r_get.status_code == 200
    assert r_get.json()["vars"]["api_token"] == secret_val

    r_put = client.put("/api/config/global-vars", json={"vars": {"new_key": "hello"}})
    assert r_put.status_code == 200
    assert r_put.json()["ok"] is True
    assert r_put.json()["count"] == 1
    assert r_put.json()["vars"] == {"new_key": "hello"}

    r_bad = client.put("/api/config/global-vars", json={"vars": {"1invalid": "nope"}})
    assert r_bad.status_code == 400


def test_global_vars_injected_into_executor_paths():
    executor_src = Path("backend/services/workflow_modules/executor.py").read_text(encoding="utf-8")
    assert 'ctx["trigger_vars"][f"global.{gk}"] = gv' in executor_src
    assert 'trigger_vars.setdefault(f"global.{gk}", gv)' in executor_src


def test_proxy_patrol_settings_and_control_bot_proxies(tmp_path: Path, monkeypatch):
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        good = ProxyNode(
            name="good",
            url=_encrypt_proxy_url("http://127.0.0.1:8011"),
            protocol="http",
            status="healthy",
            latency_ms=110,
            check_count=5,
            success_count=5,
            fail_count=0,
            flood_count=0,
            enabled=True,
        )
        bad = ProxyNode(
            name="bad",
            url=_encrypt_proxy_url("http://127.0.0.1:8012"),
            protocol="http",
            status="dead",
            latency_ms=2500,
            check_count=4,
            success_count=0,
            fail_count=4,
            flood_count=0,
            enabled=True,
        )
        db.add_all([good, bad])
        db.commit()

        # Verify default settings include patrol fields
        fake_settings = SimpleNamespace(
            resolve_data_dir=lambda: tmp_path,
            resolve_workdir=lambda: tmp_path,
            resolve_session_dir=lambda: tmp_path / "sessions",
        )
        monkeypatch.setattr("backend.services.config.get_settings", lambda: fake_settings)
        svc = ConfigService()
        defaults = svc.get_global_settings()
        assert defaults["proxy_health_check_enabled"] is False
        assert defaults["proxy_health_check_interval_hours"] == 6

        monkeypatch.setattr("backend.core.database.get_session_local", lambda: SessionLocal)
        monkeypatch.setattr("backend.services.proxy_pool._count_assigned_accounts", lambda: {})

        bot = TelegramControlBotService()
        text, markup = asyncio.run(bot.handle_command_rich("/proxies"))
        assert "代理池健康概览" in text
        assert markup is not None
        buttons = markup["inline_keyboard"][0]
        cb_data = [b["callback_data"] for b in buttons]
        assert "cb:proxy_check_all" in cb_data
        assert "cb:proxy_reassign" in cb_data

        # Mock callbacks
        async def _fake_check_all():
            return {"checked": 2, "healthy": 1, "dead": 1}

        sent: list[str] = []

        async def _fake_send(**kwargs):
            sent.append(kwargs.get("text", ""))
            return True

        async def _fake_answer(**_kwargs):
            return True

        monkeypatch.setattr("backend.services.proxy_pool.check_all_proxies", _fake_check_all)
        monkeypatch.setattr(
            "backend.services.proxy_pool.reassign_degraded_proxies",
            lambda _db: {"reassigned_count": 3, "affected_accounts": ["a", "b", "c"]},
        )
        monkeypatch.setattr("backend.services.telegram_control_bot.send_telegram_bot_message", _fake_send)
        monkeypatch.setattr("backend.services.telegram_control_bot.answer_telegram_callback_query", _fake_answer)

        ok1 = asyncio.run(
            bot._handle_callback_query(
                {"id": "1", "data": "cb:proxy_check_all", "message": {"chat": {"id": 123}}},
                bot_token="tok",
                allowed_chat_id="123",
            )
        )
        ok2 = asyncio.run(
            bot._handle_callback_query(
                {"id": "2", "data": "cb:proxy_reassign", "message": {"chat": {"id": 123}}},
                bot_token="tok",
                allowed_chat_id="123",
            )
        )
        assert ok1 is True and ok2 is True
        assert any("测活完成" in m for m in sent)
        assert any("3 个异常代理账号" in m for m in sent)
    finally:
        db.close()


def test_batch_session_import_route(monkeypatch):
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        imported_calls: list[dict] = []
        tag_calls: dict[str, list[str]] = {}

        class _FakeTgSvc:
            def import_account_session_string(self, **kwargs):
                if kwargs["account_name"] == "dup_acc":
                    raise ValueError("账号已存在")
                if kwargs["account_name"] == "bad_acc":
                    raise RuntimeError("secret_token=XYZ123 boom")
                imported_calls.append(kwargs)

        monkeypatch.setattr(accounts_route, "get_telegram_service", lambda: _FakeTgSvc())
        monkeypatch.setattr(
            "backend.utils.tg_session.set_account_profile",
            lambda name, tags=None, **_kw: tag_calls.__setitem__(name, list(tags or [])),
        )
        monkeypatch.setattr(
            "backend.services.proxy_pool.auto_assign_proxies",
            lambda _db, account_names=None: {"assigned_count": len(account_names or [])},
        )

        app = FastAPI()
        app.include_router(accounts_route.router, prefix="/api/accounts")
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
        app.dependency_overrides[get_db] = lambda: db
        client = TestClient(app)

        raw_text = "\n".join(
            [
                "# comment line",
                "acc_01 | 1BQAsessionA | socks5://127.0.0.1:1080 | #主力 #美区 | 备注A",
                "dup_acc | 1BQAsessionDup",
                "bad_acc | 1BQAsessionBad",
                "invalid_line_without_sep",
            ]
        )
        resp = client.post(
            "/api/accounts/import-sessions-batch",
            json={"text": raw_text, "overwrite": False, "auto_assign_proxy": True},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported_count"] == 1
        assert data["skipped_count"] == 1
        assert data["error_count"] == 2
        assert data["imported"] == ["acc_01"]
        assert data["skipped"] == ["dup_acc"]
        assert data["proxy_assigned_count"] == 1
        assert tag_calls["acc_01"] == ["主力", "美区"]
        assert imported_calls[0]["proxy"] == "socks5://127.0.0.1:1080"
        assert imported_calls[0]["remark"] == "备注A"
        assert all("XYZ123" not in err for err in data["errors"])
    finally:
        db.close()


def test_builtin_templates_include_vote_poll_and_ai_comment():
    templates = get_builtin_templates()
    by_id = {t["id"]: t for t in templates}
    assert "channel_poll_auto_vote" in by_id
    assert "channel_post_ai_comment" in by_id

    vote_types = [s["type"] for s in by_id["channel_poll_auto_vote"]["steps"]]
    assert "vote_poll" in vote_types

    cmt_steps = by_id["channel_post_ai_comment"]["steps"]
    cmt = next(s for s in cmt_steps if s["type"] == "comment_post")
    assert cmt["use_ai"] is True
