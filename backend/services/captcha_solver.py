"""Async client for third-party CAPTCHA platforms.

Supported providers:
- CapSolver (https://api.capsolver.com)
- 2Captcha (https://api.2captcha.com)
- CapMonster Cloud (https://api.capmonster.cloud)
- Captcha.run (https://api.captcha-run.com)
- YesCaptcha (https://api.yescaptcha.com)

Used by the Mini App auto-solver to obtain Cloudflare Turnstile / reCAPTCHA v2 /
hCaptcha tokens or Cloudflare managed-challenge clearance cookies for any target domain.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from backend.core.logging_utils import redact_sensitive_text
from backend.utils.url_safety import is_safe_outbound_url, is_safe_outbound_url_async

SUPPORTED_PROVIDERS = ("capsolver", "2captcha", "capmonster", "captcharun", "yescaptcha")
CHALLENGE_COOKIE_PROVIDERS = ("capsolver", "capmonster", "captcharun", "yescaptcha")

_PROVIDER_BASES = {
    "capsolver": "https://api.capsolver.com",
    "2captcha": "https://api.2captcha.com",
    "capmonster": "https://api.capmonster.cloud",
    "captcharun": "https://api.captcha-run.com",
    "yescaptcha": "https://api.yescaptcha.com",
}


class CaptchaSolveError(RuntimeError):
    """Raised when the CAPTCHA provider rejects or fails a task."""


def normalize_provider(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if raw in ("2captcha", "twocaptcha", "2captcha.com"):
        return "2captcha"
    if raw in ("capsolver", "cap", "capsolver.com"):
        return "capsolver"
    if raw in ("capmonster", "capmonster.cloud", "capmonster_cloud", "capmonstercloud"):
        return "capmonster"
    if raw in ("captcharun", "captcha.run", "captcha-run", "captcha-run.com", "captcha_run"):
        return "captcharun"
    if raw in ("yescaptcha", "yescaptcha.com", "yes"):
        return "yescaptcha"
    return ""


def normalize_base_url(value: Any) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    if not is_safe_outbound_url(raw):
        raise CaptchaSolveError("打码平台自定义 API 地址不安全或格式无效")
    return raw


async def normalize_base_url_async(value: Any) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    if not await is_safe_outbound_url_async(raw):
        raise CaptchaSolveError("打码平台自定义 API 地址不安全或格式无效")
    return raw


def _resolve_base_url(provider: str, base_url: str = "") -> str:
    custom = normalize_base_url(base_url)
    if custom:
        return custom
    return _PROVIDER_BASES[provider]


async def _resolve_base_url_async(provider: str, base_url: str = "") -> str:
    custom = await normalize_base_url_async(base_url)
    if custom:
        return custom
    return _PROVIDER_BASES[provider]


def resolve_captcha_config(settings: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Resolve provider / api key / proxy / base_url from global settings with env fallbacks.

    If captcha_proxy is not explicitly configured, automatically reuses global_proxy so
    users do not have to configure their proxy in two separate places.
    """
    src = settings or {}
    provider = normalize_provider(src.get("captcha_provider") or os.getenv("CAPTCHA_PROVIDER"))
    api_key = str(src.get("captcha_api_key") or os.getenv("CAPTCHA_API_KEY") or "").strip()
    proxy = str(
        src.get("captcha_proxy")
        or os.getenv("CAPTCHA_PROXY")
        or src.get("global_proxy")
        or ""
    ).strip()
    base_url = str(src.get("captcha_base_url") or os.getenv("CAPTCHA_BASE_URL") or "").strip().rstrip("/")
    if not provider:
        provider = ""
    if provider and not api_key:
        api_key = ""
    return {
        "provider": provider,
        "api_key": api_key,
        "proxy": proxy,
        "base_url": base_url,
    }


def _extract_error_message(data: Any, default: str) -> str:
    if isinstance(data, dict):
        for key in ("errorDescription", "reason", "message", "errorCode", "error"):
            val = data.get(key)
            if isinstance(val, list):
                joined = "; ".join(str(x).strip() for x in val if str(x).strip())
                if joined:
                    return joined
            elif val is not None and str(val).strip():
                return str(val).strip()
    return default


def _parse_json_response(resp: httpx.Response) -> Dict[str, Any]:
    data: Any = None
    try:
        data = resp.json()
    except Exception:
        data = None
    if resp.status_code >= 400:
        if isinstance(data, dict):
            raise CaptchaSolveError(
                _extract_error_message(data, f"打码平台返回错误 HTTP {resp.status_code}")
            )
        preview = redact_sensitive_text((getattr(resp, "text", "") or "").strip()[:160])
        suffix = f": {preview}" if preview else ""
        raise CaptchaSolveError(f"打码平台返回错误 HTTP {resp.status_code}{suffix}")
    if not isinstance(data, dict):
        raise CaptchaSolveError("打码平台返回了无法解析的响应")
    return data


_MAX_RESPONSE_BYTES = 256 * 1024
_CAPTCHA_RETRY_DELAYS = (0.5, 1.5)
_RETRYABLE_CAPTCHA_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})
_http_client: Optional[httpx.AsyncClient] = None
_http_client_loop: Optional[asyncio.AbstractEventLoop] = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client, _http_client_loop
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    if _http_client_loop is not None and (
        _http_client_loop.is_closed()
        or (current_loop is not None and _http_client_loop is not current_loop)
    ):
        _http_client = None
        _http_client_loop = None
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            limits=httpx.Limits(
                max_keepalive_connections=10,
                max_connections=20,
                keepalive_expiry=30.0,
            ),
            follow_redirects=False,
        )
        _http_client_loop = current_loop
    return _http_client


async def close_http_client() -> None:
    global _http_client, _http_client_loop
    client = _http_client
    _http_client = None
    _http_client_loop = None
    if client is not None and not client.is_closed:
        await client.aclose()


def _parse_json_bytes(
    status_code: int, raw_body: bytes, response: Optional[httpx.Response] = None
) -> Dict[str, Any]:
    del response
    data: Any = None
    if raw_body:
        try:
            data = json.loads(raw_body.decode("utf-8", errors="replace"))
        except Exception:
            data = None
    if status_code >= 400:
        if isinstance(data, dict):
            raise CaptchaSolveError(
                _extract_error_message(data, f"打码平台返回错误 HTTP {status_code}")
            )
        preview = redact_sensitive_text(
            raw_body[:200].decode("utf-8", errors="replace").strip()
        )
        suffix = f": {preview}" if preview else ""
        raise CaptchaSolveError(f"打码平台返回错误 HTTP {status_code}{suffix}")
    if not isinstance(data, dict):
        raise CaptchaSolveError("打码平台返回了无法解析的响应")
    return data


async def _request_json(
    method: str,
    url: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if not await is_safe_outbound_url_async(url):
        raise CaptchaSolveError("打码平台 API 地址不安全，已拦截请求")
    budget = max(1.0, float(timeout))
    deadline = time.monotonic() + budget
    attempts = 1 + len(_CAPTCHA_RETRY_DELAYS)

    for attempt in range(attempts):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            raise CaptchaSolveError("打码平台请求超时")
        client = _get_http_client()
        req_kwargs: Dict[str, Any] = {"timeout": min(budget, max(1.0, remaining))}
        if headers:
            req_kwargs["headers"] = headers
        if payload is not None:
            req_kwargs["json"] = payload
        try:
            async with client.stream(method, url, **req_kwargs) as resp:
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > _MAX_RESPONSE_BYTES:
                        raise CaptchaSolveError("打码平台返回响应体过大，已中止读取")
                    chunks.append(chunk)
                raw_body = b"".join(chunks)
                if (
                    int(resp.status_code) in _RETRYABLE_CAPTCHA_HTTP_STATUS
                    and attempt < attempts - 1
                ):
                    sleep_for = min(_CAPTCHA_RETRY_DELAYS[attempt], max(0.0, deadline - time.monotonic() - 0.2))
                    if sleep_for > 0:
                        await asyncio.sleep(sleep_for)
                        continue
                return _parse_json_bytes(resp.status_code, raw_body, resp)
        except CaptchaSolveError:
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if attempt < attempts - 1:
                sleep_for = min(_CAPTCHA_RETRY_DELAYS[attempt], max(0.0, deadline - time.monotonic() - 0.2))
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)
                    continue
            raise CaptchaSolveError(
                f"打码平台网络请求失败: {redact_sensitive_text(str(exc) or type(exc).__name__)}"
            ) from exc
        except httpx.HTTPError as exc:
            raise CaptchaSolveError(
                f"打码平台 HTTP 请求异常: {redact_sensitive_text(str(exc) or type(exc).__name__)}"
            ) from exc
    raise CaptchaSolveError("打码平台请求失败")


async def _post_json(
    url: str,
    payload: Dict[str, Any],
    *,
    timeout: float,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    return await _request_json("POST", url, payload=payload, timeout=timeout, headers=headers)


async def _get_json(
    url: str,
    *,
    timeout: float,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    return await _request_json("GET", url, timeout=timeout, headers=headers)


def _parse_proxy_parts(proxy: str) -> Tuple[str, str, int, str, str]:
    raw = str(proxy or "").strip()
    if not raw:
        return ("", "", 0, "", "")
    try:
        p = urlparse(raw if "://" in raw else f"http://{raw}")
    except Exception:
        return ("", "", 0, "", "")
    host = (p.hostname or "").strip()
    if not host:
        return ("", "", 0, "", "")
    scheme = (p.scheme or "http").strip().lower()
    if scheme == "socks5h":
        scheme = "socks5"
    elif scheme == "https":
        scheme = "http"
    elif scheme not in ("http", "socks4", "socks5"):
        scheme = "http"
    port = p.port or (1080 if scheme.startswith("socks") else 8080)
    username = p.username or ""
    password = p.password or ""
    return (scheme, host, int(port), username, password)


def _format_capsolver_proxy(proxy: str) -> str:
    raw = str(proxy or "").strip()
    if not raw:
        return ""
    _scheme, host, port, username, password = _parse_proxy_parts(raw)
    if not host:
        return raw
    if username:
        return f"{host}:{port}:{username}:{password}"
    return f"{host}:{port}"


def _format_yescaptcha_proxy(proxy: str) -> str:
    raw = str(proxy or "").strip()
    if not raw:
        return ""
    scheme, host, port, username, password = _parse_proxy_parts(raw)
    if not host:
        return raw
    if username and scheme == "http":
        return f"{scheme}://{username}:{password}@{host}:{port}"
    return f"{scheme}://{host}:{port}"


async def check_balance(
    provider: str,
    api_key: str,
    *,
    base_url: str = "",
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Verify API credentials and query remaining account balance/points."""
    norm = normalize_provider(provider)
    if norm not in SUPPORTED_PROVIDERS:
        raise CaptchaSolveError(f"不支持的打码平台: {provider or '空'}")
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise CaptchaSolveError("未配置打码平台 API Key / Token")

    base = await _resolve_base_url_async(norm, base_url)
    if norm == "captcharun":
        data = await _get_json(
            f"{base}/v2/users/self/wallet",
            timeout=timeout,
            headers={"Authorization": f"Bearer {clean_key}"},
        )
        if data.get("errorId") or (
            isinstance(data.get("statusCode"), int) and data["statusCode"] >= 400
        ):
            raise CaptchaSolveError(_extract_error_message(data, "Captcha.run 鉴权或查询余额失败"))
        raw_bal = data.get("balance")
        if raw_bal is None:
            raise CaptchaSolveError("Captcha.run 未返回余额字段")
        try:
            bal = round(float(raw_bal), 4)
        except (TypeError, ValueError):
            raise CaptchaSolveError(f"无法解析 Captcha.run 余额: {raw_bal}")
        return {
            "provider": norm,
            "base_url": base,
            "balance": bal,
            "unit": "balance",
            "message": f"连接成功！Captcha.run 当前余额: {bal}",
        }

    data = await _post_json(
        f"{base}/getBalance",
        {"clientKey": clean_key},
        timeout=timeout,
    )
    if data.get("errorId"):
        raise CaptchaSolveError(_extract_error_message(data, "打码平台鉴权或查询余额失败"))
    raw_bal = data.get("balance")
    if raw_bal is None:
        raise CaptchaSolveError("打码平台未返回 balance 字段")
    try:
        bal = round(float(raw_bal), 4)
    except (TypeError, ValueError):
        raise CaptchaSolveError(f"无法解析打码平台余额: {raw_bal}")
    unit = "points" if norm == "yescaptcha" else "USD"
    unit_label = "积分" if unit == "points" else "USD"
    return {
        "provider": norm,
        "base_url": base,
        "balance": bal,
        "unit": unit,
        "message": f"连接成功！当前余额: {bal} {unit_label}",
    }


async def _run_task(
    provider: str,
    api_key: str,
    task: Dict[str, Any],
    *,
    base_url: str = "",
    timeout: float,
    poll_interval: float,
) -> Dict[str, Any]:
    base = await _resolve_base_url_async(provider, base_url)
    create = await _post_json(
        f"{base}/createTask",
        {"clientKey": api_key, "task": task},
        timeout=min(20.0, max(5.0, timeout)),
    )
    if create.get("errorId"):
        raise CaptchaSolveError(
            _extract_error_message(create, "打码平台创建任务失败")
        )
    raw_task_id = create.get("taskId")
    if isinstance(raw_task_id, bool) or raw_task_id is None:
        task_id: Any = ""
    elif isinstance(raw_task_id, int):
        task_id = raw_task_id
    else:
        task_id = str(raw_task_id).strip()
    if task_id == "":
        raise CaptchaSolveError("打码平台未返回 taskId")

    deadline = time.monotonic() + max(5.0, float(timeout))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(max(0.2, float(poll_interval)), remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        res = await _post_json(
            f"{base}/getTaskResult",
            {"clientKey": api_key, "taskId": task_id},
            timeout=min(15.0, max(1.0, remaining)),
        )
        status = str(res.get("status") or "").strip().lower()
        if status == "ready":
            solution = res.get("solution") or {}
            if not isinstance(solution, dict):
                raise CaptchaSolveError("打码平台返回的 solution 格式无效")
            return solution
        if res.get("errorId") or status == "failed":
            raise CaptchaSolveError(
                _extract_error_message(res, "打码平台任务失败")
            )
    raise CaptchaSolveError(f"打码平台在 {int(timeout)} 秒内未返回结果")


async def _run_captcharun_task(
    api_key: str,
    payload: Dict[str, Any],
    *,
    base_url: str = "",
    timeout: float,
    poll_interval: float,
) -> Dict[str, Any]:
    """Run a Captcha.run /v2/tasks job using Bearer token authentication."""
    base = await _resolve_base_url_async("captcharun", base_url)
    headers = {"Authorization": f"Bearer {api_key}"}
    create = await _post_json(
        f"{base}/v2/tasks",
        payload,
        timeout=min(20.0, max(5.0, timeout)),
        headers=headers,
    )
    if create.get("errorId") or (
        isinstance(create.get("statusCode"), int) and create["statusCode"] >= 400
    ):
        raise CaptchaSolveError(_extract_error_message(create, "Captcha.run 创建任务失败"))

    # Handle synchronous response if returned directly
    direct = create.get("response") or create.get("result") or create.get("solution")
    if isinstance(direct, dict) and (
        direct.get("token") or direct.get("gRecaptchaResponse") or direct.get("cookies")
    ):
        return direct

    task_id = str(create.get("taskId") or create.get("id") or "").strip()
    if not task_id:
        raise CaptchaSolveError(
            _extract_error_message(create, "Captcha.run 未返回 taskId")
        )

    encoded_task_id = quote(task_id, safe="")
    deadline = time.monotonic() + max(5.0, float(timeout))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(max(0.2, float(poll_interval)), remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        res = await _get_json(
            f"{base}/v2/tasks/{encoded_task_id}",
            timeout=min(15.0, max(1.0, remaining)),
            headers=headers,
        )
        status = str(res.get("status") or "").strip().lower()
        if status in ("success", "ready"):
            solution = res.get("response") or res.get("solution") or res.get("result") or {}
            if not isinstance(solution, dict):
                raise CaptchaSolveError("Captcha.run 返回的 response 格式无效")
            return solution
        if status in ("fail", "failed", "error") or res.get("errorId"):
            raise CaptchaSolveError(
                _extract_error_message(res, "Captcha.run 任务失败")
            )
    raise CaptchaSolveError(f"打码平台在 {int(timeout)} 秒内未返回结果")


async def solve_turnstile(
    provider: str,
    api_key: str,
    *,
    website_url: str,
    website_key: str,
    action: str = "",
    cdata: str = "",
    pagedata: str = "",
    user_agent: str = "",
    base_url: str = "",
    timeout: float = 60.0,
    poll_interval: float = 1.5,
) -> Dict[str, str]:
    """Solve a Cloudflare Turnstile widget token (works for standalone and challenge pages)."""
    provider = normalize_provider(provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise CaptchaSolveError(f"不支持的打码平台: {provider or '空'}")
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise CaptchaSolveError("未配置打码平台 API Key")
    if not str(website_key or "").strip():
        raise CaptchaSolveError("未解析到 Turnstile sitekey")
    if not str(website_url or "").strip():
        raise CaptchaSolveError("缺少小程序页面 URL")

    if provider == "captcharun":
        payload: Dict[str, Any] = {
            "captchaType": "Turnstile",
            "siteKey": website_key,
            "siteReferer": website_url,
        }
        extra_data: Dict[str, str] = {}
        if action:
            extra_data["action"] = action
        if cdata:
            extra_data["cData"] = cdata
        if pagedata:
            extra_data["chlPageData"] = pagedata
        if user_agent:
            extra_data["userAgent"] = user_agent
        if extra_data:
            payload["data"] = extra_data
        solution = await _run_captcharun_task(
            clean_key,
            payload,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    else:
        if provider == "capsolver":
            task: Dict[str, Any] = {
                "type": "AntiTurnstileTaskProxyLess",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            metadata: Dict[str, str] = {}
            if action:
                metadata["action"] = action
            if cdata:
                metadata["cdata"] = cdata
            if metadata:
                task["metadata"] = metadata
        elif provider == "capmonster":
            task = {
                "type": "TurnstileTask",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            if pagedata:
                task["cloudflareTaskType"] = "token"
                task["pageData"] = pagedata
                task["pageAction"] = action or "managed"
            elif action:
                task["pageAction"] = action
            if cdata:
                task["data"] = cdata
            if user_agent:
                task["userAgent"] = user_agent
        elif provider == "yescaptcha":
            task = {
                "type": "TurnstileTaskProxyless",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            if action:
                task["pageAction"] = action
            if cdata:
                task["data"] = cdata
            if pagedata:
                task["pagedata"] = pagedata
        else:
            # 2captcha
            task = {
                "type": "TurnstileTaskProxyless",
                "websiteURL": website_url,
                "websiteKey": website_key,
            }
            if action:
                task["action"] = action
            if cdata:
                task["data"] = cdata
            if pagedata:
                task["pagedata"] = pagedata

        solution = await _run_task(
            provider,
            clean_key,
            task,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )

    token = str(solution.get("token") or "").strip()
    if not token:
        raise CaptchaSolveError("打码平台返回结果中缺少 token")
    return {
        "token": token,
        "user_agent": str(solution.get("userAgent") or solution.get("ua") or "").strip(),
    }


async def solve_recaptcha_v2(
    provider: str,
    api_key: str,
    *,
    website_url: str,
    website_key: str,
    is_invisible: bool = False,
    base_url: str = "",
    timeout: float = 90.0,
    poll_interval: float = 2.0,
) -> Dict[str, str]:
    """Solve a Google reCAPTCHA v2 widget token across all supported providers."""
    provider = normalize_provider(provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise CaptchaSolveError(f"不支持的打码平台: {provider or '空'}")
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise CaptchaSolveError("未配置打码平台 API Key")
    if not str(website_key or "").strip():
        raise CaptchaSolveError("未解析到 reCAPTCHA sitekey")
    if not str(website_url or "").strip():
        raise CaptchaSolveError("缺少小程序页面 URL")

    if provider == "captcharun":
        payload: Dict[str, Any] = {
            "captchaType": "ReCaptchaV2",
            "siteKey": website_key,
            "siteReferer": website_url,
            "isInvisible": bool(is_invisible),
        }
        solution = await _run_captcharun_task(
            clean_key,
            payload,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    else:
        type_map = {
            "capsolver": "ReCaptchaV2TaskProxyLess",
            "2captcha": "RecaptchaV2TaskProxyless",
            "capmonster": "RecaptchaV2TaskProxyless",
            "yescaptcha": "NoCaptchaTaskProxyless",
        }
        task: Dict[str, Any] = {
            "type": type_map[provider],
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
        if is_invisible:
            task["isInvisible"] = True
        solution = await _run_task(
            provider,
            clean_key,
            task,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )

    token = str(solution.get("gRecaptchaResponse") or solution.get("token") or "").strip()
    if not token:
        raise CaptchaSolveError("打码平台返回结果中缺少 gRecaptchaResponse")
    return {
        "token": token,
        "user_agent": str(solution.get("userAgent") or solution.get("ua") or "").strip(),
    }


async def solve_hcaptcha(
    provider: str,
    api_key: str,
    *,
    website_url: str,
    website_key: str,
    is_invisible: bool = False,
    rqdata: str = "",
    user_agent: str = "",
    base_url: str = "",
    timeout: float = 90.0,
    poll_interval: float = 2.0,
) -> Dict[str, str]:
    """Solve an hCaptcha widget token across all supported providers."""
    provider = normalize_provider(provider)
    if provider not in SUPPORTED_PROVIDERS:
        raise CaptchaSolveError(f"不支持的打码平台: {provider or '空'}")
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise CaptchaSolveError("未配置打码平台 API Key")
    if not str(website_key or "").strip():
        raise CaptchaSolveError("未解析到 hCaptcha sitekey")
    if not str(website_url or "").strip():
        raise CaptchaSolveError("缺少小程序页面 URL")

    if provider == "captcharun":
        payload: Dict[str, Any] = {
            "captchaType": "HCaptcha",
            "siteKey": website_key,
            "siteReferer": website_url,
            "isInvisible": bool(is_invisible),
        }
        if rqdata:
            payload["data"] = rqdata
        if user_agent:
            payload["userAgent"] = user_agent
        solution = await _run_captcharun_task(
            clean_key,
            payload,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    else:
        type_map = {
            "capsolver": "HCaptchaTaskProxyLess",
            "2captcha": "HCaptchaTaskProxyless",
            "capmonster": "HCaptchaTaskProxyless",
            "yescaptcha": "HCaptchaTaskProxyless",
        }
        task: Dict[str, Any] = {
            "type": type_map[provider],
            "websiteURL": website_url,
            "websiteKey": website_key,
        }
        if is_invisible:
            task["isInvisible"] = True
        if rqdata:
            if provider == "yescaptcha":
                task["rqdata"] = rqdata
            else:
                task["enterprisePayload"] = {"rqdata": rqdata}
        if user_agent and provider != "capsolver":
            task["userAgent"] = user_agent
        solution = await _run_task(
            provider,
            clean_key,
            task,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )

    token = str(solution.get("gRecaptchaResponse") or solution.get("token") or "").strip()
    if not token:
        raise CaptchaSolveError("打码平台返回结果中缺少 hCaptcha token")
    return {
        "token": token,
        "user_agent": str(solution.get("userAgent") or solution.get("ua") or "").strip(),
    }


async def solve_cloudflare_challenge(
    provider: str,
    api_key: str,
    *,
    website_url: str,
    proxy: str,
    website_key: str = "",
    user_agent: str = "",
    html: str = "",
    base_url: str = "",
    timeout: float = 90.0,
    poll_interval: float = 2.0,
) -> Dict[str, Any]:
    """Solve a Cloudflare managed challenge ("Just a moment...") and return cookies."""
    provider = normalize_provider(provider)
    if provider not in CHALLENGE_COOKIE_PROVIDERS:
        raise CaptchaSolveError(
            "当前打码平台不支持 Cloudflare 托管挑战 Cookie 模式（支持 CapSolver / CapMonster / Captcha.run / YesCaptcha）"
        )
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise CaptchaSolveError("未配置打码平台 API Key")
    if not str(proxy or "").strip():
        raise CaptchaSolveError("托管挑战需要配置代理（浏览器与打码平台需同出口 IP）")

    if provider == "captcharun":
        _scheme, host, port, username, password = _parse_proxy_parts(proxy)
        if not host or not port:
            raise CaptchaSolveError("代理格式无效，无法解析主机与端口")
        payload: Dict[str, Any] = {
            "captchaType": "CloudFlare5s",
            "siteReferer": website_url,
            "host": host,
            "port": port,
            "login": username,
            "password": password,
        }
        solution = await _run_captcharun_task(
            clean_key,
            payload,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )
    else:
        if provider == "capsolver":
            task: Dict[str, Any] = {
                "type": "AntiCloudflareTask",
                "websiteURL": website_url,
                "proxy": _format_capsolver_proxy(proxy),
            }
            if user_agent:
                task["userAgent"] = user_agent
            if html:
                task["html"] = str(html)[:60000]
        elif provider == "capmonster":
            if not str(website_key or "").strip():
                raise CaptchaSolveError("CapMonster 托管挑战需要页面 Turnstile sitekey")
            if not str(html or "").strip():
                raise CaptchaSolveError("CapMonster 托管挑战缺少挑战页 HTML")
            scheme, host, port, username, password = _parse_proxy_parts(proxy)
            if not host or not port:
                raise CaptchaSolveError("代理格式无效，无法解析主机与端口")
            task = {
                "type": "TurnstileTask",
                "websiteURL": website_url,
                "websiteKey": str(website_key).strip(),
                "cloudflareTaskType": "cf_clearance",
                "htmlPageBase64": base64.b64encode(str(html).encode("utf-8")).decode("ascii"),
                "proxyType": scheme,
                "proxyAddress": host,
                "proxyPort": port,
            }
            if username:
                task["proxyLogin"] = username
            if password:
                task["proxyPassword"] = password
            if user_agent:
                task["userAgent"] = user_agent
        else:
            # yescaptcha CloudFlareTaskS2
            task = {
                "type": "CloudFlareTaskS2",
                "websiteURL": website_url,
                "proxy": _format_yescaptcha_proxy(proxy),
                "waitLoad": True,
                "requiredCookies": ["cf_clearance"],
            }
            if user_agent:
                task["userAgent"] = user_agent

        solution = await _run_task(
            provider,
            clean_key,
            task,
            base_url=base_url,
            timeout=timeout,
            poll_interval=poll_interval,
        )

    raw_cookies = solution.get("cookies") or {}
    cookies: Dict[str, str] = {}
    if isinstance(raw_cookies, dict):
        cookies = {str(k): str(v) for k, v in raw_cookies.items() if k and v is not None}
    cf_clearance = str(solution.get("cf_clearance") or "").strip()
    if cf_clearance and "cf_clearance" not in cookies:
        cookies["cf_clearance"] = cf_clearance
    return {
        "cookies": cookies,
        "token": str(solution.get("token") or "").strip(),
        "user_agent": str(solution.get("userAgent") or solution.get("ua") or "").strip(),
    }


async def solve_image_to_text(
    *,
    provider: str,
    api_key: str,
    image_bytes: bytes,
    base_url: str = "",
    timeout: float = 45.0,
    poll_interval: float = 2.0,
) -> str:
    """Solve an image CAPTCHA via third-party ImageToText API (all 5 providers)."""
    norm_provider = normalize_provider(provider)
    clean_key = str(api_key or "").strip()
    if not norm_provider or not clean_key:
        raise CaptchaSolveError("未配置打码平台或 API Key")
    if not image_bytes:
        return ""
    b64_img = base64.b64encode(image_bytes).decode("ascii")
    task = {"type": "ImageToTextTask", "body": b64_img}

    solution = await _run_task(
        norm_provider,
        clean_key,
        task,
        base_url=base_url,
        timeout=timeout,
        poll_interval=poll_interval,
    )
    return str(solution.get("text") or solution.get("code") or "").strip()


async def solve_image_captcha_from_settings(
    image_bytes: bytes,
    settings: Optional[Dict[str, Any]] = None,
    *,
    timeout: float = 45.0,
) -> str:
    """Best-effort ImageToText fallback using configured global CAPTCHA provider."""
    if not image_bytes:
        return ""
    if settings is None:
        try:
            from backend.services.config import get_config_service

            settings = get_config_service().get_global_settings()
        except Exception:
            settings = {}
    cfg = resolve_captcha_config(settings)
    if not cfg["provider"] or not cfg["api_key"]:
        return ""
    return await solve_image_to_text(
        provider=cfg["provider"],
        api_key=cfg["api_key"],
        image_bytes=image_bytes,
        base_url=cfg["base_url"],
        timeout=timeout,
    )
