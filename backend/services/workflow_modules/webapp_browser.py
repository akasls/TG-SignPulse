"""Generic auto solver for Mini App anti-bot checks (Turnstile / reCAPTCHA v2 / hCaptcha).

Runs the signed Telegram Mini App URL in Playwright Chromium (inside the existing
process/container — no extra Docker container needed), hooks Turnstile / reCAPTCHA /
hCaptcha callbacks so widgets can be solved via any supported CAPTCHA provider (or
auto-passed by the browser itself), optionally clicks a post-verification page button,
and exports cookies / tokens / page text for downstream workflow steps.

When Playwright is not installed in a slim runtime, automatically falls back to a
lightweight pure-API solver for pages with static sitekeys or Cloudflare 5s challenges.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

from backend.services.captcha_solver import (
    CHALLENGE_COOKIE_PROVIDERS,
    CaptchaSolveError,
    normalize_provider,
    solve_cloudflare_challenge,
    solve_hcaptcha,
    solve_recaptcha_v2,
    solve_turnstile,
)
from backend.utils.url_safety import (
    is_safe_outbound_url,
    is_safe_outbound_url_async,
    is_safe_proxy_host_async,
    safe_fetch_bounded,
)

_BROWSER_SEMAPHORE: Optional[asyncio.Semaphore] = None
_BROWSER_SEMAPHORE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BROWSER_SEMAPHORE_LIMIT: int = 0


def _resolve_browser_concurrency() -> int:
    raw = str(os.getenv("WEBAPP_BROWSER_CONCURRENCY", "2") or "2").strip()
    try:
        val = int(raw)
    except ValueError:
        val = 2
    return max(1, min(val, 10))


def _get_browser_semaphore() -> asyncio.Semaphore:
    global _BROWSER_SEMAPHORE, _BROWSER_SEMAPHORE_LOOP, _BROWSER_SEMAPHORE_LIMIT
    limit = _resolve_browser_concurrency()
    loop = asyncio.get_running_loop()
    if (
        _BROWSER_SEMAPHORE is None
        or _BROWSER_SEMAPHORE_LOOP is not loop
        or _BROWSER_SEMAPHORE_LIMIT != limit
    ):
        _BROWSER_SEMAPHORE = asyncio.Semaphore(limit)
        _BROWSER_SEMAPHORE_LOOP = loop
        _BROWSER_SEMAPHORE_LIMIT = limit
    return _BROWSER_SEMAPHORE


_CAPTCHA_HOOK_JS = r"""
(() => {
  try {
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
  } catch (e) {}
  try {
    if (!window.chrome) { window.chrome = { runtime: {} }; }
  } catch (e) {}

  // Telegram WebApp close & in-flight verification network tracking
  window.__tgWebAppClosed = false;
  window.__tgPendingNet = 0;
  window.__tgNetCompleted = 0;

  try {
    const origFetch = window.fetch;
    if (typeof origFetch === 'function') {
      window.fetch = function () {
        window.__tgPendingNet += 1;
        return origFetch.apply(this, arguments).finally(() => {
          window.__tgPendingNet = Math.max(0, window.__tgPendingNet - 1);
          window.__tgNetCompleted += 1;
        });
      };
    }
  } catch (e) {}

  try {
    const origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function () {
      window.__tgPendingNet += 1;
      const done = () => {
        window.__tgPendingNet = Math.max(0, window.__tgPendingNet - 1);
        window.__tgNetCompleted += 1;
      };
      this.addEventListener('loadend', done, { once: true });
      try {
        return origSend.apply(this, arguments);
      } catch (err) {
        done();
        throw err;
      }
    };
  } catch (e) {}

  const hookTgWebApp = (tg) => {
    if (!tg || typeof tg !== 'object') { return tg; }
    try {
      const wa = tg.WebApp;
      if (wa && typeof wa === 'object' && !wa.__tgCloseHooked) {
        const origClose = typeof wa.close === 'function' ? wa.close.bind(wa) : null;
        wa.close = function () {
          window.__tgWebAppClosed = true;
          if (origClose) {
            try { return origClose.apply(this, arguments); } catch (e) {}
          }
          return undefined;
        };
        wa.__tgCloseHooked = true;
      }
    } catch (e) {}
    return tg;
  };

  try {
    let curTg = window.Telegram;
    Object.defineProperty(window, 'Telegram', {
      configurable: true,
      get() { return curTg ? hookTgWebApp(curTg) : curTg; },
      set(v) { curTg = hookTgWebApp(v); }
    });
  } catch (e) {}

  // Turnstile state
  window.__tgCfToken = '';
  window.__tgCfInjectedToken = '';
  window.__tgCfParams = null;
  window.__tgCfCallback = null;

  // reCAPTCHA v2 state
  window.__tgRecaptchaToken = '';
  window.__tgRecaptchaInjectedToken = '';
  window.__tgRecaptchaParams = null;
  window.__tgRecaptchaCallback = null;

  // hCaptcha state
  window.__tgHcaptchaToken = '';
  window.__tgHcaptchaInjectedToken = '';
  window.__tgHcaptchaParams = null;
  window.__tgHcaptchaCallback = null;

  const captureTurnstileParams = (container, opts) => {
    const o = (opts && typeof opts === 'object') ? opts : {};
    const el = container && container.dataset ? container : null;
    const prev = (window.__tgCfParams && typeof window.__tgCfParams === 'object') ? window.__tgCfParams : {};
    const params = {
      sitekey: o.sitekey || (el && el.dataset ? (el.dataset.sitekey || '') : '') || prev.sitekey || '',
      action: o.action || (el && el.dataset ? (el.dataset.action || '') : '') || prev.action || '',
      cdata: o.cData || o.cdata || (el && el.dataset ? (el.dataset.cdata || el.dataset.cData || '') : '') || prev.cdata || '',
      pagedata: o.chlPageData || o.pagedata || (el && el.dataset ? (el.dataset.chlPageData || el.dataset.pagedata || '') : '') || prev.pagedata || ''
    };
    if (params.sitekey || params.action || params.cdata || params.pagedata) {
      window.__tgCfParams = params;
    }
    let cb = o.callback;
    if (typeof cb === 'string' && cb) {
      try { cb = window[cb]; } catch (e) { cb = null; }
    }
    if (typeof cb === 'function') {
      const wrapped = function (token) {
        try { if (token) { window.__tgCfToken = String(token); } } catch (e) {}
        try { return cb(token); } catch (e) {}
        return undefined;
      };
      window.__tgCfCallback = wrapped;
      if (opts && typeof opts === 'object') {
        try { opts.callback = wrapped; } catch (e) {}
      }
    } else if (opts && typeof opts === 'object' && !o.callback) {
      const fallbackWrapped = function (token) {
        try { if (token) { window.__tgCfToken = String(token); } } catch (e) {}
        return undefined;
      };
      if (!window.__tgCfCallback) {
        window.__tgCfCallback = fallbackWrapped;
      }
      try { opts.callback = fallbackWrapped; } catch (e) {}
    }
    return params;
  };

  const captureGenericWidget = (kind, container, opts) => {
    const o = (opts && typeof opts === 'object') ? opts : {};
    const el = container && container.dataset ? container : null;
    const prevKey = kind === 'recaptcha' ? '__tgRecaptchaParams' : '__tgHcaptchaParams';
    const cbKey = kind === 'recaptcha' ? '__tgRecaptchaCallback' : '__tgHcaptchaCallback';
    const tokKey = kind === 'recaptcha' ? '__tgRecaptchaToken' : '__tgHcaptchaToken';
    const prev = (window[prevKey] && typeof window[prevKey] === 'object') ? window[prevKey] : {};
    const params = {
      sitekey: o.sitekey || (el && el.dataset ? (el.dataset.sitekey || '') : '') || prev.sitekey || '',
      isInvisible: (o.size === 'invisible') || (el && el.dataset && el.dataset.size === 'invisible') || !!prev.isInvisible,
      rqdata: o.rqdata || (el && el.dataset ? (el.dataset.rqdata || '') : '') || prev.rqdata || ''
    };
    if (params.sitekey || params.rqdata) {
      window[prevKey] = params;
    }
    let cb = o.callback;
    if (typeof cb === 'string' && cb) {
      try { cb = window[cb]; } catch (e) { cb = null; }
    }
    if (typeof cb === 'function') {
      const wrapped = function (token) {
        try { if (token) { window[tokKey] = String(token); } } catch (e) {}
        try { return cb(token); } catch (e) {}
        return undefined;
      };
      window[cbKey] = wrapped;
      if (opts && typeof opts === 'object') {
        try { opts.callback = wrapped; } catch (e) {}
      }
    }
    return params;
  };

  const wrapMethod = (obj, name, captureFn) => {
    let orig = (typeof obj[name] === 'function') ? obj[name] : null;
    const wrapped = function () {
      const container = arguments[0];
      const opts = arguments[1];
      try { captureFn(container, opts); } catch (e) {}
      if (orig) { return orig.apply(this, arguments); }
      return undefined;
    };
    try {
      Object.defineProperty(obj, name, {
        configurable: true,
        enumerable: true,
        get() { return wrapped; },
        set(fn) { orig = (typeof fn === 'function') ? fn : null; }
      });
    } catch (e) {}
  };

  const hookTurnstile = (ts) => {
    if (!ts || typeof ts !== 'object' || ts.__tgHooked) { return ts; }
    try {
      wrapMethod(ts, 'render', captureTurnstileParams);
      wrapMethod(ts, 'execute', captureTurnstileParams);
      let origGet = (typeof ts.getResponse === 'function') ? ts.getResponse : null;
      try {
        Object.defineProperty(ts, 'getResponse', {
          configurable: true,
          get() {
            return function () {
              if (window.__tgCfInjectedToken) { return window.__tgCfInjectedToken; }
              if (origGet) { return origGet.apply(this, arguments); }
              return window.__tgCfToken || '';
            };
          },
          set(fn) { origGet = (typeof fn === 'function') ? fn : null; }
        });
      } catch (e) {}
      ts.__tgHooked = true;
    } catch (e) {}
    return ts;
  };

  const hookRecaptcha = (gr) => {
    if (!gr || typeof gr !== 'object' || gr.__tgHooked) { return gr; }
    try {
      wrapMethod(gr, 'render', (c, o) => captureGenericWidget('recaptcha', c, o));
      let origGet = (typeof gr.getResponse === 'function') ? gr.getResponse : null;
      try {
        Object.defineProperty(gr, 'getResponse', {
          configurable: true,
          get() {
            return function () {
              if (window.__tgRecaptchaInjectedToken) { return window.__tgRecaptchaInjectedToken; }
              if (origGet) { return origGet.apply(this, arguments); }
              return window.__tgRecaptchaToken || '';
            };
          },
          set(fn) { origGet = (typeof fn === 'function') ? fn : null; }
        });
      } catch (e) {}
      gr.__tgHooked = true;
    } catch (e) {}
    return gr;
  };

  const hookHcaptcha = (hc) => {
    if (!hc || typeof hc !== 'object' || hc.__tgHooked) { return hc; }
    try {
      wrapMethod(hc, 'render', (c, o) => captureGenericWidget('hcaptcha', c, o));
      let origGet = (typeof hc.getResponse === 'function') ? hc.getResponse : null;
      try {
        Object.defineProperty(hc, 'getResponse', {
          configurable: true,
          get() {
            return function () {
              if (window.__tgHcaptchaInjectedToken) { return window.__tgHcaptchaInjectedToken; }
              if (origGet) { return origGet.apply(this, arguments); }
              return window.__tgHcaptchaToken || '';
            };
          },
          set(fn) { origGet = (typeof fn === 'function') ? fn : null; }
        });
      } catch (e) {}
      hc.__tgHooked = true;
    } catch (e) {}
    return hc;
  };

  try {
    let curTs;
    Object.defineProperty(window, 'turnstile', {
      configurable: true,
      get() { return curTs ? hookTurnstile(curTs) : curTs; },
      set(v) { curTs = hookTurnstile(v); }
    });
  } catch (e) {}

  try {
    let curGr;
    Object.defineProperty(window, 'grecaptcha', {
      configurable: true,
      get() { return curGr ? hookRecaptcha(curGr) : curGr; },
      set(v) { curGr = hookRecaptcha(v); }
    });
  } catch (e) {}

  try {
    let curHc;
    Object.defineProperty(window, 'hcaptcha', {
      configurable: true,
      get() { return curHc ? hookHcaptcha(curHc) : curHc; },
      set(v) { curHc = hookHcaptcha(v); }
    });
  } catch (e) {}
})();
"""

_STATE_JS = r"""
() => {
  const readInputs = (sel) => {
    const els = Array.from(document.querySelectorAll(sel));
    return (els.map((el) => el.value || '').find((v) => v)) || '';
  };
  const cfInputToken = readInputs('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]');
  const rcInputToken = readInputs('textarea[name="g-recaptcha-response"], input[name="g-recaptcha-response"]');
  const hcInputToken = readInputs('textarea[name="h-captcha-response"], input[name="h-captcha-response"]');

  const title = document.title || '';
  const html = document.documentElement ? (document.documentElement.outerHTML || '') : '';
  const lower = html.toLowerCase();

  // Detect Turnstile
  const tsEl = document.querySelector('.cf-turnstile, [data-sitekey]:not(.g-recaptcha):not(.h-captcha)');
  const tsDs = tsEl && tsEl.dataset ? tsEl.dataset : null;
  let tsIframeKey = '';
  try {
    const cfFrame = document.querySelector('iframe[src*="challenges.cloudflare.com"]');
    const src = cfFrame ? (cfFrame.getAttribute('src') || '') : '';
    const m = src.match(/\/(0x[0-9A-Za-z_-]{10,})(?:\/|$|\?)/);
    if (m) { tsIframeKey = m[1]; }
  } catch (e) {}
  const domParams = (tsDs || tsIframeKey) ? {
    sitekey: (tsDs && tsDs.sitekey) || tsIframeKey || '',
    action: (tsDs && tsDs.action) || '',
    cdata: (tsDs && (tsDs.cdata || tsDs.cData)) || '',
    pagedata: (tsDs && (tsDs.chlPageData || tsDs.pagedata)) || ''
  } : null;

  // Detect reCAPTCHA v2
  const rcEl = document.querySelector('.g-recaptcha[data-sitekey]');
  const rcDs = rcEl && rcEl.dataset ? rcEl.dataset : null;
  let rcIframeKey = '';
  try {
    const rcFrame = document.querySelector('iframe[src*="recaptcha/api2/anchor"], iframe[src*="recaptcha/enterprise/anchor"]');
    const src = rcFrame ? (rcFrame.getAttribute('src') || '') : '';
    const m = src.match(/[?&]k=([^&]+)/);
    if (m) { rcIframeKey = decodeURIComponent(m[1]); }
  } catch (e) {}
  const recaptchaDomParams = (rcDs || rcIframeKey) ? {
    sitekey: (rcDs && rcDs.sitekey) || rcIframeKey || '',
    isInvisible: !!(rcDs && rcDs.size === 'invisible')
  } : null;

  // Detect hCaptcha
  const hcEl = document.querySelector('.h-captcha[data-sitekey]');
  const hcDs = hcEl && hcEl.dataset ? hcEl.dataset : null;
  let hcIframeKey = '';
  try {
    const hcFrame = document.querySelector('iframe[src*="hcaptcha.com"]');
    const src = hcFrame ? (hcFrame.getAttribute('src') || '') : '';
    const m = src.match(/sitekey=([^&#]+)/);
    if (m) { hcIframeKey = decodeURIComponent(m[1]); }
  } catch (e) {}
  const hcaptchaDomParams = (hcDs || hcIframeKey) ? {
    sitekey: (hcDs && hcDs.sitekey) || hcIframeKey || '',
    isInvisible: !!(hcDs && hcDs.size === 'invisible'),
    rqdata: (hcDs && hcDs.rqdata) || ''
  } : null;

  const hasTurnstileWidget = !!document.querySelector('.cf-turnstile, iframe[src*="challenges.cloudflare.com"]') ||
    !!(tsEl && tsDs && tsDs.sitekey && !tsEl.classList.contains('g-recaptcha') && !tsEl.classList.contains('h-captcha'));
  const hasRecaptchaWidget = !!(rcEl || rcIframeKey || (window.__tgRecaptchaParams && window.__tgRecaptchaParams.sitekey));
  const hasHcaptchaWidget = !!(hcEl || hcIframeKey || (window.__tgHcaptchaParams && window.__tgHcaptchaParams.sitekey));

  const challengePage =
    /just a moment/i.test(title) || location.href.includes('/cdn-cgi/challenge');

  const cfMarkers =
    hasTurnstileWidget ||
    !!window.turnstile ||
    !!(window.__tgCfParams && window.__tgCfParams.sitekey) ||
    lower.includes('cf-turnstile') ||
    lower.includes('challenges.cloudflare.com') ||
    lower.includes('cf-chl') ||
    lower.includes('challenge-platform') ||
    /just a moment/i.test(title);

  const recaptchaMarkers =
    hasRecaptchaWidget ||
    lower.includes('g-recaptcha') ||
    lower.includes('recaptcha/api.js');

  const hcaptchaMarkers =
    hasHcaptchaWidget ||
    lower.includes('h-captcha') ||
    lower.includes('hcaptcha.com/1/api.js');

  let captchaKind = '';
  if (cfMarkers || challengePage) {
    captchaKind = 'turnstile';
  } else if (hcaptchaMarkers) {
    captchaKind = 'hcaptcha';
  } else if (recaptchaMarkers) {
    captchaKind = 'recaptcha';
  }

  let token = '';
  if (captchaKind === 'hcaptcha') {
    token = window.__tgHcaptchaToken || hcInputToken || '';
  } else if (captchaKind === 'recaptcha') {
    token = window.__tgRecaptchaToken || rcInputToken || '';
  } else {
    token = window.__tgCfToken || cfInputToken || window.__tgHcaptchaToken || hcInputToken || window.__tgRecaptchaToken || rcInputToken || '';
  }

  const hasCallback =
    typeof window.__tgCfCallback === 'function' ||
    typeof window.__tgRecaptchaCallback === 'function' ||
    typeof window.__tgHcaptchaCallback === 'function' ||
    !!(tsDs && tsDs.callback) ||
    !!(rcDs && rcDs.callback) ||
    !!(hcDs && hcDs.callback);

  let bodyText = '';
  try {
    bodyText = (document.body && document.body.innerText) ? String(document.body.innerText).replace(/\s+/g, ' ').trim().slice(0, 2000) : '';
  } catch (e) {}

  return {
    token,
    captchaKind,
    params: window.__tgCfParams || null,
    domParams,
    recaptchaParams: window.__tgRecaptchaParams || null,
    recaptchaDomParams,
    hcaptchaParams: window.__tgHcaptchaParams || null,
    hcaptchaDomParams,
    hasCallback,
    title,
    url: location.href,
    hasWidget: hasTurnstileWidget || hasRecaptchaWidget || hasHcaptchaWidget,
    cfMarkers: cfMarkers || recaptchaMarkers || hcaptchaMarkers,
    challengePage,
    hasTurnstile: !!window.turnstile,
    hasRecaptcha: !!window.grecaptcha,
    hasHcaptcha: !!window.hcaptcha,
    webAppClosed: !!window.__tgWebAppClosed,
    pendingNet: Number(window.__tgPendingNet || 0),
    netCompleted: Number(window.__tgNetCompleted || 0),
    bodyText
  };
}
"""

_INJECT_TOKEN_JS = r"""
(arg) => {
  const token = typeof arg === 'string' ? arg : (arg && arg.token) || '';
  const kind = (typeof arg === 'object' && arg && arg.kind) ? arg.kind : 'turnstile';
  let inputs = [];
  let called = false;

  if (kind === 'recaptcha') {
    window.__tgRecaptchaInjectedToken = token;
    inputs = Array.from(document.querySelectorAll(
      'textarea[name="g-recaptcha-response"], input[name="g-recaptcha-response"], #g-recaptcha-response'
    ));
    inputs.forEach((el) => {
      el.value = token;
      try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
      try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
    });
    const rcEl = document.querySelector('.g-recaptcha[data-callback]');
    const cbName = (rcEl && rcEl.dataset && rcEl.dataset.callback) || '';
    if (typeof window.__tgRecaptchaCallback === 'function') {
      try { window.__tgRecaptchaCallback(token); called = true; } catch (e) {}
    }
    if (!called && cbName) {
      try {
        if (typeof window[cbName] === 'function') { window[cbName](token); called = true; }
      } catch (e) {}
    }
    const delivered = called || inputs.length > 0;
    if (delivered) { window.__tgRecaptchaToken = token; }
    return { inputs: inputs.length, called, delivered };
  }

  if (kind === 'hcaptcha') {
    window.__tgHcaptchaInjectedToken = token;
    inputs = Array.from(document.querySelectorAll(
      'textarea[name="h-captcha-response"], input[name="h-captcha-response"], textarea[name="g-recaptcha-response"]'
    ));
    inputs.forEach((el) => {
      el.value = token;
      try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
      try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
    });
    const hcEl = document.querySelector('.h-captcha[data-callback]');
    const cbName = (hcEl && hcEl.dataset && hcEl.dataset.callback) || '';
    if (typeof window.__tgHcaptchaCallback === 'function') {
      try { window.__tgHcaptchaCallback(token); called = true; } catch (e) {}
    }
    if (!called && cbName) {
      try {
        if (typeof window[cbName] === 'function') { window[cbName](token); called = true; }
      } catch (e) {}
    }
    const delivered = called || inputs.length > 0;
    if (delivered) { window.__tgHcaptchaToken = token; }
    return { inputs: inputs.length, called, delivered };
  }

  // Turnstile default
  window.__tgCfInjectedToken = token;
  const widgetEl = document.querySelector('.cf-turnstile, [data-sitekey]');
  const fieldName = (widgetEl && widgetEl.dataset && widgetEl.dataset.responseFieldName) || 'cf-turnstile-response';
  inputs = Array.from(document.querySelectorAll(
    'input[name="' + fieldName + '"], textarea[name="' + fieldName + '"]'
  ));
  inputs.forEach((el) => {
    el.value = token;
    try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
  });
  const cbName = (widgetEl && widgetEl.dataset && widgetEl.dataset.callback) || '';
  let domCb = null;
  if (cbName) {
    try { domCb = window[cbName]; } catch (e) { domCb = null; }
  }
  if (typeof window.__tgCfCallback === 'function') {
    try { window.__tgCfCallback(token); called = true; } catch (e) {}
  }
  if (!called && typeof domCb === 'function') {
    try { domCb(token); called = true; } catch (e) {}
  }
  const delivered = called || inputs.length > 0;
  if (delivered) { window.__tgCfToken = token; }
  return { inputs: inputs.length, called, delivered };
}
"""


def _playwright_proxy(proxy: str) -> Optional[Dict[str, str]]:
    raw = str(proxy or "").strip()
    if not raw:
        return None
    try:
        p = urlparse(raw if "://" in raw else f"http://{raw}")
    except Exception:
        return None
    if not p.hostname:
        return None
    scheme = (p.scheme or "http").lower()
    if scheme == "socks5h":
        scheme = "socks5"
    if scheme == "https":
        scheme = "http"
    port = p.port or (1080 if scheme.startswith("socks") else 8080)
    cfg = {"server": f"{scheme}://{p.hostname}:{port}"}
    if p.username:
        cfg["username"] = p.username
    if p.password:
        cfg["password"] = p.password
    return cfg


def _desktop_chrome_ua(browser_version: str) -> str:
    major = ""
    raw = str(browser_version or "").strip()
    if raw:
        major = raw.split(".", 1)[0]
    if not major or not major.isdigit():
        major = "131"
    if sys.platform.startswith("win"):
        plat = "Windows NT 10.0; Win64; x64"
    elif sys.platform == "darwin":
        plat = "Macintosh; Intel Mac OS X 10_15_7"
    else:
        plat = "X11; Linux x86_64"
    return (
        f"Mozilla/5.0 ({plat}) AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major}.0.0.0 Safari/537.36"
    )


def _strip_html_text(html: str) -> str:
    cleaned = re.sub(r"<script[\s\S]*?</script>", " ", str(html or ""), flags=re.I)
    cleaned = re.sub(r"<style[\s\S]*?</style>", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()[:2000]


def _extract_static_captcha_from_html(html: str) -> Dict[str, Any]:
    """Parse static HTML for Turnstile / reCAPTCHA v2 / hCaptcha sitekey or CF challenge."""
    text = str(html or "")
    lower = text.lower()
    challenge_page = (
        "just a moment" in lower
        or "cdn-cgi/challenge" in lower
        or "__cf_chl" in lower
    )

    def _find_attr(tag_html: str, attr: str) -> str:
        m = re.search(rf'{attr}\s*=\s*["\']([^"\']+)["\']', tag_html, flags=re.I)
        return m.group(1).strip() if m else ""

    for m in re.finditer(r"<[^>]+data-sitekey\s*=\s*[\"'][^\"']+[\"'][^>]*>", text, flags=re.I):
        tag = m.group(0)
        t_low = tag.lower()
        sitekey = _find_attr(tag, "data-sitekey")
        if not sitekey:
            continue
        if "g-recaptcha" in t_low:
            return {
                "kind": "recaptcha",
                "sitekey": sitekey,
                "is_invisible": _find_attr(tag, "data-size").lower() == "invisible",
                "challenge_page": False,
            }
        if "h-captcha" in t_low:
            return {
                "kind": "hcaptcha",
                "sitekey": sitekey,
                "is_invisible": _find_attr(tag, "data-size").lower() == "invisible",
                "rqdata": _find_attr(tag, "data-rqdata"),
                "challenge_page": False,
            }
        return {
            "kind": "turnstile",
            "sitekey": sitekey,
            "action": _find_attr(tag, "data-action"),
            "cdata": _find_attr(tag, "data-cdata"),
            "pagedata": _find_attr(tag, "data-chlpagedata") or _find_attr(tag, "data-pagedata"),
            "challenge_page": challenge_page,
        }

    # Check iframe src fallback
    m_cf = re.search(
        r"challenges\.cloudflare\.com/[^\"'\s>]+/(0x[0-9A-Za-z_-]{10,})",
        text,
        flags=re.I,
    )
    if m_cf:
        return {"kind": "turnstile", "sitekey": m_cf.group(1), "challenge_page": challenge_page}

    m_rc = re.search(r"recaptcha/(?:api2|enterprise)/anchor\?[^\"'\s>]*[?&]k=([^&\"'\s>]+)", text, flags=re.I)
    if m_rc:
        return {"kind": "recaptcha", "sitekey": m_rc.group(1), "challenge_page": False}

    m_hc = re.search(r"hcaptcha\.com/[^\"'\s>]*sitekey=([^&#\"'\s>]+)", text, flags=re.I)
    if m_hc:
        return {"kind": "hcaptcha", "sitekey": m_hc.group(1), "challenge_page": False}

    if challenge_page:
        return {"kind": "turnstile", "sitekey": "", "challenge_page": True}
    return {"kind": "", "sitekey": "", "challenge_page": False}


async def _solve_without_browser(
    url: str,
    *,
    log_fn: Callable[[str], None],
    provider: str,
    api_key: str,
    proxy: str,
    base_url: str,
    initial_html: str,
    timeout: float,
) -> Dict[str, Any]:
    """Lightweight pure-API fallback when Playwright is unavailable (no extra container needed)."""
    solver_url = url.split("#", 1)[0]
    ua = _desktop_chrome_ua("")
    result: Dict[str, Any] = {
        "ok": False,
        "reason": "",
        "token": "",
        "cookies": "",
        "cf_clearance": "",
        "user_agent": ua,
        "final_url": url,
        "page_text": "",
    }
    if not provider or not api_key:
        result["reason"] = (
            "未安装 playwright 且未配置打码平台 API Key；"
            "请配置打码平台以启用纯 API 过验证，或在容器/环境内安装 playwright"
        )
        return result

    html = str(initial_html or "")
    if not html:
        try:
            _status, fetched, _ = await safe_fetch_bounded(
                "GET",
                solver_url,
                headers={"User-Agent": ua},
                timeout=min(15.0, timeout),
                max_bytes=131072,
                max_redirects=3,
                proxy=proxy or None,
            )
            html = fetched or ""
        except Exception as exc:
            log_fn(f"纯 API 模式拉取小程序首页失败（继续尝试托管挑战）: {exc}")

    parsed = _extract_static_captcha_from_html(html)
    kind = str(parsed.get("kind") or "")
    sitekey = str(parsed.get("sitekey") or "").strip()
    challenge_page = bool(parsed.get("challenge_page"))
    result["page_text"] = _strip_html_text(html)

    try:
        if challenge_page and provider in CHALLENGE_COOKIE_PROVIDERS and proxy:
            log_fn(f"纯 API 模式：检测到 CF 托管挑战，直接调用打码平台 {provider}...")
            sol = await solve_cloudflare_challenge(
                provider,
                api_key,
                website_url=solver_url,
                proxy=proxy,
                website_key=sitekey,
                user_agent=ua,
                html=html,
                base_url=base_url,
                timeout=min(60.0, timeout),
            )
            cookie_map = sol.get("cookies") or {}
            if cookie_map:
                result["cookies"] = "; ".join(f"{k}={v}" for k, v in cookie_map.items())
                result["cf_clearance"] = str(cookie_map.get("cf_clearance") or "")
                result["user_agent"] = str(sol.get("user_agent") or ua)
                result["token"] = str(sol.get("token") or "")
                result["ok"] = True
                result["reason"] = f"纯 API 模式已通过 CF 托管挑战（{provider}）"
                return result
            result["reason"] = "纯 API 模式打码平台未返回 CF Clearance Cookie"
            return result

        if kind == "recaptcha" and sitekey:
            log_fn(f"纯 API 模式：检测到 reCAPTCHA v2（sitekey={sitekey[:18]}...），提交打码平台 {provider}...")
            sol = await solve_recaptcha_v2(
                provider,
                api_key,
                website_url=solver_url,
                website_key=sitekey,
                is_invisible=bool(parsed.get("is_invisible")),
                base_url=base_url,
                timeout=min(60.0, timeout),
            )
            result["token"] = sol["token"]
            result["user_agent"] = sol.get("user_agent") or ua
            result["ok"] = True
            result["reason"] = f"纯 API 模式已获取 reCAPTCHA token（{provider}）"
            return result

        if kind == "hcaptcha" and sitekey:
            log_fn(f"纯 API 模式：检测到 hCaptcha（sitekey={sitekey[:18]}...），提交打码平台 {provider}...")
            sol = await solve_hcaptcha(
                provider,
                api_key,
                website_url=solver_url,
                website_key=sitekey,
                is_invisible=bool(parsed.get("is_invisible")),
                rqdata=str(parsed.get("rqdata") or ""),
                user_agent=ua,
                base_url=base_url,
                timeout=min(60.0, timeout),
            )
            result["token"] = sol["token"]
            result["user_agent"] = sol.get("user_agent") or ua
            result["ok"] = True
            result["reason"] = f"纯 API 模式已获取 hCaptcha token（{provider}）"
            return result

        if kind == "turnstile" and sitekey:
            log_fn(f"纯 API 模式：检测到 Turnstile（sitekey={sitekey[:18]}...），提交打码平台 {provider}...")
            sol = await solve_turnstile(
                provider,
                api_key,
                website_url=solver_url,
                website_key=sitekey,
                action=str(parsed.get("action") or ""),
                cdata=str(parsed.get("cdata") or ""),
                pagedata=str(parsed.get("pagedata") or ""),
                user_agent=ua,
                base_url=base_url,
                timeout=min(45.0, timeout),
            )
            result["token"] = sol["token"]
            result["user_agent"] = sol.get("user_agent") or ua
            result["ok"] = True
            result["reason"] = f"纯 API 模式已获取 Turnstile token（{provider}）"
            return result

        result["reason"] = (
            "未安装 playwright，且静态页面中未解析到可纯 API 求解的 sitekey（可能是 JS 动态渲染 SPA）；"
            "请在当前环境安装 playwright 或在节点配置中改用人工接管"
        )
    except CaptchaSolveError as exc:
        result["reason"] = f"纯 API 模式打码失败: {exc}"
    except Exception as exc:
        result["reason"] = f"纯 API 模式过验证异常: {exc}"
    return result


async def _try_click_turnstile(page: Any) -> bool:
    """Best-effort human-like click on an interactive Turnstile widget checkbox."""
    try:
        await page.mouse.move(320, 260)
        await page.mouse.move(420, 340)
    except Exception:
        pass
    for frame in getattr(page, "frames", []) or []:
        try:
            if "challenges.cloudflare.com" not in (frame.url or ""):
                continue
        except Exception:
            continue
        try:
            cb = frame.locator('input[type="checkbox"]').first
            if await cb.count():
                await cb.click(timeout=1500)
                return True
        except Exception:
            pass
        try:
            await frame.locator("body").click(position={"x": 30, "y": 30}, timeout=1500)
            return True
        except Exception:
            pass
    return False


async def _try_post_click(
    page: Any,
    *,
    selector: str,
    text: str,
    log_fn: Callable[[str], None],
) -> bool:
    """Optionally click a page button/element inside the Mini App after verification passes."""
    clean_sel = str(selector or "").strip()
    clean_text = str(text or "").strip()
    if not clean_sel and not clean_text:
        return False

    clicked = False
    if clean_sel:
        try:
            loc = page.locator(clean_sel).first
            if await loc.count():
                await loc.click(timeout=5000)
                clicked = True
                log_fn(f"已在小程序页面点击选择器 [{clean_sel}] ✓")
        except Exception as exc:
            log_fn(f"点击选择器 [{clean_sel}] 失败: {exc}")

    if not clicked and clean_text:
        for strategy in (
            lambda: page.get_by_role("button", name=clean_text).first,
            lambda: page.get_by_text(clean_text, exact=False).first,
        ):
            try:
                loc = strategy()
                if await loc.count():
                    await loc.click(timeout=5000)
                    clicked = True
                    log_fn(f"已在小程序页面点击按钮「{clean_text}」✓")
                    break
            except Exception:
                continue

    if clicked:
        try:
            await page.wait_for_load_state("networkidle", timeout=4000)
        except Exception:
            pass
        await asyncio.sleep(0.6)
    else:
        log_fn(f"未在小程序页面找到待点击元素（selector={clean_sel or '-'}, text={clean_text or '-'}）")
    return clicked


def _log_failure_diagnostics(
    log_fn: Callable[[str], None],
    *,
    state: Dict[str, Any],
    fallback_url: str,
) -> None:
    raw_url = str(state.get("url") or fallback_url).split("#", 1)[0]
    title = str(state.get("title") or "").strip()[:80] or "(空)"
    kind = str(state.get("captchaKind") or "").strip() or "unknown"
    key = ""
    for pkey in ("params", "domParams", "recaptchaParams", "recaptchaDomParams", "hcaptchaParams", "hcaptchaDomParams"):
        p = state.get(pkey)
        if isinstance(p, dict) and str(p.get("sitekey") or "").strip():
            key = str(p["sitekey"]).strip()
            break
    masked_key = f"{key[:10]}...{key[-4:]}" if len(key) > 16 else (key or "(无)")
    excerpt = str(state.get("bodyText") or "").strip()[:140] or "(无文本)"
    log_fn(
        f"排障诊断: url={raw_url} | title={title} | type={kind} | sitekey={masked_key} | 页面摘要={excerpt}"
    )


async def auto_pass_webapp_captcha(
    signed_url: str,
    *,
    log_fn: Callable[[str], None],
    timeout: float = 80.0,
    captcha_provider: str = "",
    captcha_api_key: str = "",
    captcha_base_url: str = "",
    proxy: str = "",
    post_click_text: str = "",
    post_click_selector: str = "",
    initial_html: str = "",
) -> Dict[str, Any]:
    """Open the signed Mini App URL and auto-pass Turnstile / reCAPTCHA v2 / hCaptcha.

    Returns a dict: ok, reason, token, cookies, cf_clearance, user_agent, final_url, page_text.
    """
    result: Dict[str, Any] = {
        "ok": False,
        "reason": "",
        "token": "",
        "cookies": "",
        "cf_clearance": "",
        "user_agent": "",
        "final_url": str(signed_url or ""),
        "page_text": "",
    }
    url = str(signed_url or "").strip()
    if not url:
        result["reason"] = "缺少小程序签名链接"
        return result
    try:
        if not await is_safe_outbound_url_async(url):
            result["reason"] = "拒绝访问不安全的小程序链接"
            return result
    except Exception:
        result["reason"] = "小程序链接安全校验失败"
        return result

    clean_proxy = str(proxy or "").strip()
    if clean_proxy:
        try:
            parsed_proxy = urlparse(clean_proxy if "://" in clean_proxy else f"http://{clean_proxy}")
            p_host = (parsed_proxy.hostname or "").strip()
            p_scheme = (parsed_proxy.scheme or "http").lower()
            p_port = parsed_proxy.port or (1080 if p_scheme.startswith("socks") else 8080)
            if not p_host or not await is_safe_proxy_host_async(p_host, int(p_port)):
                result["reason"] = "代理地址指向受限目标，已拦截连接"
                return result
        except Exception:
            result["reason"] = "代理地址格式无效"
            return result

    provider = normalize_provider(captcha_provider)
    api_key = str(captcha_api_key or "").strip()
    base_url = str(captcha_base_url or "").strip()
    if provider and not api_key:
        log_fn("已配置打码平台但缺少 API Key，将仅尝试浏览器自动通过")
        provider = ""

    try:
        from playwright.async_api import async_playwright
    except Exception:
        log_fn("当前环境未安装 Playwright，自动切换纯 API 轻量过验证模式...")
        return await _solve_without_browser(
            url,
            log_fn=log_fn,
            provider=provider,
            api_key=api_key,
            proxy=proxy,
            base_url=base_url,
            initial_html=initial_html,
            timeout=timeout,
        )

    proxy_cfg = _playwright_proxy(proxy)
    if proxy_cfg:
        log_fn(f"内置浏览器使用代理 {proxy_cfg.get('server')}")

    ua = ""
    sem = _get_browser_semaphore()
    try:
        async with sem:
            async with async_playwright() as p:
                browser = None
                context = None
                page = None
                try:
                    launch_kwargs: Dict[str, Any] = {
                        "headless": True,
                        "args": [
                            "--disable-blink-features=AutomationControlled",
                            "--disable-dev-shm-usage",
                            "--no-sandbox",
                            "--disable-gpu",
                        ],
                    }
                    if proxy_cfg:
                        launch_kwargs["proxy"] = proxy_cfg
                    browser = await p.chromium.launch(**launch_kwargs)
                    ua = _desktop_chrome_ua(getattr(browser, "version", ""))
                    result["user_agent"] = ua
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        locale="zh-CN",
                        timezone_id="Asia/Shanghai",
                        user_agent=ua,
                        extra_http_headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                    )
                    await context.add_init_script(_CAPTCHA_HOOK_JS)
                    page = await context.new_page()
                    try:
                        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    except Exception as exc:
                        log_fn(f"内置浏览器加载小程序页面异常（继续检测）: {exc}")
                    log_fn("已打开小程序页面，正在检测人机验证（Turnstile / reCAPTCHA / hCaptcha）...")

                    deadline = time.monotonic() + max(10.0, float(timeout))
                    page_started = time.monotonic()
                    last_solved_sig: Optional[tuple] = None
                    solve_count = 0
                    clicked_once = False
                    pending_token = ""
                    pending_kind = "turnstile"
                    last_page_url = url
                    state: Dict[str, Any] = {}
                    passed = False

                    while time.monotonic() < deadline:
                        try:
                            raw_state = await page.evaluate(_STATE_JS)
                        except Exception:
                            raw_state = {}
                        state = raw_state if isinstance(raw_state, dict) else {}
                        token = str(state.get("token") or "")
                        captcha_kind = str(state.get("captchaKind") or "").strip() or "turnstile"
                        challenge_page = bool(state.get("challengePage"))
                        cf_markers = bool(state.get("cfMarkers"))
                        has_widget = bool(state.get("hasWidget"))
                        cur_url = str(state.get("url") or url)
                        if cur_url != last_page_url:
                            last_page_url = cur_url
                            pending_token = ""

                        # Select params according to detected captcha kind
                        if captcha_kind == "recaptcha":
                            explicit_params = state.get("recaptchaParams") if isinstance(state.get("recaptchaParams"), dict) else {}
                            dom_params = state.get("recaptchaDomParams") if isinstance(state.get("recaptchaDomParams"), dict) else {}
                            script_ready = bool(state.get("hasRecaptcha"))
                        elif captcha_kind == "hcaptcha":
                            explicit_params = state.get("hcaptchaParams") if isinstance(state.get("hcaptchaParams"), dict) else {}
                            dom_params = state.get("hcaptchaDomParams") if isinstance(state.get("hcaptchaDomParams"), dict) else {}
                            script_ready = bool(state.get("hasHcaptcha"))
                        else:
                            explicit_params = state.get("params") if isinstance(state.get("params"), dict) else {}
                            dom_params = state.get("domParams") if isinstance(state.get("domParams"), dict) else {}
                            script_ready = bool(state.get("hasTurnstile"))

                        params = explicit_params
                        if not str(params.get("sitekey") or "").strip() and dom_params.get("sitekey"):
                            if script_ready or (time.monotonic() - page_started >= 3.0):
                                params = dom_params

                        if pending_token and state.get("hasCallback"):
                            try:
                                inject = await page.evaluate(
                                    _INJECT_TOKEN_JS,
                                    {"token": pending_token, "kind": pending_kind},
                                )
                                inject = inject if isinstance(inject, dict) else {}
                                if inject.get("delivered"):
                                    log_fn(
                                        "页面回调已就绪，打码 token 已回填到页面"
                                        f"（callback={bool(inject.get('called'))}, "
                                        f"inputs={inject.get('inputs', 0)}）"
                                    )
                                    pending_token = ""
                                    await asyncio.sleep(0.8)
                                    continue
                            except Exception:
                                pass

                        if not cf_markers and not challenge_page:
                            if solve_count == 0 and (time.monotonic() - page_started) < 2.5:
                                try:
                                    await page.wait_for_load_state("networkidle", timeout=1000)
                                except Exception:
                                    pass
                                await asyncio.sleep(0.4)
                                continue
                            passed = True
                            result.update(
                                {
                                    "ok": True,
                                    "reason": "页面无人机验证或已验证通过",
                                    "token": token,
                                }
                            )
                            break
                        if token and not challenge_page:
                            # Wait for the Mini App's verification callback XHR/fetch (and optional
                            # Telegram.WebApp.close()) to finish so the bot server records the pass.
                            settle_start = time.monotonic()
                            settle_deadline = min(deadline, settle_start + 4.5)
                            closed_by_webapp = False
                            while time.monotonic() < settle_deadline:
                                try:
                                    s_now = await page.evaluate(
                                        "() => ({ closed: !!window.__tgWebAppClosed, pending: Number(window.__tgPendingNet || 0), done: Number(window.__tgNetCompleted || 0) })"
                                    )
                                except Exception:
                                    break
                                if isinstance(s_now, dict):
                                    if s_now.get("closed"):
                                        closed_by_webapp = True
                                        break
                                    elapsed_s = time.monotonic() - settle_start
                                    if (
                                        int(s_now.get("pending") or 0) == 0
                                        and (int(s_now.get("done") or 0) > 0 or elapsed_s >= 1.2)
                                    ):
                                        break
                                await asyncio.sleep(0.25)
                            try:
                                await page.wait_for_load_state("networkidle", timeout=2000)
                            except Exception:
                                pass
                            if closed_by_webapp:
                                log_fn("小程序已完成安全验证并主动请求关闭 ✓")
                            passed = True
                            label_map = {
                                "turnstile": "CF Turnstile",
                                "recaptcha": "reCAPTCHA v2",
                                "hcaptcha": "hCaptcha",
                            }
                            result.update(
                                {
                                    "ok": True,
                                    "reason": f"{label_map.get(captcha_kind, '人机验证')} 已通过",
                                    "token": token,
                                }
                            )
                            break

                        sitekey = str(params.get("sitekey") or "").strip()
                        action = str(params.get("action") or "").strip()
                        cdata = str(params.get("cdata") or "").strip()
                        pagedata = str(params.get("pagedata") or "").strip()
                        rqdata = str(params.get("rqdata") or "").strip()
                        is_invisible = bool(params.get("isInvisible"))
                        page_url = str(state.get("url") or url)
                        solver_url = (page_url or url).split("#", 1)[0]
                        can_solve_challenge_cookie = (
                            challenge_page
                            and provider in CHALLENGE_COOKIE_PROVIDERS
                            and bool(proxy)
                            and (bool(sitekey) or provider != "capmonster")
                        )
                        ready_without_sitekey = (
                            can_solve_challenge_cookie
                            and not sitekey
                            and (time.monotonic() - page_started >= 3.0)
                        )
                        sig = (page_url, captcha_kind, sitekey, challenge_page)
                        if (
                            (sitekey or ready_without_sitekey)
                            and provider
                            and sig != last_solved_sig
                            and solve_count < 3
                        ):
                            last_solved_sig = sig
                            solve_count += 1
                            remaining = max(10.0, deadline - time.monotonic())
                            if can_solve_challenge_cookie:
                                try:
                                    log_fn(f"检测到 Cloudflare 托管挑战，调用打码平台 {provider}...")
                                    html = await page.content()
                                    sol = await solve_cloudflare_challenge(
                                        provider,
                                        api_key,
                                        website_url=solver_url,
                                        proxy=proxy,
                                        website_key=sitekey,
                                        user_agent=ua,
                                        html=html,
                                        base_url=base_url,
                                        timeout=min(60.0, remaining),
                                    )
                                    if sol.get("user_agent"):
                                        new_ua = str(sol["user_agent"]).strip()
                                        if new_ua and new_ua != ua:
                                            ua = new_ua
                                            result["user_agent"] = ua
                                            try:
                                                await page.set_extra_http_headers(
                                                    {
                                                        "User-Agent": ua,
                                                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                                                    }
                                                )
                                            except Exception:
                                                pass
                                    cookie_map = sol.get("cookies") or {}
                                    if cookie_map:
                                        parsed_u = urlparse(url)
                                        origin = f"{parsed_u.scheme}://{parsed_u.netloc}"
                                        await context.add_cookies(
                                            [
                                                {"name": k, "value": v, "url": origin}
                                                for k, v in cookie_map.items()
                                            ]
                                        )
                                        log_fn(
                                            f"打码平台已返回 CF Clearance Cookie（{', '.join(cookie_map.keys())}），重新加载页面..."
                                        )
                                        if (page.url or "").split("#", 1)[0] == url.split("#", 1)[0]:
                                            await page.reload(
                                                wait_until="domcontentloaded", timeout=30000
                                            )
                                        else:
                                            await page.goto(
                                                url, wait_until="domcontentloaded", timeout=30000
                                            )
                                        continue
                                    log_fn("打码平台未返回 CF Clearance Cookie")
                                except Exception as exc:
                                    log_fn(f"打码平台处理 CF 托管挑战失败: {exc}")
                            else:
                                try:
                                    if captcha_kind == "recaptcha":
                                        log_fn(
                                            f"检测到 reCAPTCHA v2（sitekey={sitekey[:18]}...），提交打码平台 {provider}..."
                                        )
                                        sol = await solve_recaptcha_v2(
                                            provider,
                                            api_key,
                                            website_url=solver_url,
                                            website_key=sitekey,
                                            is_invisible=is_invisible,
                                            base_url=base_url,
                                            timeout=min(60.0, remaining),
                                        )
                                    elif captcha_kind == "hcaptcha":
                                        log_fn(
                                            f"检测到 hCaptcha（sitekey={sitekey[:18]}...），提交打码平台 {provider}..."
                                        )
                                        sol = await solve_hcaptcha(
                                            provider,
                                            api_key,
                                            website_url=solver_url,
                                            website_key=sitekey,
                                            is_invisible=is_invisible,
                                            rqdata=rqdata,
                                            user_agent=ua,
                                            base_url=base_url,
                                            timeout=min(60.0, remaining),
                                        )
                                    else:
                                        log_fn(
                                            f"检测到 Turnstile（sitekey={sitekey[:18]}...），提交打码平台 {provider}..."
                                        )
                                        sol = await solve_turnstile(
                                            provider,
                                            api_key,
                                            website_url=solver_url,
                                            website_key=sitekey,
                                            action=action,
                                            cdata=cdata,
                                            pagedata=pagedata,
                                            user_agent=ua,
                                            base_url=base_url,
                                            timeout=min(45.0, remaining),
                                        )
                                    solved_token = str(sol.get("token") or "")
                                    if solved_token:
                                        inject = await page.evaluate(
                                            _INJECT_TOKEN_JS,
                                            {"token": solved_token, "kind": captcha_kind},
                                        )
                                        inject = inject if isinstance(inject, dict) else {}
                                        if inject.get("delivered"):
                                            pending_token = ""
                                            log_fn(
                                                "打码 token 已回填到页面"
                                                f"（type={captcha_kind}, inputs={inject.get('inputs', 0)}, "
                                                f"callback={bool(inject.get('called'))}）"
                                            )
                                            await asyncio.sleep(1.0)
                                            continue
                                        pending_token = solved_token
                                        pending_kind = captcha_kind
                                        log_fn(
                                            "已取得打码 token，但页面验证回调尚未就绪，"
                                            "等待页面加载完成后自动回填..."
                                        )
                                        await asyncio.sleep(0.5)
                                        continue
                                except CaptchaSolveError as exc:
                                    log_fn(f"打码平台解 {captcha_kind} 失败: {exc}")
                                except Exception as exc:
                                    log_fn(f"调用打码平台异常: {exc}")

                        if (
                            not clicked_once
                            and captcha_kind == "turnstile"
                            and (has_widget or challenge_page)
                        ):
                            clicked_once = True
                            try:
                                if await _try_click_turnstile(page):
                                    log_fn("已尝试点击 Turnstile 验证框，等待浏览器自动通过...")
                            except Exception:
                                pass
                        await asyncio.sleep(0.7)

                    if passed and (post_click_selector or post_click_text):
                        await _try_post_click(
                            page,
                            selector=post_click_selector,
                            text=post_click_text,
                            log_fn=log_fn,
                        )

                    if not passed:
                        title = str(state.get("title") or "")
                        if bool(state.get("challengePage")):
                            result["reason"] = (
                                f"CF 托管挑战未通过（{title or 'Just a moment'}）；"
                                "可配置支持托管挑战的打码平台（CapSolver / CapMonster / Captcha.run / YesCaptcha）+ 代理，或退回人工接管"
                            )
                        elif state.get("hasWidget") or state.get("cfMarkers"):
                            kind_name = str(state.get("captchaKind") or "Turnstile")
                            if provider:
                                result["reason"] = f"{kind_name} 未通过（打码平台未能完成验证）"
                            else:
                                result["reason"] = (
                                    f"{kind_name} 需要交互验证，未配置打码平台；"
                                    "可在设置中配置打码平台（CapSolver / 2Captcha / CapMonster / Captcha.run / YesCaptcha）或退回人工接管"
                                )
                        else:
                            result["reason"] = "等待人机验证超时"
                        _log_failure_diagnostics(log_fn, state=state, fallback_url=url)

                    try:
                        cookies = await context.cookies()
                        cookie_map = {
                            str(c.get("name")): str(c.get("value"))
                            for c in cookies
                            if c.get("name")
                        }
                        result["cookies"] = "; ".join(
                            f"{k}={v}" for k, v in cookie_map.items()
                        )
                        result["cf_clearance"] = cookie_map.get("cf_clearance", "")
                    except Exception:
                        pass
                    try:
                        final_state = await page.evaluate(_STATE_JS)
                        if isinstance(final_state, dict):
                            result["final_url"] = str(final_state.get("url") or url)
                            result["page_text"] = str(final_state.get("bodyText") or "")
                    except Exception:
                        pass
                except Exception as exc:
                    result["reason"] = f"内置浏览器自动过验证异常: {exc}"
                finally:
                    try:
                        if context is not None:
                            await context.close()
                    except Exception:
                        pass
                    try:
                        if browser is not None:
                            await browser.close()
                    except Exception:
                        pass
    except Exception as exc:
        result["reason"] = f"内置浏览器自动过验证初始化失败: {exc}"
    return result
