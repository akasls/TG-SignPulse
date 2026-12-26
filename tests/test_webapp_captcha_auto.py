import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from backend.services import captcha_solver as cs
from backend.services.workflows import WorkflowService

_HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None
_REQUIRES_PLAYWRIGHT = pytest.mark.skipif(
    not _HAS_PLAYWRIGHT,
    reason="playwright optional dependency not installed",
)


class _MiniAppClient:
    def __init__(self, body_html: str):
        self._body_html = body_html

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get_chat(self, _target):
        return type("Chat", (), {"id": 999, "title": "MiniAppBot"})()

    async def request_web_view(self, *, chat_id, bot_id, url):
        return f"{url}#tgWebAppData=user%3D123%26hash%3Dabc999&tgWebAppVersion=7.0"

    async def fetch_web_view_url(self, signed_url):
        return 200, self._body_html


def test_config_service_encrypts_captcha_settings(tmp_path, monkeypatch):
    from backend.services.config import ConfigService
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    svc = ConfigService()
    svc.workdir = tmp_path
    svc.save_global_settings(
        {
            "captcha_provider": "capsolver",
            "captcha_api_key": "secret-key-123",
            "captcha_proxy": "socks5://u:p@127.0.0.1:1080",
        }
    )
    raw = (tmp_path / ".global_settings.json").read_text(encoding="utf-8")
    assert "secret-key-123" not in raw
    loaded = svc.get_global_settings()
    assert loaded["captcha_provider"] == "capsolver"
    assert loaded["captcha_api_key"] == "secret-key-123"
    assert loaded["captcha_proxy"] == "socks5://u:p@127.0.0.1:1080"
    assert loaded["captcha_proxy"].startswith("socks5://")


@pytest.mark.asyncio
async def test_captcha_solver_task_mapping(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def fake_post(url, payload, *, timeout):
        calls.append((url, payload))
        if url.endswith("/createTask"):
            assert payload["clientKey"] == "key-1"
            return {"errorId": 0, "taskId": "task-1", "status": "idle"}
        assert payload == {"clientKey": "key-1", "taskId": "task-1"}
        return {
            "errorId": 0,
            "status": "ready",
            "solution": {"token": "tok-abc", "userAgent": "UA-1"},
        }

    monkeypatch.setattr(cs, "_post_json", fake_post)

    res_cap = await cs.solve_turnstile(
        "capsolver",
        "key-1",
        website_url="https://mini.example.com/app",
        website_key="0xAAA",
        action="checkin",
        cdata="c-data",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_cap == {"token": "tok-abc", "user_agent": "UA-1"}
    assert calls[0][0] == "https://api.capsolver.com/createTask"
    cap_task = calls[0][1]["task"]
    assert cap_task["type"] == "AntiTurnstileTaskProxyLess"
    assert cap_task["websiteKey"] == "0xAAA"
    assert cap_task["metadata"] == {"action": "checkin", "cdata": "c-data"}
    assert calls[1][0] == "https://api.capsolver.com/getTaskResult"

    calls.clear()
    res_2c = await cs.solve_turnstile(
        "2captcha",
        "key-1",
        website_url="https://mini2.example.com/app",
        website_key="0xBBB",
        action="managed",
        cdata="c-data",
        pagedata="page-data",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_2c["token"] == "tok-abc"
    assert calls[0][0] == "https://api.2captcha.com/createTask"
    task2 = calls[0][1]["task"]
    assert task2["type"] == "TurnstileTaskProxyless"
    assert task2["action"] == "managed"
    assert task2["data"] == "c-data"
    assert task2["pagedata"] == "page-data"


@pytest.mark.asyncio
async def test_captcha_solver_errors(monkeypatch):
    async def fail_post(url, payload, *, timeout):
        if url.endswith("/createTask"):
            return {"errorId": 1, "errorDescription": "invalid key"}
        return {"errorId": 0, "status": "ready", "solution": {"token": "x"}}

    monkeypatch.setattr(cs, "_post_json", fail_post)
    with pytest.raises(cs.CaptchaSolveError, match="invalid key"):
        await cs.solve_turnstile(
            "2captcha",
            "bad",
            website_url="https://a.example.com",
            website_key="0x1",
            timeout=1,
            poll_interval=0.01,
        )

    with pytest.raises(cs.CaptchaSolveError, match="不支持"):
        await cs.solve_turnstile(
            "unknown",
            "k",
            website_url="https://a.example.com",
            website_key="0x1",
        )
    with pytest.raises(cs.CaptchaSolveError, match="sitekey"):
        await cs.solve_turnstile(
            "capsolver",
            "k",
            website_url="https://a.example.com",
            website_key="",
        )


@pytest.mark.asyncio
async def test_try_webapp_auto_captcha_exposes_vars_and_falls_back(monkeypatch, tmp_path):
    from backend.services import workflows as workflows_mod
    from backend.services.workflow_modules import webapp_browser

    monkeypatch.setattr(workflows_mod, "_workflow_service", None)

    captcha_settings = {
        "captcha_provider": "capsolver",
        "captcha_api_key": "k-123",
        "captcha_proxy": "socks5://127.0.0.1:1080",
    }
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(get_global_settings=lambda: dict(captcha_settings)),
    )

    calls: list[dict] = []

    async def fake_auto(signed_url, *, log_fn, captcha_provider="", captcha_api_key="", proxy=""):
        calls.append(
            {
                "signed_url": signed_url,
                "provider": captcha_provider,
                "api_key": captcha_api_key,
                "proxy": proxy,
            }
        )
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-xyz",
            "cookies": "cf_clearance=clear-1; session=s-1",
            "cf_clearance": "clear-1",
            "user_agent": "Mozilla/5.0 TestUA",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto)

    turnstile_html = (
        '<div class="cf-turnstile" data-sitekey="abc"></div>'
        '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>'
    )
    client = _MiniAppClient(turnstile_html)
    svc = WorkflowService(client_factory=lambda _acc: client)
    ctx = {"trigger_vars": {}}
    logs: list[str] = []
    ok = await svc._try_webapp_verification(
        client,
        999,
        None,
        "打开验证",
        "https://mini.example.com/verify",
        logs.append,
        ctx=ctx,
        save_as="myweb",
        fetch_page=True,
        captcha_auto_solve=True,
    )
    assert ok is True
    assert calls and calls[0]["provider"] == "capsolver"
    assert calls[0]["api_key"] == "k-123"
    assert calls[0]["proxy"] == "socks5://127.0.0.1:1080"
    tv = ctx["trigger_vars"]
    assert tv["webapp.cookies"] == "cf_clearance=clear-1; session=s-1"
    assert tv["webapp.cf_clearance"] == "clear-1"
    assert tv["webapp.user_agent"] == "Mozilla/5.0 TestUA"
    assert tv["webapp.turnstile_token"] == "tok-xyz"
    assert tv["myweb_cookies"] == "cf_clearance=clear-1; session=s-1"
    assert tv["myweb_cf_clearance"] == "clear-1"
    assert any("已自动通过 CF 人机验证" in line for line in logs)

    # Failure path without human wait -> returns False cleanly and logs the reason.
    async def fake_fail(signed_url, *, log_fn, captcha_provider="", captcha_api_key="", proxy=""):
        return {"ok": False, "reason": "Turnstile 未通过（打码平台未能完成验证）"}

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_fail)
    logs2: list[str] = []
    ok2 = await svc._try_webapp_verification(
        client,
        999,
        None,
        "打开验证",
        "https://mini.example.com/verify",
        logs2.append,
        ctx={"trigger_vars": {}},
        save_as="myweb",
        fetch_page=True,
        captcha_auto_solve=True,
    )
    assert ok2 is False
    assert any("自动过 CF 人机验证失败" in line for line in logs2)


class _FakeTurnstileHandler(BaseHTTPRequestHandler):
    auto_html = """<!doctype html>
<html><head><title>Mini App Auto</title></head><body>
<div id="box">waiting</div>
<div id="ts" class="cf-turnstile" data-sitekey="0xAUTO"></div>
<script>
setTimeout(function () {
  window.turnstile = {
    render: function (el, opts) {
      window.__sitekey = opts.sitekey;
      setTimeout(function () { if (opts.callback) opts.callback('auto-token-123'); }, 500);
    }
  };
  window.turnstile.render(document.getElementById('ts'), {
    sitekey: '0xAUTO',
    callback: function (token) {
      window.__got = token;
      document.cookie = 'tg_cb_token=' + token + '; path=/';
      document.getElementById('box').innerText = 'ok:' + token;
    }
  });
}, 50);
</script>
</body></html>"""

    inject_html = """<!doctype html>
<html><head><title>Mini App Inject</title></head><body>
<div id="box">waiting</div>
<div id="ts" class="cf-turnstile" data-sitekey="0xINJECT"></div>
<script>
setTimeout(function () {
  window.turnstile = {
    render: function (el, opts) { window.__rendered = opts; }
  };
  window.turnstile.render(document.getElementById('ts'), {
    sitekey: '0xINJECT',
    action: 'checkin',
    callback: function (token) {
      window.__got = token;
      document.cookie = 'tg_cb_token=' + token + '; path=/';
      document.getElementById('box').innerText = 'ok:' + token;
    }
  });
}, 50);
</script>
</body></html>"""

    implicit_html = """<!doctype html>
<html><head><title>Mini App Implicit</title></head><body>
<div id="box">waiting</div>
<div id="ts" class="cf-turnstile" data-sitekey="0xIMPLICIT"
     data-action="implicit-action" data-callback="onImplicit"></div>
<script>
window.onImplicit = function (token) {
  window.__got = token;
  document.cookie = 'tg_cb_token=' + token + '; path=/';
  document.getElementById('box').innerText = 'ok:' + token;
};
</script>
</body></html>"""

    def do_GET(self):
        if self.path.startswith("/implicit"):
            body = self.implicit_html
        elif self.path.startswith("/auto"):
            body = self.auto_html
        else:
            body = self.inject_html
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", "cf_clearance=fake-clearance; Path=/")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@_REQUIRES_PLAYWRIGHT
@pytest.mark.asyncio
async def test_auto_pass_webapp_browser_auto_and_solver_injection(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    async def _allow_local(_url: str, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url", lambda _url: True)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", _allow_local)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeTurnstileHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs: list[str] = []
        res_auto = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/auto#tgWebAppData=user%3D1%26hash%3Dabc",
            log_fn=logs.append,
            timeout=20.0,
        )
        assert res_auto["ok"] is True, res_auto
        assert res_auto["token"] == "auto-token-123"
        assert "cf_clearance=fake-clearance" in res_auto["cookies"]
        assert "tg_cb_token=auto-token-123" in res_auto["cookies"]
        assert res_auto["cf_clearance"] == "fake-clearance"
        assert res_auto["user_agent"]

        captured: dict = {}

        async def fake_solve(provider, api_key, **kwargs):
            captured.update({"provider": provider, "api_key": api_key, **kwargs})
            return {"token": "solver-token-999", "user_agent": ""}

        monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_solve)
        logs2: list[str] = []
        res_inject = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/inject#tgWebAppData=user%3D1%26hash%3Dabc",
            log_fn=logs2.append,
            timeout=20.0,
            captcha_provider="capsolver",
            captcha_api_key="test-key",
        )
        assert res_inject["ok"] is True, res_inject
        assert res_inject["token"] == "solver-token-999"
        assert "tg_cb_token=solver-token-999" in res_inject["cookies"]
        assert captured["website_key"] == "0xINJECT"
        assert captured["action"] == "checkin"
        assert captured["provider"] == "capsolver"
        assert captured["api_key"] == "test-key"
        assert any("打码 token 已回填到页面" in line for line in logs2)

        # DOM attribute fallback (Turnstile implicit rendering, no window.turnstile.render hook)
        async def fake_solve_implicit(provider, api_key, **kwargs):
            captured.clear()
            captured.update({"provider": provider, "api_key": api_key, **kwargs})
            return {"token": "tok-implicit-1", "user_agent": ""}

        monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_solve_implicit)
        logs3: list[str] = []
        res_implicit = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/implicit#tgWebAppData=user%3D1%26hash%3Dabc",
            log_fn=logs3.append,
            timeout=20.0,
            captcha_provider="2captcha",
            captcha_api_key="test-key-2",
        )
        assert res_implicit["ok"] is True, res_implicit
        assert res_implicit["token"] == "tok-implicit-1"
        assert "tg_cb_token=tok-implicit-1" in res_implicit["cookies"]
        assert captured["website_key"] == "0xIMPLICIT"
        assert captured["action"] == "implicit-action"
        assert captured["provider"] == "2captcha"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_normalize_provider_aliases():
    assert cs.normalize_provider("capmonster") == "capmonster"
    assert cs.normalize_provider("CapMonster.Cloud") == "capmonster"
    assert cs.normalize_provider("capmonster_cloud") == "capmonster"
    assert cs.normalize_provider("captcharun") == "captcharun"
    assert cs.normalize_provider("captcha.run") == "captcharun"
    assert cs.normalize_provider("captcha-run.com") == "captcharun"
    assert cs.normalize_provider("yescaptcha") == "yescaptcha"
    assert cs.normalize_provider("YesCaptcha.com") == "yescaptcha"
    assert cs.normalize_provider("unknown-provider") == ""


@pytest.mark.asyncio
async def test_captcha_solver_new_providers_turnstile(monkeypatch):
    post_calls: list[tuple[str, dict, dict | None]] = []
    get_calls: list[tuple[str, dict | None]] = []
    poll_count = {"n": 0}

    async def fake_post(url, payload, *, timeout, headers=None):
        post_calls.append((url, payload, headers))
        if "api.capmonster.cloud" in url:
            if url.endswith("/createTask"):
                return {"errorId": 0, "taskId": 407533072}
            assert payload["taskId"] == 407533072
            return {
                "errorId": 0,
                "status": "ready",
                "solution": {"token": "tok-cm", "userAgent": "UA-CM"},
            }
        if "api.yescaptcha.com" in url:
            if url.endswith("/createTask"):
                return {"errorId": 0, "taskId": "yc-task-1"}
            poll_count["n"] += 1
            if poll_count["n"] == 1:
                return {"errorId": 0, "status": "processing"}
            return {
                "errorId": 0,
                "status": "ready",
                "solution": {"token": "tok-yc"},
            }
        if "api.captcha-run.com" in url:
            assert headers == {"Authorization": "Bearer cr-token"}
            return {"taskId": "cr-task-1"}
        raise AssertionError(f"Unexpected POST url: {url}")

    async def fake_get(url, *, timeout, headers=None):
        get_calls.append((url, headers))
        assert headers == {"Authorization": "Bearer cr-token"}
        if len(get_calls) == 1:
            return {"status": "Working"}
        return {
            "status": "Success",
            "response": {"token": "tok-cr", "ua": "UA-CR"},
        }

    monkeypatch.setattr(cs, "_post_json", fake_post)
    monkeypatch.setattr(cs, "_get_json", fake_get)

    # 1. CapMonster Cloud (standard Turnstile + integer taskId preservation)
    res_cm = await cs.solve_turnstile(
        "capmonster.cloud",
        "cm-key",
        website_url="https://mini.example.com/app",
        website_key="0xCM1",
        action="login",
        cdata="cm-cdata",
        user_agent="Mozilla/5.0",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_cm == {"token": "tok-cm", "user_agent": "UA-CM"}
    assert post_calls[0][0] == "https://api.capmonster.cloud/createTask"
    cm_task = post_calls[0][1]["task"]
    assert cm_task["type"] == "TurnstileTask"
    assert cm_task["pageAction"] == "login"
    assert cm_task["data"] == "cm-cdata"
    assert cm_task["userAgent"] == "Mozilla/5.0"
    assert "cloudflareTaskType" not in cm_task

    # 1b. CapMonster Cloud with pagedata -> cloudflareTaskType="token"
    post_calls.clear()
    await cs.solve_turnstile(
        "capmonster",
        "cm-key",
        website_url="https://mini.example.com/app",
        website_key="0xCM2",
        pagedata="chl-page-data",
        timeout=5,
        poll_interval=0.01,
    )
    cm_chl_task = post_calls[0][1]["task"]
    assert cm_chl_task["cloudflareTaskType"] == "token"
    assert cm_chl_task["pageData"] == "chl-page-data"
    assert cm_chl_task["pageAction"] == "managed"

    # 2. YesCaptcha
    post_calls.clear()
    poll_count["n"] = 0
    res_yc = await cs.solve_turnstile(
        "yescaptcha",
        "yc-key",
        website_url="https://mini.example.com/yc",
        website_key="0xYC1",
        action="verify",
        cdata="yc-cdata",
        pagedata="yc-pagedata",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_yc == {"token": "tok-yc", "user_agent": ""}
    assert post_calls[0][0] == "https://api.yescaptcha.com/createTask"
    yc_task = post_calls[0][1]["task"]
    assert yc_task["type"] == "TurnstileTaskProxyless"
    assert yc_task["pageAction"] == "verify"
    assert yc_task["data"] == "yc-cdata"
    assert yc_task["pagedata"] == "yc-pagedata"

    # 3. Captcha.run
    post_calls.clear()
    get_calls.clear()
    res_cr = await cs.solve_turnstile(
        "captcha.run",
        "cr-token",
        website_url="https://mini.example.com/cr",
        website_key="0xCR1",
        action="managed",
        cdata="cr-cdata",
        pagedata="cr-pagedata",
        user_agent="Mozilla/5.0 CR",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_cr == {"token": "tok-cr", "user_agent": "UA-CR"}
    assert post_calls[0][0] == "https://api.captcha-run.com/v2/tasks"
    cr_body = post_calls[0][1]
    assert cr_body == {
        "captchaType": "Turnstile",
        "siteKey": "0xCR1",
        "siteReferer": "https://mini.example.com/cr",
        "data": {
            "action": "managed",
            "cData": "cr-cdata",
            "chlPageData": "cr-pagedata",
            "userAgent": "Mozilla/5.0 CR",
        },
    }
    assert get_calls[0][0] == "https://api.captcha-run.com/v2/tasks/cr-task-1"


@pytest.mark.asyncio
async def test_captcha_solver_cloudflare_challenge_and_errors(monkeypatch):
    import base64
    import httpx

    post_calls: list[tuple[str, dict, dict | None]] = []

    async def fake_post(url, payload, *, timeout, headers=None):
        post_calls.append((url, payload, headers))
        if "api.capmonster.cloud" in url:
            if url.endswith("/createTask"):
                return {"errorId": 0, "taskId": 9988}
            return {
                "errorId": 0,
                "status": "ready",
                "solution": {"cf_clearance": "cm-clear-1", "userAgent": "UA-CM"},
            }
        if "api.yescaptcha.com" in url:
            if url.endswith("/createTask"):
                return {"errorId": 0, "taskId": "yc-cf-1"}
            return {
                "errorId": 0,
                "status": "ready",
                "solution": {"cookies": {"cf_clearance": "yc-clear-1"}, "userAgent": "UA-YC"},
            }
        if "api.captcha-run.com" in url:
            return {"taskId": "cr-cf-1"}
        raise AssertionError(f"Unexpected POST url: {url}")

    async def fake_get(url, *, timeout, headers=None):
        return {
            "status": "Success",
            "response": {"cookies": {"cf_clearance": "cr-clear-1"}, "ua": "UA-CR5S"},
        }

    monkeypatch.setattr(cs, "_post_json", fake_post)
    monkeypatch.setattr(cs, "_get_json", fake_get)

    # CapMonster Cloud cf_clearance mode
    res_cm = await cs.solve_cloudflare_challenge(
        "capmonster",
        "cm-key",
        website_url="https://cf.example.com/",
        proxy="http://user1:pass1@1.2.3.4:8080",
        website_key="0xSITEKEY",
        user_agent="UA-Browser",
        html="<html>Just a moment...</html>",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_cm["cookies"] == {"cf_clearance": "cm-clear-1"}
    cm_task = post_calls[0][1]["task"]
    assert cm_task["type"] == "TurnstileTask"
    assert cm_task["cloudflareTaskType"] == "cf_clearance"
    assert base64.b64decode(cm_task["htmlPageBase64"]).decode("utf-8") == "<html>Just a moment...</html>"
    assert cm_task["proxyType"] == "http"
    assert cm_task["proxyAddress"] == "1.2.3.4"
    assert cm_task["proxyPort"] == 8080
    assert cm_task["proxyLogin"] == "user1"
    assert cm_task["proxyPassword"] == "pass1"

    # Captcha.run CloudFlare5s
    post_calls.clear()
    res_cr = await cs.solve_cloudflare_challenge(
        "captcharun",
        "cr-key",
        website_url="https://cf.example.com/",
        proxy="http://u2:p2@5.6.7.8:3188",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_cr["cookies"] == {"cf_clearance": "cr-clear-1"}
    assert res_cr["user_agent"] == "UA-CR5S"
    assert post_calls[0][1] == {
        "captchaType": "CloudFlare5s",
        "siteReferer": "https://cf.example.com/",
        "host": "5.6.7.8",
        "port": 3188,
        "login": "u2",
        "password": "p2",
    }

    # YesCaptcha CloudFlareTaskS2
    post_calls.clear()
    res_yc = await cs.solve_cloudflare_challenge(
        "yescaptcha",
        "yc-key",
        website_url="https://cf.example.com/",
        proxy="http://u3:p3@9.8.7.6:9000",
        user_agent="UA-Browser",
        timeout=5,
        poll_interval=0.01,
    )
    assert res_yc["cookies"] == {"cf_clearance": "yc-clear-1"}
    assert res_yc["user_agent"] == "UA-YC"
    yc_task = post_calls[0][1]["task"]
    assert yc_task["type"] == "CloudFlareTaskS2"
    assert yc_task["proxy"] == "http://u3:p3@9.8.7.6:9000"
    assert yc_task["waitLoad"] is True
    assert yc_task["requiredCookies"] == ["cf_clearance"]

    # 2Captcha does not support cookie-based managed challenge
    with pytest.raises(cs.CaptchaSolveError, match="不支持"):
        await cs.solve_cloudflare_challenge(
            "2captcha",
            "k",
            website_url="https://cf.example.com/",
            proxy="http://1.2.3.4:8080",
        )

    # Captcha.run task failure status
    async def fail_get(url, *, timeout, headers=None):
        return {"status": "Fail", "reason": "ERROR_CAPTCHA_UNSOLVABLE"}

    monkeypatch.setattr(cs, "_get_json", fail_get)
    with pytest.raises(cs.CaptchaSolveError, match="ERROR_CAPTCHA_UNSOLVABLE"):
        await cs.solve_turnstile(
            "captcharun",
            "cr-key",
            website_url="https://a.example.com",
            website_key="0x1",
            timeout=5,
            poll_interval=0.01,
        )

    # HTTP 401/403 structured JSON errors are surfaced cleanly
    resp_401 = httpx.Response(
        401,
        json={"statusCode": 401, "message": "Authorization 错误", "error": "Unauthorized"},
        request=httpx.Request("GET", "https://api.captcha-run.com/v2/tasks/1"),
    )
    with pytest.raises(cs.CaptchaSolveError, match="Authorization 错误"):
        cs._parse_json_response(resp_401)

    resp_403 = httpx.Response(
        403,
        json={"errorId": 1, "errorCode": "ERROR_KEY_DOES_NOT_EXIST", "errorDescription": "Invalid clientKey"},
        request=httpx.Request("POST", "https://api.capmonster.cloud/createTask"),
    )
    with pytest.raises(cs.CaptchaSolveError, match="Invalid clientKey"):
        cs._parse_json_response(resp_403)


@pytest.mark.asyncio
async def test_config_route_and_export_for_new_captcha_providers(monkeypatch, tmp_path):
    import json
    from fastapi import HTTPException
    from backend.api.routes import config as config_routes
    from backend.services.config import ConfigService
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    svc = ConfigService()
    svc.workdir = tmp_path
    svc.signs_dir = tmp_path / "signs"
    svc.monitors_dir = tmp_path / "monitors"
    svc.signs_dir.mkdir(parents=True, exist_ok=True)
    svc.monitors_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config_routes, "get_config_service", lambda: svc)

    for raw_val, expected in (
        ("capmonster", "capmonster"),
        ("capmonster.cloud", "capmonster"),
        ("captcharun", "captcharun"),
        ("captcha.run", "captcharun"),
        ("yescaptcha", "yescaptcha"),
    ):
        req = config_routes.GlobalSettingsRequest(
            captcha_provider=raw_val,
            captcha_api_key=f"key-{expected}",
            captcha_proxy="http://u:p@127.0.0.1:8080",
        )
        res = await config_routes.save_global_settings(req, current_user=SimpleNamespace(username="admin"))
        assert res.success is True
        loaded = svc.get_global_settings()
        assert loaded["captcha_provider"] == expected
        assert loaded["captcha_api_key"] == f"key-{expected}"

    # Invalid provider rejected with 400 listing new providers
    bad_req = config_routes.GlobalSettingsRequest(captcha_provider="badprovider")
    with pytest.raises(HTTPException) as exc_info:
        await config_routes.save_global_settings(bad_req, current_user=SimpleNamespace(username="admin"))
    assert exc_info.value.status_code == 400
    assert "capmonster" in exc_info.value.detail
    assert "captcharun" in exc_info.value.detail
    assert "yescaptcha" in exc_info.value.detail

    # Export without secrets must scrub captcha_api_key and captcha_proxy
    exported = json.loads(svc.export_all_configs(include_secrets=False))
    assert exported["settings"]["global"]["captcha_provider"] == "yescaptcha"
    assert exported["settings"]["global"]["captcha_api_key"] == ""
    assert exported["settings"]["global"]["captcha_proxy"] == ""

    # Importing scrubbed export preserves existing captcha_api_key
    svc.import_all_configs(json.dumps(exported), overwrite=True)
    after_import = svc.get_global_settings()
    assert after_import["captcha_api_key"] == "key-yescaptcha"
    assert after_import["captcha_proxy"] == "http://u:p@127.0.0.1:8080"


class _FakeChallengeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        cookie_hdr = self.headers.get("Cookie", "")
        if "cf_clearance=cleared-by-solver" in cookie_hdr:
            body = "<!doctype html><html><head><title>Mini App OK</title></head><body>done</body></html>"
        else:
            body = (
                "<!doctype html><html><head><title>Just a moment...</title></head><body>"
                '<div class="cf-turnstile" data-sitekey="0xCHL"></div>'
                "</body></html>"
            )
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@_REQUIRES_PLAYWRIGHT
@pytest.mark.asyncio
async def test_auto_pass_webapp_browser_challenge_cookie_with_captcharun(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    async def _allow_local(_url: str, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url", lambda _url: True)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", _allow_local)
    monkeypatch.setattr(webapp_browser, "_playwright_proxy", lambda _proxy: None)

    captured: dict = {}

    async def fake_challenge(provider, api_key, **kwargs):
        captured.update({"provider": provider, "api_key": api_key, **kwargs})
        return {
            "cookies": {"cf_clearance": "cleared-by-solver"},
            "token": "",
            "user_agent": "Mozilla/5.0 CaptchaRunUA",
        }

    monkeypatch.setattr(webapp_browser, "solve_cloudflare_challenge", fake_challenge)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeChallengeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs: list[str] = []
        res = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/#tgWebAppData=user%3D1%26hash%3Dabc",
            log_fn=logs.append,
            timeout=20.0,
            captcha_provider="captcharun",
            captcha_api_key="cr-token-1",
            proxy="http://u:p@127.0.0.1:8080",
        )
        assert res["ok"] is True, res
        assert res["cf_clearance"] == "cleared-by-solver"
        assert res["user_agent"] == "Mozilla/5.0 CaptchaRunUA"
        assert captured["provider"] == "captcharun"
        assert captured["api_key"] == "cr-token-1"
        assert captured["proxy"] == "http://u:p@127.0.0.1:8080"
        assert "#tgWebAppData" not in captured["website_url"]
        assert any("CF Clearance Cookie" in line for line in logs)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


class _FakeSpaTurnstileHandler(BaseHTTPRequestHandler):
    spa_html = """<!doctype html>
<html><head><title>SPA Mini App</title></head><body>
<div id="app">loading...</div>
<script>
setTimeout(function () {
  var el = document.createElement('div');
  el.id = 'ts';
  el.setAttribute('data-sitekey', '0xSPAKEY');
  document.getElementById('app').appendChild(el);
  window.turnstile = {
    render: function (container, opts) { return 'widget-1'; },
    execute: function (widgetId) { window.__executed = widgetId; }
  };
  var wid = window.turnstile.render(el, {
    sitekey: '0xSPAKEY',
    execution: 'execute',
    callback: function (token) {
      fetch('/verify-api?token=' + encodeURIComponent(token));
    }
  });
  window.turnstile.execute(wid);
}, 400);
</script>
</body></html>"""

    def do_GET(self):
        if self.path.startswith("/verify-api"):
            body = '{"ok":true}'
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Set-Cookie", "verified_session=spa-ok-1; Path=/")
            self.end_headers()
            self.wfile.write(data)
            return
        data = self.spa_html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@_REQUIRES_PLAYWRIGHT
@pytest.mark.asyncio
async def test_spa_turnstile_delayed_mount_execute_hook_and_no_initdata_leak(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    async def _allow_local(_url: str, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url", lambda _url: True)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", _allow_local)

    captured: dict = {}

    async def fake_solve(provider, api_key, **kwargs):
        captured.update({"provider": provider, "api_key": api_key, **kwargs})
        return {"token": "spa-solved-token", "user_agent": ""}

    monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_solve)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeSpaTurnstileHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs: list[str] = []
        res = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/spa#tgWebAppData=user%3D999%26hash%3DSECRET_HASH",
            log_fn=logs.append,
            timeout=20.0,
            captcha_provider="yescaptcha",
            captcha_api_key="yc-key-1",
        )
        assert res["ok"] is True, res
        assert res["token"] == "spa-solved-token"
        assert "verified_session=spa-ok-1" in res["cookies"]
        assert captured["website_key"] == "0xSPAKEY"
        assert captured["website_url"] == f"http://127.0.0.1:{port}/spa"
        assert "SECRET_HASH" not in captured["website_url"]
        assert "#tgWebAppData" not in captured["website_url"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.asyncio
async def test_executor_spa_auto_solve_reply_keyboard_and_proxy_reuse(monkeypatch):
    from backend.services import workflows as workflows_mod
    from backend.services.workflow_modules import executor as executor_mod
    from backend.services.workflow_modules import webapp_browser
    from backend.utils.telegram_links import extract_webapp_buttons_from_message

    monkeypatch.setattr(workflows_mod, "_workflow_service", None)

    # 1. ReplyKeyboardMarkup web_app button extraction
    fake_reply_msg = SimpleNamespace(
        reply_markup=SimpleNamespace(
            inline_keyboard=None,
            keyboard=[
                [SimpleNamespace(text="打开签到小程序", web_app=SimpleNamespace(url="https://mini.example.com/sign"))]
            ],
        )
    )
    assert extract_webapp_buttons_from_message(fake_reply_msg) == [
        ("打开签到小程序", "https://mini.example.com/sign")
    ]

    # 2. SPA HTML (HTTP 200 without inline cf-turnstile) + fetch_page=False both trigger auto_pass_webapp_captcha
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "captcha_provider": "capmonster",
                "captcha_api_key": "cm-key",
                "captcha_proxy": "http://u:p@1.2.3.4:8080",
            }
        ),
    )
    auto_calls: list[dict] = []

    async def fake_auto(signed_url, *, log_fn, captcha_provider="", captcha_api_key="", proxy=""):
        auto_calls.append({"url": signed_url, "provider": captcha_provider, "proxy": proxy})
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-spa",
            "cookies": "cf_clearance=cl-spa",
            "cf_clearance": "cl-spa",
            "user_agent": "UA-SPA",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto)

    spa_client = _MiniAppClient("<html><body><div id='app'></div><script src='/app.js'></script></body></html>")
    svc = WorkflowService(client_factory=lambda _acc: spa_client)

    ctx = {"trigger_vars": {}}
    ok_spa = await svc._try_webapp_verification(
        spa_client,
        999,
        None,
        "打开小程序",
        "https://mini.example.com/spa",
        lambda _m: None,
        ctx=ctx,
        fetch_page=True,
        captcha_auto_solve=True,
    )
    assert ok_spa is True
    assert len(auto_calls) == 1
    assert ctx["webapp_proxy"] == "http://u:p@1.2.3.4:8080"

    # Also works when fetch_page=False and captcha_auto_solve=True
    ok_nofetch = await svc._try_webapp_verification(
        spa_client,
        999,
        None,
        "打开小程序",
        "https://mini.example.com/spa",
        lambda _m: None,
        ctx={"trigger_vars": {}},
        fetch_page=False,
        captcha_auto_solve=True,
    )
    assert ok_nofetch is True
    assert len(auto_calls) == 2

    # 3. Downstream http_request referencing {webapp.cookies} reuses ctx["webapp_proxy"]
    captured_http: dict = {}

    async def fake_fetch(method, url, **kwargs):
        captured_http.update({"method": method, "url": url, **kwargs})
        return 200, '{"status":"signed"}', url

    monkeypatch.setattr(executor_mod, "safe_fetch_bounded", fake_fetch)
    monkeypatch.setattr(executor_mod, "is_safe_outbound_url", lambda _u: True)

    await svc._execute_step(
        spa_client,
        {
            "type": "http_request",
            "method": "POST",
            "url": "https://mini.example.com/api/checkin",
            "headers": "Cookie: {webapp.cookies}\nUser-Agent: {webapp.user_agent}",
            "body": '{"token":"{webapp.turnstile_token}"}',
        },
        ctx,
        lambda _m: None,
    )
    assert captured_http["proxy"] == "http://u:p@1.2.3.4:8080"
    assert captured_http["headers"]["Cookie"] == "cf_clearance=cl-spa"
    assert captured_http["headers"]["User-Agent"] == "UA-SPA"


def test_dry_run_and_diagnostics_for_open_webapp_auto_solve():
    from backend.services.workflow_modules.diagnostics import validate_workflow_health_data
    from backend.services.workflow_modules.dry_run import run_workflow_dry_run
    from backend.services.workflows import _render_wf_template, match_monitor_message

    wf = {
        "name": "小程序自动签到",
        "trigger_mode": "daily",
        "account_names": ["acc1"],
        "target_bot": "@demo_bot",
        "steps": [
            {
                "id": "s1",
                "type": "open_webapp",
                "enabled": True,
                "button_text": "签到",
                "save_as": "webapp",
                "fetch_page": True,
                "captcha_auto_solve": True,
            },
            {
                "id": "s2",
                "type": "http_request",
                "enabled": True,
                "method": "POST",
                "url": "https://mini.example.com/api/sign",
                "headers": "Cookie: {webapp.cookies}",
                "body": '{"token":"{webapp.turnstile_token}"}',
            },
        ],
    }

    dr = run_workflow_dry_run(
        workflow_id="wf_webapp_test",
        wf=wf,
        resolved_accounts=["acc1"],
        targets=["@demo_bot"],
        has_ai_tools=True,
        render_template=_render_wf_template,
        match_monitor=match_monitor_message,
    )
    assert dr["ok"] is True
    assert dr["final_vars"]["webapp.cf_clearance"] == "mock_cf_clearance"
    assert dr["final_vars"]["webapp.turnstile_token"] == "0.mock_turnstile_token"
    assert "0.mock_turnstile_token" in dr["steps"][1]["rendered_preview"]

    diag = validate_workflow_health_data(
        wf,
        all_accounts=["acc1"],
        resolved_accounts=["acc1"],
        targets=["@demo_bot"],
        has_ai_tools=True,
        global_settings_getter=lambda: {"captcha_provider": "captcharun", "captcha_api_key": ""},
    )
    assert diag["ok"] is True
    assert any("缺少 API Key" in c["title"] for c in diag["checks"])


@pytest.mark.asyncio
async def test_check_balance_all_providers_and_test_captcha_route(monkeypatch, tmp_path):
    from fastapi import HTTPException
    from backend.api.routes import config as config_routes
    from backend.services.config import ConfigService
    from backend.utils import tg_session

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tg_session, "update_global_semaphore", lambda _n: None)

    seen_calls: list[tuple[str, str, dict | None]] = []

    async def fake_post(url, payload, *, timeout, headers=None):
        seen_calls.append(("POST", url, headers))
        if "yescaptcha" in url:
            return {"errorId": 0, "balance": 12500}
        return {"errorId": 0, "balance": 18.75}

    async def fake_get(url, *, timeout, headers=None):
        seen_calls.append(("GET", url, headers))
        return {"balance": "42.125"}

    monkeypatch.setattr(cs, "_post_json", fake_post)
    monkeypatch.setattr(cs, "_get_json", fake_get)

    r_yc = await cs.check_balance("yescaptcha", "yc-k", base_url="https://cn.yescaptcha.com/")
    assert r_yc["balance"] == 12500.0
    assert r_yc["unit"] == "points"
    assert seen_calls[-1] == ("POST", "https://cn.yescaptcha.com/getBalance", None)

    r_cr = await cs.check_balance("captcharun", "cr-tok", base_url="https://apicf.captcha-run.com")
    assert r_cr["balance"] == 42.125
    assert seen_calls[-1] == (
        "GET",
        "https://apicf.captcha-run.com/v2/users/self/wallet",
        {"Authorization": "Bearer cr-tok"},
    )

    r_cm = await cs.check_balance("capmonster", "cm-k")
    assert r_cm["balance"] == 18.75
    assert r_cm["unit"] == "USD"
    assert seen_calls[-1] == ("POST", "https://api.capmonster.cloud/getBalance", None)

    # Route test: save captcha_base_url + reject SSRF base_url + test-captcha endpoint
    svc = ConfigService()
    svc.workdir = tmp_path
    svc.signs_dir = tmp_path / "signs"
    svc.monitors_dir = tmp_path / "monitors"
    svc.signs_dir.mkdir(parents=True, exist_ok=True)
    svc.monitors_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(config_routes, "get_config_service", lambda: svc)

    save_res = await config_routes.save_global_settings(
        config_routes.GlobalSettingsRequest(
            captcha_provider="yescaptcha",
            captcha_api_key="yc-secret",
            captcha_base_url="https://cn.yescaptcha.com/",
        ),
        current_user=SimpleNamespace(username="admin"),
    )
    assert save_res.success is True
    assert svc.get_global_settings()["captcha_base_url"] == "https://cn.yescaptcha.com"

    test_res = await config_routes.test_captcha_provider(
        config_routes.TestCaptchaRequest(),
        current_user=SimpleNamespace(username="admin"),
    )
    assert test_res.ok is True
    assert test_res.balance == 12500.0
    assert test_res.base_url == "https://cn.yescaptcha.com"

    with pytest.raises(HTTPException) as bad_exc:
        await config_routes.save_global_settings(
            config_routes.GlobalSettingsRequest(
                captcha_base_url="http://169.254.169.254/latest/meta-data"
            ),
            current_user=SimpleNamespace(username="admin"),
        )
    assert bad_exc.value.status_code == 400


@pytest.mark.asyncio
async def test_solve_recaptcha_v2_and_hcaptcha_all_providers(monkeypatch):
    post_calls: list[tuple[str, dict]] = []

    async def fake_post(url, payload, *, timeout, headers=None):
        post_calls.append((url, payload))
        if url.endswith("/v2/tasks"):
            return {"taskId": "cr-1"}
        if url.endswith("/createTask"):
            return {"errorId": 0, "taskId": "t-1"}
        return {
            "errorId": 0,
            "status": "ready",
            "solution": {"gRecaptchaResponse": "tok-resp", "userAgent": "UA-X"},
        }

    async def fake_get(url, *, timeout, headers=None):
        return {"status": "Success", "response": {"gRecaptchaResponse": "tok-cr"}}

    monkeypatch.setattr(cs, "_post_json", fake_post)
    monkeypatch.setattr(cs, "_get_json", fake_get)

    expected_rc = {
        "capsolver": "ReCaptchaV2TaskProxyLess",
        "2captcha": "RecaptchaV2TaskProxyless",
        "capmonster": "RecaptchaV2TaskProxyless",
        "yescaptcha": "NoCaptchaTaskProxyless",
    }
    for prov, exp_type in expected_rc.items():
        post_calls.clear()
        res = await cs.solve_recaptcha_v2(
            prov, "k", website_url="https://example.com", website_key="6LeKey", timeout=5, poll_interval=0.01
        )
        assert res["token"] == "tok-resp"
        assert post_calls[0][1]["task"]["type"] == exp_type

    post_calls.clear()
    res_cr_rc = await cs.solve_recaptcha_v2(
        "captcharun", "k", website_url="https://example.com", website_key="6LeKey", is_invisible=True, timeout=5, poll_interval=0.01
    )
    assert res_cr_rc["token"] == "tok-cr"
    assert post_calls[0][1]["captchaType"] == "ReCaptchaV2"
    assert post_calls[0][1]["isInvisible"] is True

    expected_hc = {
        "capsolver": "HCaptchaTaskProxyLess",
        "2captcha": "HCaptchaTaskProxyless",
        "capmonster": "HCaptchaTaskProxyless",
        "yescaptcha": "HCaptchaTaskProxyless",
    }
    for prov, exp_type in expected_hc.items():
        post_calls.clear()
        res = await cs.solve_hcaptcha(
            prov, "k", website_url="https://example.com", website_key="hc-key", rqdata="rq-1", timeout=5, poll_interval=0.01
        )
        assert res["token"] == "tok-resp"
        assert post_calls[0][1]["task"]["type"] == exp_type

    post_calls.clear()
    res_cr_hc = await cs.solve_hcaptcha(
        "captcharun", "k", website_url="https://example.com", website_key="hc-key", rqdata="rq-2", timeout=5, poll_interval=0.01
    )
    assert res_cr_hc["token"] == "tok-cr"
    assert post_calls[0][1]["captchaType"] == "HCaptcha"
    assert post_calls[0][1]["data"] == "rq-2"


class _FakeMultiCaptchaHandler(BaseHTTPRequestHandler):
    rc_html = """<!doctype html>
<html><head><title>Mini App reCAPTCHA</title></head><body>
<div class="g-recaptcha" data-sitekey="6LeTESTKEY" data-callback="onRcDone"></div>
<textarea name="g-recaptcha-response"></textarea>
<button id="checkin-btn" onclick="doSign()">立即签到</button>
<div id="status">未签到</div>
<script>
window.__rcToken = '';
window.onRcDone = function (tok) { window.__rcToken = tok; };
function doSign() {
  if (window.__rcToken) {
    document.getElementById('status').innerText = '已签到成功 +20 积分';
  }
}
</script>
</body></html>"""

    hc_html = """<!doctype html>
<html><head><title>Mini App hCaptcha</title></head><body>
<div class="h-captcha" data-sitekey="hc-site-123" data-callback="onHcDone"></div>
<textarea name="h-captcha-response"></textarea>
<div id="status">waiting</div>
<script>
window.onHcDone = function (tok) {
  document.getElementById('status').innerText = 'hcaptcha-ok:' + tok;
};
</script>
</body></html>"""

    def do_GET(self):
        body = self.hc_html if self.path.startswith("/hc") else self.rc_html
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@_REQUIRES_PLAYWRIGHT
@pytest.mark.asyncio
async def test_webapp_browser_recaptcha_hcaptcha_post_click_and_page_text(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    async def _allow_local(_url: str, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url", lambda _url: True)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", _allow_local)

    rc_calls: list[dict] = []
    hc_calls: list[dict] = []

    async def fake_rc(provider, api_key, **kwargs):
        rc_calls.append({"provider": provider, **kwargs})
        return {"token": "rc-tok-999", "user_agent": ""}

    async def fake_hc(provider, api_key, **kwargs):
        hc_calls.append({"provider": provider, **kwargs})
        return {"token": "hc-tok-888", "user_agent": ""}

    monkeypatch.setattr(webapp_browser, "solve_recaptcha_v2", fake_rc)
    monkeypatch.setattr(webapp_browser, "solve_hcaptcha", fake_hc)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeMultiCaptchaHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs_rc: list[str] = []
        res_rc = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/rc#tgWebAppData=user%3D1",
            log_fn=logs_rc.append,
            timeout=20.0,
            captcha_provider="capmonster",
            captcha_api_key="cm-key",
            post_click_text="立即签到",
        )
        assert res_rc["ok"] is True, res_rc
        assert res_rc["token"] == "rc-tok-999"
        assert "已签到成功 +20 积分" in res_rc["page_text"]
        assert rc_calls and rc_calls[0]["website_key"] == "6LeTESTKEY"
        assert any("点击按钮「立即签到」" in line for line in logs_rc)

        logs_hc: list[str] = []
        res_hc = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/hc#tgWebAppData=user%3D1",
            log_fn=logs_hc.append,
            timeout=20.0,
            captcha_provider="yescaptcha",
            captcha_api_key="yc-key",
        )
        assert res_hc["ok"] is True, res_hc
        assert res_hc["token"] == "hc-tok-888"
        assert "hcaptcha-ok:hc-tok-888" in res_hc["page_text"]
        assert hc_calls and hc_calls[0]["website_key"] == "hc-site-123"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.asyncio
async def test_no_browser_pure_api_fallback_and_click_button_linkage(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    # 1. Pure-API fallback works without Playwright for static Turnstile & CF 5s challenge
    async def fake_ts(provider, api_key, **kwargs):
        assert kwargs["website_key"] == "0xSTATIC"
        assert kwargs["base_url"] == "https://cn.yescaptcha.com"
        return {"token": "pure-api-ts-token", "user_agent": ""}

    monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_ts)
    res_pure = await webapp_browser._solve_without_browser(
        "https://mini.example.com/verify#tgWebAppData=secret",
        log_fn=lambda _m: None,
        provider="yescaptcha",
        api_key="yc-k",
        proxy="",
        base_url="https://cn.yescaptcha.com",
        initial_html='<div class="cf-turnstile" data-sitekey="0xSTATIC"></div>',
        timeout=20.0,
    )
    assert res_pure["ok"] is True
    assert res_pure["token"] == "pure-api-ts-token"

    # 2. click_button hitting a web_app button links to global captcha provider automatically
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "captcha_provider": "captcharun",
                "captcha_api_key": "cr-token",
                "captcha_base_url": "https://apicf.captcha-run.com",
            }
        ),
    )
    auto_seen: list[dict] = []

    async def fake_auto(signed_url, **kwargs):
        auto_seen.append({"url": signed_url, **kwargs})
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-linked",
            "cookies": "cf_clearance=cl-1",
            "cf_clearance": "cl-1",
            "user_agent": "UA-1",
            "page_text": "验证已完成",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto)

    class _ClickWebAppClient(_MiniAppClient):
        async def get_chat_history(self, chat_id, limit=10):
            msg = SimpleNamespace(
                id=10,
                from_user=SimpleNamespace(id=999),
                reply_markup=SimpleNamespace(
                    inline_keyboard=[
                        [SimpleNamespace(text="点我验证", callback_data=None, url=None, web_app=SimpleNamespace(url="https://mini.example.com/v"))]
                    ],
                    keyboard=None,
                ),
            )
            yield msg

    client = _ClickWebAppClient('<div class="cf-turnstile" data-sitekey="0xLINK"></div>')
    svc = WorkflowService(client_factory=lambda _acc: client)
    ctx = {"trigger_vars": {}}
    clicked = await svc._click_button_in_chat(
        client,
        999,
        "点我验证",
        wait_timeout=2.0,
        log_fn=lambda _m: None,
        ctx=ctx,
    )
    assert clicked is True
    assert auto_seen and auto_seen[0]["captcha_provider"] == "captcharun"
    assert auto_seen[0]["captcha_base_url"] == "https://apicf.captcha-run.com"
    assert ctx["trigger_vars"]["webapp.page_text"] == "验证已完成"
    assert ctx["trigger_vars"]["webapp.captcha_token"] == "tok-linked"


class _FakeSecurityVerifyMiniAppHandler(BaseHTTPRequestHandler):
    verified_hits = 0

    verify_html = """<!doctype html>
<html><head><title>安全验证</title></head><body>
<h2>安全验证</h2>
<p>请完成下面的人机验证。</p>
<div id="ts" class="cf-turnstile" data-sitekey="0xVERIFYGATE"></div>
<script>
window.Telegram = { WebApp: { initData: 'user=123', close: function () { window.__closedReal = true; } } };
setTimeout(function () {
  window.turnstile = {
    render: function (el, opts) { window.__opts = opts; }
  };
  window.turnstile.render(document.getElementById('ts'), {
    sitekey: '0xVERIFYGATE',
    callback: function (token) {
      fetch('/api/verify-pass?token=' + encodeURIComponent(token))
        .then(function () {
          document.body.innerText = '验证成功';
          window.Telegram.WebApp.close();
        });
    }
  });
}, 80);
</script>
</body></html>"""

    def do_GET(self):
        if self.path.startswith("/api/verify-pass"):
            type(self).verified_hits += 1
            data = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        data = self.verify_html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@_REQUIRES_PLAYWRIGHT
@pytest.mark.asyncio
async def test_security_verify_gate_flow_confirm_button_and_optional_skip(monkeypatch):
    from backend.services.workflow_modules import templates as tpl_mod
    from backend.services.workflow_modules import webapp_browser
    from backend.services.workflows import normalize_step

    # 1. Built-in template exists and normalizes cleanly
    tpls = tpl_mod.get_builtin_templates()
    mv_tpl = next((t for t in tpls if t["id"] == "miniapp_captcha_verify_checkin"), None)
    assert mv_tpl is not None
    norm0 = normalize_step(mv_tpl["steps"][0])
    assert norm0["button_text"] == ""
    assert norm0["confirm_button_text"] == ""
    assert norm0["optional"] is True
    assert norm0["captcha_auto_solve"] is True

    # 2. Browser waits for /api/verify-pass fetch + Telegram.WebApp.close()
    async def _allow_local(_url: str, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url", lambda _url: True)
    monkeypatch.setattr(webapp_browser, "is_safe_outbound_url_async", _allow_local)
    _FakeSecurityVerifyMiniAppHandler.verified_hits = 0

    async def fake_ts(provider, api_key, **kwargs):
        return {"token": "verify-gate-tok", "user_agent": ""}

    monkeypatch.setattr(webapp_browser, "solve_turnstile", fake_ts)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeSecurityVerifyMiniAppHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        logs_b: list[str] = []
        res_b = await webapp_browser.auto_pass_webapp_captcha(
            f"http://127.0.0.1:{port}/verify#tgWebAppData=user%3D123",
            log_fn=logs_b.append,
            timeout=20.0,
            captcha_provider="capmonster",
            captcha_api_key="cm-k",
        )
        assert res_b["ok"] is True, res_b
        assert _FakeSecurityVerifyMiniAppHandler.verified_hits == 1
        assert any("主动请求关闭" in line for line in logs_b)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    # 3. Executor: open_webapp matches "🛡 立即验证 (2 秒)", passes verify, auto-clicks "✅ 已验证，继续"
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {"captcha_provider": "capmonster", "captcha_api_key": "cm-k"}
        ),
    )

    async def fake_auto_ok(signed_url, **kwargs):
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-v",
            "cookies": "",
            "cf_clearance": "",
            "user_agent": "UA",
            "page_text": "验证成功",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto_ok)

    clicked_callbacks: list[str] = []

    class _VerifyGateBotClient(_MiniAppClient):
        def __init__(self, has_gate: bool):
            super().__init__('<div class="cf-turnstile" data-sitekey="0xV"></div>')
            self.has_gate = has_gate

        async def get_chat_history(self, chat_id, limit=8):
            if self.has_gate:
                yield SimpleNamespace(
                    id=50,
                    from_user=SimpleNamespace(id=999),
                    text="快速安全验证（约 2 秒）",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="🛡 立即验证 (2 秒)", callback_data=None, url=None, web_app=SimpleNamespace(url="https://verify.example.com/gate"))],
                            [SimpleNamespace(text="✅ 已验证，继续", callback_data="verify_continue", url=None, web_app=None)],
                            [SimpleNamespace(text="🏠 主菜单", callback_data="main_menu", url=None, web_app=None)],
                        ],
                        keyboard=None,
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=51,
                    from_user=SimpleNamespace(id=999),
                    text="欢迎回来，直接签到即可",
                    reply_markup=None,
                )

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            clicked_callbacks.append(str(callback_data))
            return SimpleNamespace(message="验证通过，请继续签到")

    gate_client = _VerifyGateBotClient(has_gate=True)
    svc = WorkflowService(client_factory=lambda _acc: gate_client)
    step_cfg = {
        "type": "open_webapp",
        "button_text": "立即验证, 安全验证",
        "confirm_button_text": "已验证，继续, 已验证",
        "captcha_auto_solve": True,
        "optional": True,
        "wait_timeout": 1,
    }
    ctx1 = {"current_chat_id": 999, "trigger_vars": {}}
    logs1: list[str] = []
    await svc._execute_step(gate_client, step_cfg, ctx1, logs1.append)
    assert clicked_callbacks == ["verify_continue"]
    assert any("已点击验证后确认继续按钮" in line for line in logs1)

    # 4. When already verified today (no Mini App button), optional=True skips cleanly
    clicked_callbacks.clear()
    nogate_client = _VerifyGateBotClient(has_gate=False)
    ctx2 = {"current_chat_id": 999, "trigger_vars": {}}
    logs2: list[str] = []
    await svc._execute_step(nogate_client, step_cfg, ctx2, logs2.append)
    assert clicked_callbacks == []
    assert any("已自动跳过" in line for line in logs2)


@pytest.mark.asyncio
async def test_zero_config_auto_confirm_global_proxy_and_transparent_click_gate(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    # 1. resolve_captcha_config automatically falls back to global_proxy
    cfg = cs.resolve_captcha_config(
        {
            "captcha_provider": "yescaptcha",
            "captcha_api_key": "yc-1",
            "captcha_proxy": "",
            "global_proxy": "socks5://127.0.0.1:1080",
        }
    )
    assert cfg["proxy"] == "socks5://127.0.0.1:1080"

    # 2. Zero-config open_webapp (blank button_text & blank confirm_button_text) auto-clicks "✅ 已验证，继续"
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "captcha_provider": "yescaptcha",
                "captcha_api_key": "yc-1",
                "global_proxy": "socks5://127.0.0.1:1080",
            }
        ),
    )

    async def fake_auto_ok(signed_url, **kwargs):
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-zero",
            "cookies": "",
            "cf_clearance": "",
            "user_agent": "UA",
            "page_text": "验证成功",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto_ok)

    state = {"verified": False, "callbacks": []}

    class _ZeroConfigBotClient(_MiniAppClient):
        async def get_chat_history(self, chat_id, limit=10):
            if not state["verified"]:
                yield SimpleNamespace(
                    id=60,
                    from_user=SimpleNamespace(id=999),
                    text="🛡 快速安全验证（约 2 秒）\n点「立即验证」，完成后点「✅ 已验证，继续」：",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="🛡 立即验证 (2 秒)", callback_data=None, url=None, web_app=SimpleNamespace(url="https://verify.example.com/auto"))],
                            [SimpleNamespace(text="✅ 已验证，继续", callback_data="confirm_ok", url=None, web_app=None)],
                            [SimpleNamespace(text="🏠 主菜单", callback_data="main_menu", url=None, web_app=None)],
                        ],
                        keyboard=None,
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=61,
                    from_user=SimpleNamespace(id=999),
                    text="验证通过，请点击下方签到：",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="📅 每日签到", callback_data="do_checkin", url=None, web_app=None)],
                        ],
                        keyboard=None,
                    ),
                )

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            state["callbacks"].append(str(callback_data))
            if callback_data == "confirm_ok":
                state["verified"] = True
                return SimpleNamespace(message="已通过验证")
            return SimpleNamespace(message="签到成功 +10 积分")

    bot_client = _ZeroConfigBotClient('<div class="cf-turnstile" data-sitekey="0xZERO"></div>')
    svc = WorkflowService(client_factory=lambda _acc: bot_client)

    # A) Blank open_webapp auto-matches verify Mini App + auto-clicks "✅ 已验证，继续"
    ctx_a = {"current_chat_id": 999, "trigger_vars": {}}
    await svc._execute_step(
        bot_client,
        {"type": "open_webapp", "captcha_auto_solve": True, "optional": True, "wait_timeout": 1},
        ctx_a,
        lambda _m: None,
    )
    assert state["callbacks"] == ["confirm_ok"]
    assert state["verified"] is True

    # B) Even WITHOUT an open_webapp node, plain click_button("签到") transparently passes
    #    the Mini App verification gate -> clicks "✅ 已验证，继续" -> clicks "📅 每日签到"!
    state["verified"] = False
    state["callbacks"].clear()
    ctx_b = {"current_chat_id": 999, "trigger_vars": {}}
    logs_b: list[str] = []
    await svc._execute_step(
        bot_client,
        {"type": "click_button", "button_text": "签到", "wait_timeout": 3, "optional": False},
        ctx_b,
        logs_b.append,
    )
    assert state["callbacks"] == ["confirm_ok", "do_checkin"]
    assert any("检测到前置安全验证小程序" in line for line in logs_b)


@pytest.mark.asyncio
async def test_send_message_and_check_result_transparent_verify_gate_pass(monkeypatch):
    from backend.services.workflow_modules import webapp_browser

    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "captcha_provider": "yescaptcha",
                "captcha_api_key": "yc-1",
            }
        ),
    )

    async def fake_auto_ok(signed_url, **kwargs):
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-msg-gate",
            "cookies": "",
            "cf_clearance": "",
            "user_agent": "UA",
            "page_text": "验证成功",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto_ok)

    state = {"verified": False, "sent": [], "callbacks": []}

    class _SendAndCheckGateClient(_MiniAppClient):
        async def send_message(self, chat_id, text):
            state["sent"].append(text)
            return SimpleNamespace(id=100, text=text)

        async def get_chat_history(self, chat_id, limit=10):
            if not state["verified"]:
                yield SimpleNamespace(
                    id=101,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="🛡 请先完成安全验证后才能签到",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(
                                    text="🛡 立即验证 (2 秒)",
                                    callback_data=None,
                                    url=None,
                                    web_app=SimpleNamespace(url="https://verify.example.com/gate"),
                                )
                            ],
                            [
                                SimpleNamespace(
                                    text="✅ 已验证，继续",
                                    callback_data="gate_confirm",
                                    url=None,
                                    web_app=None,
                                )
                            ],
                        ],
                        keyboard=None,
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=102,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="🎉 签到成功！获得 25 积分",
                    reply_markup=None,
                )

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            state["callbacks"].append(str(callback_data))
            if callback_data == "gate_confirm":
                state["verified"] = True
            return SimpleNamespace(message="已验证")

    client = _SendAndCheckGateClient('<div class="cf-turnstile" data-sitekey="0xG"></div>')
    svc = WorkflowService(client_factory=lambda _acc: client)

    # Case 1: send_message auto-passes verify gate when wait_reply_seconds > 0
    ctx1 = {"current_chat_id": 999, "trigger_vars": {}}
    logs1: list[str] = []
    await svc._execute_step(
        client,
        {"type": "send_message", "text": "/checkin", "wait_reply_seconds": 0.1},
        ctx1,
        logs1.append,
    )
    assert state["sent"] == ["/checkin"]
    assert state["callbacks"] == ["gate_confirm"]
    assert "签到成功" in ctx1["trigger_vars"].get("last_reply", "")

    # Case 2: check_result also auto-passes verify gate when reply starts as verify prompt
    state["verified"] = False
    state["callbacks"].clear()
    ctx2 = {"current_chat_id": 999, "trigger_vars": {}}
    logs2: list[str] = []
    await svc._execute_step(
        client,
        {
            "type": "check_result",
            "success_keywords": "签到成功",
            "failure_keywords": "失败",
            "extract_regex": r"(\d+)\s*积分",
            "wait_timeout": 2,
        },
        ctx2,
        logs2.append,
    )
    assert state["callbacks"] == ["gate_confirm"]
    assert ctx2["trigger_vars"].get("extracted") == "25"


@pytest.mark.asyncio
async def test_inspect_target_messages_send_start_auto_generates_steps(monkeypatch):
    from backend.services import workflows as wf_mod

    monkeypatch.setattr(wf_mod.asyncio, "sleep", lambda _s: _noop_coro())

    sent_starts: list[str] = []

    class _ProbeClient:
        def __init__(self, scenario: str):
            self.scenario = scenario

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get_chat(self, peer):
            return SimpleNamespace(id=777, title="Ppure Store Bot", username="Ppurestorebot")

        async def send_message(self, chat_id, text):
            sent_starts.append(text)
            return SimpleNamespace(id=1, text=text)

        async def get_chat_history(self, chat_id, limit=10):
            if self.scenario == "webapp_gate":
                yield SimpleNamespace(
                    id=201,
                    from_user=SimpleNamespace(id=777, is_self=False),
                    text="🛡 快速安全验证\n请先加入频道 https://t.me/my_demo_channel",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(
                                    text="🛡 立即验证 (2 秒)",
                                    web_app=SimpleNamespace(url="https://verify.example.com/v"),
                                )
                            ],
                            [SimpleNamespace(text="✅ 已验证，继续", callback_data="ok")],
                        ],
                        keyboard=None,
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=202,
                    from_user=SimpleNamespace(id=777, is_self=False),
                    text="欢迎使用签到机器人，请点击下方按钮：",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="📅 每日签到", callback_data="sign")],
                            [SimpleNamespace(text="👤 个人信息", callback_data="me")],
                        ],
                        keyboard=None,
                    ),
                )

    svc_gate = WorkflowService(client_factory=lambda _acc: _ProbeClient("webapp_gate"))
    res_gate = await svc_gate.inspect_target_messages(
        account_name="acc1",
        target="@Ppurestorebot",
        limit=5,
        send_start=True,
    )
    assert sent_starts == ["/start"]
    assert res_gate["webapp_buttons"] == ["🛡 立即验证 (2 秒)"]
    step_types_gate = [s["type"] for s in res_gate["suggested_steps"]]
    assert step_types_gate == ["open_webapp", "auto_join_required", "click_button", "check_result"]
    assert res_gate["suggested_auto_start"] is True
    assert "小程序验证按钮" in res_gate["suggested_summary"]

    svc_btn = WorkflowService(client_factory=lambda _acc: _ProbeClient("button_bot"))
    res_btn = await svc_btn.inspect_target_messages(
        account_name="acc1",
        target="@SignDemoBot",
        limit=5,
        send_start=True,
    )
    assert res_btn["webapp_buttons"] == []
    step_types_btn = [s["type"] for s in res_btn["suggested_steps"]]
    assert step_types_btn == ["click_button", "check_result"]
    assert res_btn["suggested_steps"][0]["button_text"] == "📅 每日签到"


async def _noop_coro():
    return None


@pytest.mark.asyncio
async def test_detect_telegram_bot_chat_id_endpoint(monkeypatch, tmp_path):
    import httpx
    from backend.api.routes import config as config_route
    from backend.services.config import get_config_service

    monkeypatch.setenv("APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        config_route,
        "get_config_service",
        lambda: SimpleNamespace(get_global_settings=lambda: {"global_proxy": ""}),
    )

    payload_holder = {
        "response": {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "chat": {"id": 111222, "type": "private", "first_name": "Alice"},
                        "text": "/start",
                    },
                },
                {
                    "update_id": 2,
                    "message": {
                        "chat": {"id": -100999888, "type": "supergroup", "title": "Alerts Group"},
                        "message_thread_id": 42,
                        "text": "hello",
                    },
                },
            ],
        }
    }

    class _FakeAsyncClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            return SimpleNamespace(json=lambda: payload_holder["response"])

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    res = await config_route.detect_telegram_bot_chat_id(
        request=config_route.DetectBotChatIdRequest(telegram_bot_token="123456:FAKE_TOKEN_0123456789ABCDEFGH"),
        current_user=None,
    )
    assert res.ok is True
    assert res.chat_id == "-100999888"
    assert res.message_thread_id == 42
    assert res.chat_title == "Alerts Group"
    assert len(res.chats) == 2

    # Empty updates returns actionable Chinese hint
    payload_holder["response"] = {"ok": True, "result": []}
    res_empty = await config_route.detect_telegram_bot_chat_id(
        request=config_route.DetectBotChatIdRequest(telegram_bot_token="123456:FAKE_TOKEN_0123456789ABCDEFGH"),
        current_user=None,
    )
    assert res_empty.ok is False
    assert "/start" in res_empty.message


@pytest.mark.asyncio
async def test_smart_checkin_full_adaptive_loop(monkeypatch):
    """One single zero-config smart_checkin node completes:
    /start -> Mini App CF gate -> Verified Continue -> Check-in button -> Math captcha -> Success & extract!
    """
    from backend.services.workflow_modules import executor as exec_mod
    from backend.services.workflow_modules import webapp_browser

    monkeypatch.setattr(exec_mod.asyncio, "sleep", lambda _s: _noop_coro())
    monkeypatch.setattr(
        "backend.services.config.get_config_service",
        lambda: SimpleNamespace(
            get_global_settings=lambda: {
                "captcha_provider": "yescaptcha",
                "captcha_api_key": "yc-smart",
            }
        ),
    )

    async def fake_auto_ok(signed_url, **kwargs):
        return {
            "ok": True,
            "reason": "CF Turnstile 已通过",
            "token": "tok-smart",
            "cookies": "",
            "cf_clearance": "",
            "user_agent": "UA",
            "page_text": "验证成功",
        }

    monkeypatch.setattr(webapp_browser, "auto_pass_webapp_captcha", fake_auto_ok)

    # stage 0: initial -> stage 1: webapp gate -> stage 2: menu -> stage 3: math captcha -> stage 4: success
    state = {"stage": 0, "sent": [], "callbacks": []}

    class _AdaptiveMultiStageBot(_MiniAppClient):
        async def send_message(self, chat_id, text):
            state["sent"].append(str(text))
            if str(text).startswith("/start") and state["stage"] == 0:
                state["stage"] = 1
            elif str(text).strip() == "15" and state["stage"] == 3:
                state["stage"] = 4
            return SimpleNamespace(id=300 + len(state["sent"]), text=str(text))

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            state["callbacks"].append(str(callback_data))
            if callback_data == "confirm_ok" and state["stage"] == 1:
                state["stage"] = 2
                return SimpleNamespace(message="已验证")
            if callback_data == "do_sign" and state["stage"] == 2:
                state["stage"] = 3
                return SimpleNamespace(message="请完成验证")
            return SimpleNamespace(message="ok")

        async def get_chat_history(self, chat_id, limit=10):
            if state["stage"] == 1:
                yield SimpleNamespace(
                    id=311,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="🛡 快速安全验证（约 2 秒）\n点「立即验证」，完成后点「✅ 已验证，继续」：",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [
                                SimpleNamespace(
                                    text="🛡 立即验证 (2 秒)",
                                    callback_data=None,
                                    url=None,
                                    web_app=SimpleNamespace(url="https://verify.example.com/smart"),
                                )
                            ],
                            [SimpleNamespace(text="✅ 已验证，继续", callback_data="confirm_ok", url=None, web_app=None)],
                        ],
                        keyboard=None,
                    ),
                )
            elif state["stage"] == 2:
                yield SimpleNamespace(
                    id=312,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="欢迎回来，请选择操作：",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="📅 每日签到", callback_data="do_sign", url=None, web_app=None)],
                            [SimpleNamespace(text="👤 我的资料", callback_data="me", url=None, web_app=None)],
                        ],
                        keyboard=None,
                    ),
                )
            elif state["stage"] == 3:
                yield SimpleNamespace(
                    id=313,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="人机验证：请回复算术结果 7 + 8 = ?",
                    reply_markup=None,
                )
            elif state["stage"] == 4:
                yield SimpleNamespace(
                    id=314,
                    from_user=SimpleNamespace(id=999, is_self=False),
                    text="🎉 签到成功！今日获得 30 积分",
                    reply_markup=None,
                )

    bot = _AdaptiveMultiStageBot('<div class="cf-turnstile" data-sitekey="0xSMART"></div>')
    svc = WorkflowService(client_factory=lambda _acc: bot)
    ctx = {"current_chat_id": 999, "current_bot_username": "SmartDemoBot", "trigger_vars": {}}
    logs: list[str] = []

    await svc._execute_step(bot, {"type": "smart_checkin"}, ctx, logs.append)

    assert state["stage"] == 4
    assert state["sent"][0] == "/start"
    assert "15" in state["sent"]
    assert state["callbacks"] == ["confirm_ok", "do_sign"]
    assert ctx["trigger_vars"].get("extracted") == "30"
    assert any("智能签到完成" in line for line in logs)


@pytest.mark.asyncio
async def test_click_button_auto_start_wakeup_and_zero_config_check_result(monkeypatch):
    from backend.services.workflow_modules import executor as exec_mod
    from backend.services.workflow_modules.dry_run import run_workflow_dry_run
    from backend.services.workflows import normalize_step

    monkeypatch.setattr(exec_mod.asyncio, "sleep", lambda _s: _noop_coro())

    # 1. normalize_step + dry_run for zero-config smart_checkin
    norm = normalize_step({"type": "smart_checkin"})
    assert norm["type"] == "smart_checkin"
    assert norm["auto_join"] is True
    assert norm["auto_verify"] is True
    dr = run_workflow_dry_run(
        workflow_id="wf_smart",
        wf={
            "id": "wf_smart",
            "name": "智能签到测试",
            "trigger_mode": "range",
            "target_bots": ["@DemoBot"],
            "steps": [norm],
            "edges": [{"id": "e1", "source": "trigger", "target": norm["id"]}],
        },
        resolved_accounts=["acc1"],
        targets=["@DemoBot"],
        has_ai_tools=False,
        render_template=lambda tpl, _v: tpl,
        match_monitor=lambda *_a, **_kw: None,
        sample_reply="签到成功！获得 18 积分",
    )
    assert dr["ok"] is True
    assert dr["final_vars"].get("extracted") == "18"

    # 2. click_button automatically sends /start when menu hasn't appeared yet
    state = {"started": False, "clicked": False}

    class _SleepyMenuClient:
        async def send_message(self, chat_id, text):
            if str(text).startswith("/start"):
                state["started"] = True
            return SimpleNamespace(id=400, text=str(text))

        async def get_chat_history(self, chat_id, limit=10):
            if not state["started"]:
                return
            if not state["clicked"]:
                yield SimpleNamespace(
                    id=401,
                    from_user=SimpleNamespace(id=888, is_self=False),
                    text="欢迎使用",
                    reply_markup=SimpleNamespace(
                        inline_keyboard=[
                            [SimpleNamespace(text="📅 每日签到", callback_data="sign_now", url=None, web_app=None)]
                        ],
                        keyboard=None,
                    ),
                )
            else:
                yield SimpleNamespace(
                    id=402,
                    from_user=SimpleNamespace(id=888, is_self=False),
                    text="签到成功，获得 12 金币",
                    reply_markup=None,
                )

        async def request_callback_answer(self, chat_id, message_id, callback_data):
            if callback_data == "sign_now":
                state["clicked"] = True
            return SimpleNamespace(message="签到成功")

    sleepy = _SleepyMenuClient()
    svc = WorkflowService(client_factory=lambda _acc: sleepy)
    ctx = {"current_chat_id": 888, "current_bot_username": "SleepyBot", "trigger_vars": {}}
    logs: list[str] = []

    await svc._execute_step(
        sleepy,
        {"type": "click_button", "button_text": "签到", "wait_timeout": 3, "optional": False},
        ctx,
        logs.append,
    )
    assert state["started"] is True
    assert state["clicked"] is True
    assert any("自动发送 /start 唤醒" in line for line in logs)

    # 3. Zero-config check_result (blank keywords) succeeds via built-in check-in defaults
    await svc._execute_step(
        sleepy,
        {"type": "check_result", "success_keywords": "", "failure_keywords": "", "wait_timeout": 2},
        ctx,
        logs.append,
    )
