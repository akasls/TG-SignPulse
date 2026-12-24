from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import httpx
import pytest


# =============================================================================
# 1. Scheduler hardening tests
# =============================================================================


def test_scheduler_cron_trigger_uses_configured_timezone(monkeypatch):
    from backend import scheduler as sched_mod
    from backend.core import config as cfg_mod

    monkeypatch.setattr(
        cfg_mod,
        "get_settings",
        lambda: SimpleNamespace(timezone="America/New_York"),
    )

    t_hhmm = sched_mod.create_cron_trigger("08:30")
    assert str(t_hhmm.timezone) == "America/New_York"

    t_5 = sched_mod.create_cron_trigger("15 9 * * 1-5")
    assert str(t_5.timezone) == "America/New_York"

    t_6 = sched_mod.create_cron_trigger("30 15 9 * * *")
    assert str(t_6.timezone) == "America/New_York"

    with pytest.raises(ValueError):
        sched_mod.create_cron_trigger("")
    with pytest.raises(ValueError):
        sched_mod.create_cron_trigger("   ")
    with pytest.raises(ValueError):
        sched_mod.create_cron_trigger("1:2:3:4")


@pytest.mark.asyncio
async def test_scheduler_sync_jobs_idempotent_and_subsystem_isolated(monkeypatch):
    from backend import scheduler as sched_mod

    class _TrackingScheduler:
        def __init__(self):
            self.jobs: dict[str, Any] = {}
            self.add_calls: list[str] = []
            self.reschedule_calls: list[str] = []
            self.remove_calls: list[str] = []

        def get_jobs(self):
            return list(self.jobs.values())

        def add_job(self, func, trigger, id, args=None, replace_existing=True):
            self.add_calls.append(id)
            self.jobs[id] = SimpleNamespace(
                id=id, func=func, trigger=trigger, args=list(args or ())
            )

        def reschedule_job(self, id, trigger):
            self.reschedule_calls.append(id)
            self.jobs[id].trigger = trigger

        def remove_job(self, id):
            self.remove_calls.append(id)
            self.jobs.pop(id, None)

    fake_sched = _TrackingScheduler()
    monkeypatch.setattr(sched_mod, "scheduler", fake_sched)

    # Empty DB tasks
    class _FakeDB:
        def query(self, *_a, **_kw):
            return SimpleNamespace(filter=lambda *_f, **_k: SimpleNamespace(all=lambda: []))

        def close(self):
            pass

    monkeypatch.setattr(sched_mod, "get_session_local", lambda: (lambda: _FakeDB()))

    # Mock SignTaskService with 1 enabled sign task
    fake_sign_svc = SimpleNamespace(
        _expand_wildcard_tasks=lambda: None,
        list_tasks=lambda force_refresh=True: [
            {
                "account_name": "acc1",
                "name": "daily_sign",
                "enabled": True,
                "execution_mode": "fixed",
                "sign_at": "08:00",
            }
        ],
    )
    monkeypatch.setattr(
        "backend.services.sign_tasks.get_sign_task_service",
        lambda: fake_sign_svc,
    )

    # Mock WorkflowService with 1 interval workflow
    wf_state = {"interval": 60, "fail": False}

    def _list_wfs():
        if wf_state["fail"]:
            raise RuntimeError("transient disk read error")
        return [
            {
                "id": "wf_int_1",
                "enabled": True,
                "trigger_mode": "interval",
                "interval_minutes": wf_state["interval"],
            }
        ]

    monkeypatch.setattr(
        "backend.services.workflows.get_workflow_service",
        lambda: SimpleNamespace(list_workflows=_list_wfs),
    )

    # Mock ConfigService: daily_digest_time is broken, account_health_check is valid
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "daily_digest_enabled": True,
                "daily_digest_time": "invalid-cron-value",
                "account_health_check_enabled": True,
                "account_health_check_time": "07:30",
            }
        ),
    )

    # First sync adds all valid jobs; broken daily_digest_time must NOT block account_health_check
    await sched_mod.sync_jobs()
    assert "sign-acc1-daily_sign" in fake_sched.jobs
    assert "wf-wf_int_1" in fake_sched.jobs
    assert "sys-account-health" in fake_sched.jobs
    assert "sys-daily-digest" not in fake_sched.jobs
    assert fake_sched.reschedule_calls == []

    # Second & concurrent syncs with unchanged schedules must be idempotent (0 reschedules!)
    fake_sched.add_calls.clear()
    await asyncio.gather(sched_mod.sync_jobs(), sched_mod.sync_jobs(), sched_mod.sync_jobs())
    assert fake_sched.add_calls == []
    assert fake_sched.reschedule_calls == []

    # Changing interval triggers exactly 1 reschedule
    wf_state["interval"] = 30
    await sched_mod.sync_jobs()
    assert fake_sched.reschedule_calls == ["wf-wf_int_1"]

    # Transient failure loading workflows must NOT delete existing wf-* jobs
    wf_state["fail"] = True
    await sched_mod.sync_jobs()
    assert "wf-wf_int_1" in fake_sched.jobs
    assert "wf-wf_int_1" not in fake_sched.remove_calls


def test_scheduler_range_delay_misfire_and_overnight():
    from backend import scheduler as sched_mod

    # Before window: full 3600s window
    assert (
        sched_mod._compute_range_delay_seconds("08:00", "09:00", datetime(2026, 5, 1, 7, 59))
        == 3600.0
    )
    # Mid-window misfire at 08:45: clamped to remaining 900s (never overshoots 09:00)
    assert (
        sched_mod._compute_range_delay_seconds("08:00", "09:00", datetime(2026, 5, 1, 8, 45))
        == 900.0
    )
    # Past window misfire at 09:15: 0s immediate execution
    assert (
        sched_mod._compute_range_delay_seconds("08:00", "09:00", datetime(2026, 5, 1, 9, 15))
        == 0.0
    )
    # Overnight window 23:30-00:30 triggered at 23:45: remaining 2700s
    assert (
        sched_mod._compute_range_delay_seconds("23:30", "00:30", datetime(2026, 5, 1, 23, 45))
        == 2700.0
    )


@pytest.mark.asyncio
async def test_scheduler_db_job_isolates_exceptions(monkeypatch):
    from backend import scheduler as sched_mod

    closed = {"count": 0}

    class _FakeDB:
        def query(self, *_a, **_kw):
            return SimpleNamespace(
                filter=lambda *_f, **_k: SimpleNamespace(
                    first=lambda: SimpleNamespace(id=1, enabled=True)
                )
            )

        def close(self):
            closed["count"] += 1

    async def _boom(_db, _task):
        raise RuntimeError("boom inside task")

    monkeypatch.setattr(sched_mod, "get_session_local", lambda: (lambda: _FakeDB()))
    monkeypatch.setattr(sched_mod, "run_task_once", _boom)

    # Must not raise out of the job wrapper
    await sched_mod._job_run_task(1)
    assert closed["count"] == 1


# =============================================================================
# 2. ConfigService secret preservation & concurrency tests
# =============================================================================


def test_config_secret_preservation_against_masked_placeholders(tmp_path, monkeypatch):
    from backend.services.config import ConfigService, is_masked_secret_placeholder
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    assert is_masked_secret_placeholder("***") is True
    assert is_masked_secret_placeholder("****") is True
    assert is_masked_secret_placeholder("sk-1****9876") is True
    assert is_masked_secret_placeholder("https://u:***@proxy.local:8080") is True
    assert is_masked_secret_placeholder("real-secret-token-123456") is False
    assert is_masked_secret_placeholder("") is False

    svc = ConfigService()
    svc.workdir = tmp_path
    svc.signs_dir = tmp_path / "signs"
    svc.monitors_dir = tmp_path / "monitors"
    svc.signs_dir.mkdir(exist_ok=True)
    svc.monitors_dir.mkdir(exist_ok=True)

    # Save real secrets
    monkeypatch.setattr("backend.utils.url_safety.is_safe_outbound_url", lambda *_a, **_kw: True)
    svc.save_global_settings(
        {
            "telegram_bot_token": "12345678:AARealSecretTokenABCDEF123456",
            "captcha_api_key": "cap-real-secret-key",
            "global_proxy": "socks5://user:realpass@1.2.3.4:1080",
            "notify_bark_url": "https://api.day.app/RealBarkKey/",
            "notify_webhook_url": "https://hooks.example.com/RealHookSecret",
            "log_retention_days": 14,
        }
    )
    svc.save_ai_config("sk-real-openai-key-9999", "https://api.openai.com/v1", "gpt-4o-mini")
    svc.save_telegram_config("987654", "real_tg_api_hash_abcdef123456")

    # Partial updates sending masked placeholders must NEVER clobber real secrets
    svc.save_global_settings(
        {
            "telegram_bot_token": "1234****3456",
            "captcha_api_key": "****",
            "global_proxy": "socks5://user:***@1.2.3.4:1080",
            "notify_bark_url": "***",
            "notify_webhook_url": "••••••••",
            "log_retention_days": 21,
        }
    )
    loaded = svc.get_global_settings()
    assert loaded["telegram_bot_token"] == "12345678:AARealSecretTokenABCDEF123456"
    assert loaded["captcha_api_key"] == "cap-real-secret-key"
    assert loaded["global_proxy"] == "socks5://user:realpass@1.2.3.4:1080"
    assert loaded["notify_bark_url"] == "https://api.day.app/RealBarkKey/"
    assert loaded["notify_webhook_url"] == "https://hooks.example.com/RealHookSecret"
    assert loaded["log_retention_days"] == 21

    # AI config update with masked api_key preserves stored key while updating model
    svc.save_ai_config("sk-r****9999", "https://api.openai.com/v1", "gpt-4o")
    ai_loaded = svc.get_ai_config()
    assert ai_loaded is not None
    assert ai_loaded["api_key"] == "sk-real-openai-key-9999"
    assert ai_loaded["model"] == "gpt-4o"

    # Telegram config update with masked api_hash preserves stored hash
    svc.save_telegram_config("987654", "real****3456")
    tg_loaded = svc.get_telegram_config()
    assert tg_loaded["api_hash"] == "real_tg_api_hash_abcdef123456"

    # Import payload containing masked placeholders must preserve all stored secrets
    import_payload = {
        "settings": {
            "global": {
                "telegram_bot_token": "****",
                "captcha_api_key": "cap-****-key",
                "log_retention_days": 30,
            },
            "ai": {
                "api_key": "sk-r****9999",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4.1-mini",
            },
            "telegram": {
                "is_custom": True,
                "api_id": "987654",
                "api_hash": "****",
            },
        }
    }
    res = svc.import_all_configs(json.dumps(import_payload), overwrite=True)
    assert res["errors"] == []
    assert svc.get_global_settings()["telegram_bot_token"] == "12345678:AARealSecretTokenABCDEF123456"
    assert svc.get_global_settings()["captcha_api_key"] == "cap-real-secret-key"
    assert svc.get_global_settings()["log_retention_days"] == 30
    assert svc.get_ai_config()["api_key"] == "sk-real-openai-key-9999"
    assert svc.get_ai_config()["model"] == "gpt-4.1-mini"
    assert svc.get_telegram_config()["api_hash"] == "real_tg_api_hash_abcdef123456"

    # Malformed import_sign_task inputs return False cleanly
    assert svc.import_sign_task("[]") is False
    assert svc.import_sign_task('{"config": null}') is False

    # Saving masked placeholder when no existing secret exists must fail for AI/TG
    svc.delete_ai_config()
    with pytest.raises(ValueError):
        svc.save_ai_config("****", None, "gpt-4o")
    svc.reset_telegram_config()
    with pytest.raises(ValueError):
        svc.save_telegram_config("111111", "****")


def test_config_thread_safe_concurrent_saves(tmp_path, monkeypatch):
    from backend.services.config import ConfigService
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    svc = ConfigService()
    svc.workdir = tmp_path

    errors: list[Exception] = []

    def _writer(idx: int) -> None:
        try:
            for step in range(8):
                svc.save_global_settings({f"custom_flag_{idx}": f"val_{step}"})
                _ = svc.get_global_settings()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert errors == []
    final = svc.get_global_settings()
    for i in range(4):
        assert final[f"custom_flag_{i}"] == "val_7"


# =============================================================================
# 3. Push notifications & CAPTCHA solver hardening tests
# =============================================================================


@pytest.mark.asyncio
async def test_push_quiet_hours_cooldown_bounds_and_non_json_tg_response(monkeypatch):
    from backend.services import push_notifications as push_mod

    # Quiet hours midnight wraparound boundaries
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 1, 1, 22, 59)) is False
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 1, 1, 23, 0)) is True
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 1, 2, 0, 0)) is True
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 1, 2, 6, 59)) is True
    assert push_mod.is_within_quiet_hours("23:00-07:00", datetime(2026, 1, 2, 7, 0)) is False
    assert push_mod.is_within_quiet_hours("08:00-08:00", datetime(2026, 1, 1, 8, 0)) is False
    assert push_mod.is_within_quiet_hours("not-a-range", datetime(2026, 1, 1, 12, 0)) is False

    # Bounded cooldown cache even with >500 unique keys inside same window
    push_mod.clear_alert_cooldown_cache()

    async def _ok_dispatch(*_a, **_kw):
        return True

    monkeypatch.setattr(push_mod, "_dispatch_single_channel", _ok_dispatch)
    for idx in range(550):
        ok = await push_mod.send_system_notification(
            {"notify_channel": "telegram", "notify_cooldown_minutes": 60},
            title="Alert",
            body="Body",
            dedupe_key=f"alert_key_{idx}",
        )
        assert ok is True
    assert len(push_mod._ALERT_COOLDOWN_CACHE) <= push_mod._ALERT_COOLDOWN_MAX_ENTRIES

    # Malformed notify_cooldown_minutes falls back safely without raising
    ok_bad_cd = await push_mod.send_system_notification(
        {"notify_channel": "telegram", "notify_cooldown_minutes": "not-an-int"},
        title="Alert",
        body="Body",
    )
    assert ok_bad_cd is True

    # Non-JSON HTTP 200 Telegram response and ok=false JSON are rejected cleanly
    class _MalformedTgHttp:
        def __init__(self, resp):
            self._resp = resp

        async def post(self, _url, json=None):
            return self._resp

    monkeypatch.setattr(push_mod, "_PUSH_RETRY_DELAYS", ())
    req = httpx.Request("POST", "https://api.telegram.org/bot123456:ABCDEFGHIJKLMNOPQRSTUV/sendMessage")
    html_200 = httpx.Response(200, text="<html>captive portal</html>", request=req)
    monkeypatch.setattr(push_mod, "_get_http_client", lambda: _MalformedTgHttp(html_200))
    with pytest.raises(RuntimeError, match="non-JSON"):
        await push_mod.send_telegram_bot_message(
            bot_token="123456:ABCDEFGHIJKLMNOPQRSTUV",
            chat_id="1001",
            text="hello",
        )

    ok_false_200 = httpx.Response(200, json={"ok": False, "description": "Bad Request: chat not found"}, request=req)
    monkeypatch.setattr(push_mod, "_get_http_client", lambda: _MalformedTgHttp(ok_false_200))
    with pytest.raises(RuntimeError, match="chat not found"):
        await push_mod.send_telegram_bot_message(
            bot_token="123456:ABCDEFGHIJKLMNOPQRSTUV",
            chat_id="1001",
            text="hello",
        )


@pytest.mark.asyncio
async def test_captcha_solver_malformed_http_and_transient_retry(monkeypatch):
    from backend.services import captcha_solver as cs

    # Non-JSON HTTP 502 raises CaptchaSolveError (never raw httpx.HTTPStatusError)
    req = httpx.Request("POST", "https://api.capsolver.com/createTask")
    resp_502 = httpx.Response(502, text="<html>502 Bad Gateway</html>", request=req)
    with pytest.raises(cs.CaptchaSolveError, match="HTTP 502"):
        cs._parse_json_response(resp_502)
    with pytest.raises(cs.CaptchaSolveError, match="HTTP 502"):
        cs._parse_json_bytes(502, b"<html>502 Bad Gateway</html>", resp_502)

    # _request_json retries transient timeout + HTTP 503 and recovers on 3rd attempt
    attempts = {"n": 0}

    class _FakeStreamResp:
        def __init__(self, status_code: int, body: bytes):
            self.status_code = status_code
            self._body = body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def aiter_bytes(self):
            yield self._body

    class _FlakyClient:
        def stream(self, _method, _url, **_kwargs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise httpx.ReadTimeout("simulated timeout")
            if attempts["n"] == 2:
                return _FakeStreamResp(503, b"Service Unavailable")
            return _FakeStreamResp(200, b'{"errorId": 0, "balance": 12.5}')

    async def _safe_url(_url):
        return True

    monkeypatch.setattr(cs, "is_safe_outbound_url_async", _safe_url)
    monkeypatch.setattr(cs, "_get_http_client", lambda: _FlakyClient())
    monkeypatch.setattr(cs, "_CAPTCHA_RETRY_DELAYS", (0.01, 0.01))

    res = await cs._request_json(
        "POST",
        "https://api.capsolver.com/getBalance",
        payload={"clientKey": "k"},
        timeout=5.0,
    )
    assert res == {"errorId": 0, "balance": 12.5}
    assert attempts["n"] == 3

    # Captcha.run URL-encodes taskId safely
    captured_urls: list[str] = []

    async def _fake_post(url, payload, *, timeout, headers=None):
        return {"taskId": "../weird/id?x=1"}

    async def _fake_get(url, *, timeout, headers=None):
        captured_urls.append(url)
        return {"status": "Success", "response": {"token": "tok-safe"}}

    monkeypatch.setattr(cs, "_post_json", _fake_post)
    monkeypatch.setattr(cs, "_get_json", _fake_get)
    sol = await cs._run_captcharun_task(
        "key-1",
        {"captchaType": "Turnstile"},
        timeout=5.0,
        poll_interval=0.01,
    )
    assert sol["token"] == "tok-safe"
    assert captured_urls == ["https://api.captcha-run.com/v2/tasks/..%2Fweird%2Fid%3Fx%3D1"]


# =============================================================================
# 4. KeywordMonitor, ControlBot, WebChat, TelegramService hardening tests
# =============================================================================


@pytest.mark.asyncio
async def test_keyword_monitor_redos_bounds_isolation_and_floodwait_cap(monkeypatch):
    from backend.services import keyword_monitor as km_mod

    svc = km_mod.KeywordMonitorService()

    # ReDoS pattern & invalid regex rejected quickly without hanging or crashing
    evil_text = "a" * 40 + "!"
    t0 = time.monotonic()
    assert svc._match_keyword({"match_mode": "regex", "keywords": r"(a+)+$"}, evil_text) is None
    assert (time.monotonic() - t0) < 0.5
    assert svc._match_keyword({"match_mode": "regex", "keywords": r"[unclosed"}, "hello") is None
    assert (
        svc._match_keyword({"match_mode": "regex", "keywords": r"code:(\d+)"}, "your code:4242 ok")
        == "4242"
    )

    # Rule isolation in _on_message: failing push on rule 1 must not stop rule 2
    pushed_tasks: list[str] = []

    async def _flaky_push(push_settings, payload):
        if payload["task_name"] == "task_fail":
            raise RuntimeError("webhook 500")
        pushed_tasks.append(payload["task_name"])

    monkeypatch.setattr(km_mod, "send_keyword_push", _flaky_push)
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(get_global_settings=lambda: {}),
    )
    svc._rules = [
        km_mod.KeywordMonitorRule(
            account_name="acc1",
            task_name="task_fail",
            chat_id=100,
            chat_name="Group",
            message_thread_id=None,
            action={"keywords": "hello", "push_channel": "custom"},
        ),
        km_mod.KeywordMonitorRule(
            account_name="acc1",
            task_name="task_ok",
            chat_id=100,
            chat_name="Group",
            message_thread_id=None,
            action={"keywords": "hello", "push_channel": "telegram"},
        ),
    ]
    msg = SimpleNamespace(
        id=1,
        text="hello world",
        caption=None,
        chat=SimpleNamespace(id=100, title="Group", username=None),
        from_user=SimpleNamespace(id=2, username="alice", first_name="Alice", last_name=None),
    )
    await svc._on_message("acc1", object(), msg)
    assert pushed_tasks == ["task_ok"]

    # _wf_cooldowns stays strictly bounded & does not store when cooldown==0
    monkeypatch.setattr(km_mod, "_MAX_WF_COOLDOWNS", 5)
    triggered: list[int] = []

    class _FakeWfSvc:
        def get_workflow(self, wf_id):
            return {
                "id": wf_id,
                "enabled": True,
                "monitor_config": {
                    "keywords": "ping",
                    "match_mode": "contains",
                    "cooldown_seconds": 60,
                },
            }

        async def execute_monitor_trigger(self, wf_id, *, account_name, client, message, match_info):
            triggered.append(message.chat.id)

    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: _FakeWfSvc())
    # Simulate a freshly booted host where time.monotonic() < cooldown_seconds (60s)
    monkeypatch.setattr(km_mod.time, "monotonic", lambda: 10.0)
    svc._workflow_rules = [{"workflow_id": "wf1", "account_name": "acc1", "workflow": {}}]
    for cid in range(12):
        m = SimpleNamespace(
            id=cid,
            text="ping",
            caption=None,
            outgoing=False,
            chat=SimpleNamespace(id=cid, username=None),
            from_user=SimpleNamespace(is_self=False, is_bot=False),
        )
        await svc._on_workflow_message("acc1", object(), m)
    assert len(triggered) == 12
    assert len(svc._wf_cooldowns) <= 5

    # FloodWait exceeding cap aborts immediately instead of sleeping
    class _FakeFlood(km_mod.errors.FloodWait):
        def __init__(self, value: int):
            Exception.__init__(self, f"FLOOD_WAIT_{value}")
            self.value = value

    async def _always_flood():
        raise _FakeFlood(3600)

    t1 = time.monotonic()
    with pytest.raises(km_mod.errors.FloodWait):
        await svc._call_client_with_retry(object(), _always_flood, operation="test_op")
    assert (time.monotonic() - t1) < 1.0


@pytest.mark.asyncio
async def test_control_bot_malformed_updates_and_error_replies(monkeypatch):
    from backend.services import telegram_control_bot as bot_mod

    ctrl = bot_mod.TelegramControlBotService()
    replies: list[tuple[str, str, Any]] = []

    async def _fake_send(bot_token, chat_id, text, message_thread_id=None):
        replies.append((chat_id, text, message_thread_id))

    monkeypatch.setattr(bot_mod, "send_telegram_bot_message", _fake_send)

    # Malformed payloads rejected cleanly without raising
    assert await ctrl.process_update("not-a-dict", bot_token="1:a", allowed_chat_id="99") is False  # type: ignore[arg-type]
    assert await ctrl.process_update({"message": {"chat": "bad", "text": "/help"}}, bot_token="1:a", allowed_chat_id="99") is False

    # Bad message_thread_id coerced safely to None
    ok = await ctrl.process_update(
        {"message": {"chat": {"id": 99}, "text": "/help", "message_thread_id": "bad_id"}},
        bot_token="1:a",
        allowed_chat_id="99",
    )
    assert ok is True
    assert replies[-1][2] is None

    # /pause error from update_workflow returns clean error message instead of raising
    class _FailingWfSvc:
        def list_workflows(self):
            return [{"id": "wf_x", "name": "DemoTask", "enabled": True}]

        def update_workflow(self, _wf_id, **_kw):
            raise RuntimeError("disk full")

    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: _FailingWfSvc())
    reply = await ctrl.handle_command("/pause DemoTask")
    assert "操作失败" in reply and "disk full" in reply


@pytest.mark.asyncio
async def test_web_chat_folder_contact_filter_and_in_use_eviction_safety():
    from backend.services.web_chat import WebChatService, _dialog_matches_folder

    # Private chat contact vs non-contact filtering
    contact_dialog = {"chat_id": 1, "type": "private", "is_contact": True, "unread_count": 1, "is_archived": False}
    stranger_dialog = {"chat_id": 2, "type": "private", "is_contact": False, "unread_count": 1, "is_archived": False}
    contacts_only = {"contacts": True, "non_contacts": False}
    non_contacts_only = {"contacts": False, "non_contacts": True}
    assert _dialog_matches_folder(contact_dialog, contacts_only) is True
    assert _dialog_matches_folder(stranger_dialog, contacts_only) is False
    assert _dialog_matches_folder(contact_dialog, non_contacts_only) is False
    assert _dialog_matches_folder(stranger_dialog, non_contacts_only) is True

    # Mid-RPC eviction safety: switching to acc_b while acc_a is mid-RPC must defer acc_a stop until RPC finishes
    acc_a_entered = asyncio.Event()
    acc_a_release = asyncio.Event()

    class _SlowSwitchClient:
        def __init__(self, acc: str):
            self.acc = acc
            self.started = False
            self.stopped = False
            self.stopped_mid_rpc = False

        async def start(self):
            self.started = True

        async def stop(self):
            self.stopped = True
            self.started = False

        async def get_me(self):
            return SimpleNamespace(id=1)

        async def get_dialogs(self, limit=25, from_archive=False):
            if self.acc == "acc_a":
                acc_a_entered.set()
                await acc_a_release.wait()
                if self.stopped:
                    self.stopped_mid_rpc = True
            yield SimpleNamespace(
                chat=SimpleNamespace(id=10, title=self.acc, username="", type="private"),
                top_message=None,
                unread_messages_count=0,
                is_pinned=False,
                folder_id=0,
            )

    clients: dict[str, _SlowSwitchClient] = {}

    def _factory(acc: str):
        c = _SlowSwitchClient(acc)
        clients[acc] = c
        return c

    svc = WebChatService(client_factory=_factory, idle_ttl_seconds=1.0, reaper_interval_seconds=0.1)

    task_a = asyncio.create_task(svc.list_dialogs("acc_a"))
    await acc_a_entered.wait()

    # Switch to acc_b while acc_a is actively inside get_dialogs
    dialogs_b = await svc.list_dialogs("acc_b")
    assert len(dialogs_b) == 1
    assert clients["acc_a"].stopped is False  # deferred while acc_a still in_use

    # Release acc_a -> finishes cleanly and immediately disconnects afterwards
    acc_a_release.set()
    dialogs_a = await task_a
    assert len(dialogs_a) == 1
    assert clients["acc_a"].stopped_mid_rpc is False
    assert clients["acc_a"].stopped is True

    await svc.shutdown()


@pytest.mark.asyncio
async def test_telegram_service_prefix_isolation_lock_safety_and_file_mode_fallback(
    tmp_path, monkeypatch
):
    from backend.services import telegram as tg_mod
    from backend.utils import tg_session

    monkeypatch.setattr(tg_session, "_account_store_path", lambda: tmp_path / "accounts.json")
    svc = tg_mod.TelegramService()
    svc.session_dir = tmp_path
    svc._accounts_cache = None

    # 1. _release_session_lock is idempotent and never double-releases
    lock = asyncio.Lock()
    await lock.acquire()
    sess = {"lock": lock, "lock_released": False}
    svc._release_session_lock(sess)
    assert not lock.locked()
    # Re-acquire lock by another owner; calling _release_session_lock on old session must NOT steal it!
    await lock.acquire()
    svc._release_session_lock(sess)
    assert lock.locked()
    lock.release()

    # 2. start_login("acc") must NOT evict pending login session for "acc_2"
    tg_mod._login_sessions.clear()
    acc2_disconnected = {"called": False}

    class _DummyClient:
        async def disconnect(self):
            acc2_disconnected["called"] = True

    acc2_lock = asyncio.Lock()
    await acc2_lock.acquire()
    tg_mod._login_sessions["acc_2_+15550002222"] = {
        "account_name": "acc_2",
        "client": _DummyClient(),
        "lock": acc2_lock,
        "lock_released": False,
        "created_at": time.monotonic(),
    }
    try:
        # Force start_login("acc") to fail early at missing API credentials after cleanup loop
        monkeypatch.delenv("TG_API_ID", raising=False)
        monkeypatch.delenv("TG_API_HASH", raising=False)
        monkeypatch.setattr(
            "backend.services.config.get_config_service",
            lambda: SimpleNamespace(
                get_telegram_config=lambda: {"api_id": "", "api_hash": ""},
                get_global_settings=lambda: {},
            ),
        )
        with pytest.raises(ValueError, match="API ID"):
            await svc.start_login("acc", "+15550001111")
        assert "acc_2_+15550002222" in tg_mod._login_sessions
        assert acc2_disconnected["called"] is False
        assert acc2_lock.locked() is True
    finally:
        tg_mod._login_sessions.clear()
        if acc2_lock.locked():
            acc2_lock.release()

    # 3. File mode falls back to .session_string when .session file doesn't exist
    monkeypatch.setattr(tg_mod, "get_session_mode", lambda: "file")
    fake_str = "1" + "Z" * 64
    svc.import_account_session_string(account_name="str_only_acc", session_string=fake_str)
    s_str, in_mem, missing = svc._resolve_session_mode_args("str_only_acc")
    assert s_str == fake_str
    assert in_mem is True
    assert missing is False

    # 4. list_accounts returns defensive copies (mutating caller list doesn't poison cache)
    first = svc.list_accounts(force_refresh=True)
    assert len(first) == 1
    first[0]["name"] = "corrupted"
    first.clear()
    second = svc.list_accounts(force_refresh=False)
    assert len(second) == 1
    assert second[0]["name"] == "str_only_acc"
