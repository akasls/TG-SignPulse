from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.core.auth import get_current_user
from backend.core import rate_limit as rate_limit_mod
from backend.main import app
from backend.services import captcha_solver as cs
from backend.services import config as config_mod
from backend.services.config import ConfigService


def _fake_user():
    return SimpleNamespace(id=1, username="admin", is_admin=True)


def test_config_service_caches_decrypted_settings_and_invalidates(tmp_path, monkeypatch):
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    svc = ConfigService()
    svc.workdir = tmp_path
    svc.save_global_settings(
        {
            "global_proxy": "socks5://user:pass@127.0.0.1:1080",
            "captcha_api_key": "cap-secret-1",
            "notify_channels": ["telegram"],
        }
    )

    decrypt_calls = 0
    real_decrypt = config_mod.decrypt_secret

    def counting_decrypt(val, *args, **kwargs):
        nonlocal decrypt_calls
        decrypt_calls += 1
        return real_decrypt(val, *args, **kwargs)

    monkeypatch.setattr(config_mod, "decrypt_secret", counting_decrypt)

    first = svc.get_global_settings()
    assert first["captcha_api_key"] == "cap-secret-1"
    first_decrypt_count = decrypt_calls
    assert first_decrypt_count >= 2

    # Mutating returned dict/list must not poison cache
    first["captcha_api_key"] = "tampered"
    first["notify_channels"].append("webhook")

    second = svc.get_global_settings()
    assert second["captcha_api_key"] == "cap-secret-1"
    assert second["notify_channels"] == ["telegram"]
    # Cache hit: zero additional decryptions
    assert decrypt_calls == first_decrypt_count

    # Save must invalidate cache immediately
    svc.save_global_settings({"captcha_api_key": "cap-secret-2"})
    third = svc.get_global_settings()
    assert third["captcha_api_key"] == "cap-secret-2"
    assert decrypt_calls > first_decrypt_count


def test_config_service_caches_ai_and_telegram_config(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("backend.utils.url_safety.is_safe_outbound_url", lambda *_a, **_kw: True)
    svc = ConfigService()
    svc.workdir = tmp_path

    svc.save_ai_config(api_key="sk-test-key-1234", base_url="https://api.openai.com/v1", model="gpt-4o-mini")
    svc.save_telegram_config("123456", "hash-secret-abc")

    decrypt_calls = 0
    real_decrypt = config_mod.decrypt_secret

    def counting_decrypt(val, *args, **kwargs):
        nonlocal decrypt_calls
        decrypt_calls += 1
        return real_decrypt(val, *args, **kwargs)

    monkeypatch.setattr(config_mod, "decrypt_secret", counting_decrypt)

    ai1 = svc.get_ai_config()
    tg1 = svc.get_telegram_config()
    assert ai1 and ai1["api_key"] == "sk-test-key-1234"
    assert tg1["api_hash"] == "hash-secret-abc"
    count_after_first = decrypt_calls
    assert count_after_first == 2

    # Subsequent reads hit cache (0 additional decrypt calls)
    ai2 = svc.get_ai_config()
    tg2 = svc.get_telegram_config()
    assert ai2 and ai2["api_key"] == "sk-test-key-1234"
    assert tg2["api_hash"] == "hash-secret-abc"
    assert decrypt_calls == count_after_first

    # Delete / reset invalidate caches cleanly
    assert svc.delete_ai_config() is True
    assert svc.get_ai_config() is None
    assert svc.reset_telegram_config() is True
    assert svc.get_telegram_config()["is_custom"] is False


@pytest.mark.asyncio
async def test_captcha_solver_pooled_client_ssrf_and_oom_guard(monkeypatch):
    await cs.close_http_client()
    c1 = cs._get_http_client()
    c2 = cs._get_http_client()
    assert c1 is c2
    assert c1.follow_redirects is False

    # SSRF URL must be blocked before any network call
    with pytest.raises(cs.CaptchaSolveError, match="不安全"):
        await cs._request_json(
            "POST",
            "http://169.254.169.254/latest/meta-data/",
            payload={"clientKey": "k"},
            timeout=5.0,
        )

    # Oversized streaming response must abort cleanly (anti-OOM)
    async def _always_safe(_url):
        return True

    monkeypatch.setattr(cs, "is_safe_outbound_url_async", _always_safe)

    class _HugeStreamResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aiter_bytes(self):
            for _ in range(10):
                yield b"x" * (64 * 1024)

    class _FakeClient:
        def stream(self, method, url, **kwargs):
            return _HugeStreamResp()

    monkeypatch.setattr(cs, "_get_http_client", lambda: _FakeClient())

    with pytest.raises(cs.CaptchaSolveError, match="响应体过大"):
        await cs._request_json(
            "POST",
            "https://api.capsolver.com/getBalance",
            payload={"clientKey": "k"},
            timeout=5.0,
        )

    await cs.close_http_client()
    assert cs._http_client is None


def test_config_routes_reject_ssrf_push_urls_and_proxy(tmp_path, monkeypatch):
    from backend.api.routes import config as config_route

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    svc = ConfigService()
    svc.workdir = tmp_path
    monkeypatch.setattr(config_route, "get_config_service", lambda: svc)

    fresh_limiter = rate_limit_mod.InMemoryRateLimiter(persist_path=None)
    monkeypatch.setattr(rate_limit_mod, "get_rate_limiter", lambda: fresh_limiter)
    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)

        # Reject SSRF notify_webhook_url on save
        r1 = client.post(
            "/api/config/settings",
            json={"notify_webhook_url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert r1.status_code == 400
        assert "不安全" in r1.json()["detail"]

        # Reject SSRF notify_bark_url on save
        r2 = client.post(
            "/api/config/settings",
            json={"notify_bark_url": "file:///etc/passwd"},
        )
        assert r2.status_code == 400
        assert "不安全" in r2.json()["detail"]

        # detect-bot-chat-id must block metadata proxy without making outbound HTTP calls
        svc.save_global_settings(
            {
                "telegram_bot_token": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
                "global_proxy": "http://169.254.169.254:80",
            }
        )
        r3 = client.post("/api/config/settings/detect-bot-chat-id", json={})
        assert r3.status_code == 200
        body3 = r3.json()
        assert body3["ok"] is False
        assert "受限目标" in body3["message"] or "拦截" in body3["message"]

        # Rate limiting kicks in after exceeding 15 calls in 60s
        statuses = []
        for _ in range(16):
            resp = client.post("/api/config/settings/detect-bot-chat-id", json={})
            statuses.append(resp.status_code)
        assert 429 in statuses
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_account_logs_include_workflows_and_avatar_is_cacheable(tmp_path, monkeypatch):
    from backend.api.routes import accounts as accounts_route

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))

    fake_tg = SimpleNamespace(
        account_exists=lambda name: name == "acc1",
    )
    fake_sign = SimpleNamespace(
        get_account_history_logs=lambda acc: [
            {
                "account_name": acc,
                "task_name": "legacy-sign",
                "message": "ok",
                "success": True,
                "time": "2026-12-19T08:00:00",
            }
        ]
    )
    fake_wf = SimpleNamespace(
        get_unified_history_logs=lambda account_name=None, limit=100, include_flow_logs=False: [
            {
                "account_name": account_name or "acc1",
                "task_name": "daily-workflow",
                "message": "workflow ok",
                "success": True,
                "time": "2026-12-20T09:00:00",
            }
        ]
    )

    monkeypatch.setattr(accounts_route, "get_telegram_service", lambda: fake_tg)
    monkeypatch.setattr(
        "backend.services.sign_tasks.get_sign_task_service",
        lambda: fake_sign,
    )
    monkeypatch.setattr(
        "backend.services.workflows.get_workflow_service",
        lambda: fake_wf,
    )

    # Pre-seed a cached avatar file so no Telegram download is needed
    from backend.core.config import get_settings

    avatar_dir = get_settings().resolve_workdir() / "avatars"
    avatar_dir.mkdir(parents=True, exist_ok=True)
    avatar_file = avatar_dir / "acc1.jpg"
    avatar_file.write_bytes(b"\xff\xd8\xff\xe0test-jpeg")

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)

        logs_resp = client.get("/api/accounts/acc1/logs")
        assert logs_resp.status_code == 200
        items = logs_resp.json()
        task_names = [it["task_name"] for it in items]
        assert task_names == ["daily-workflow", "legacy-sign"]

        export_resp = client.get("/api/accounts/acc1/logs/export")
        assert export_resp.status_code == 200
        assert "daily-workflow" in export_resp.text
        assert "legacy-sign" in export_resp.text

        avatar_resp = client.get("/api/accounts/acc1/avatar")
        assert avatar_resp.status_code == 200
        assert avatar_resp.headers.get("cache-control") == "private, max-age=3600"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        avatar_file.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_webapp_browser_blocks_metadata_proxy_ssrf():
    from backend.services.workflow_modules.webapp_browser import auto_pass_webapp_captcha

    logs: list[str] = []
    res = await auto_pass_webapp_captcha(
        "https://mini.example.com/verify",
        log_fn=logs.append,
        proxy="http://169.254.169.254:80",
    )
    assert res["ok"] is False
    assert "受限" in res["reason"] or "拦截" in res["reason"]


@pytest.mark.asyncio
async def test_events_sse_subscriber_cap_and_workflow_ai_rate_limit(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from backend.api.routes import events as events_route
    from backend.api.routes import workflows as workflows_route

    # SSE subscriber cap raises 429 when full
    dummy_events = {asyncio.Event() for _ in range(events_route._MAX_LOG_SUBSCRIBERS)}
    monkeypatch.setattr(events_route, "_LOG_SUBSCRIBERS", dummy_events)
    with pytest.raises(HTTPException) as exc_info:
        await events_route.logs_events(request=None, since_id=None, current_user=_fake_user())
    assert exc_info.value.status_code == 429

    fresh_limiter = rate_limit_mod.InMemoryRateLimiter(persist_path=None)
    monkeypatch.setattr(workflows_route, "get_rate_limiter", lambda: fresh_limiter)

    async def _fake_generate(prompt, preferred_category=None):
        return {"name": "demo", "steps": []}

    monkeypatch.setattr(
        workflows_route,
        "get_workflow_service",
        lambda: SimpleNamespace(generate_workflow_draft=_fake_generate),
    )

    app.dependency_overrides[get_current_user] = _fake_user
    try:
        client = TestClient(app)
        codes = []
        for _ in range(21):
            r = client.post("/api/workflows/ai-generate", json={"prompt": "每天8点签到"})
            codes.append(r.status_code)
        assert codes[0] == 200
        assert 429 in codes
    finally:
        app.dependency_overrides.pop(get_current_user, None)

