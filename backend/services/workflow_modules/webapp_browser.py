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
import json
import os
import re
import sys
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional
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
    extract_json_path,
    is_safe_outbound_url,  # noqa: F401
    is_safe_outbound_url_async,
    is_safe_proxy_host_async,
    safe_fetch_bounded,
    sanitize_var_name,
)

_BROWSER_SEMAPHORE: Optional[asyncio.Semaphore] = None
_BROWSER_SEMAPHORE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BROWSER_SEMAPHORE_LIMIT: int = 0


def _resolve_browser_concurrency() -> int:
    raw = str(os.getenv("WEBAPP_BROWSER_CONCURRENCY", "1") or "1").strip()
    try:
        val = int(raw)
    except ValueError:
        val = 1
    return max(1, min(val, 4))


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

  const proxyCache = typeof WeakMap === 'function' ? new WeakMap() : null;

  const makeCaptchaProxy = (target, kind) => {
    if (!target || (typeof target !== 'object' && typeof target !== 'function')) { return target; }
    if (proxyCache && proxyCache.has(target)) { return proxyCache.get(target); }
    const injKey = kind === 'recaptcha' ? '__tgRecaptchaInjectedToken' : (kind === 'hcaptcha' ? '__tgHcaptchaInjectedToken' : '__tgCfInjectedToken');
    const tokKey = kind === 'recaptcha' ? '__tgRecaptchaToken' : (kind === 'hcaptcha' ? '__tgHcaptchaToken' : '__tgCfToken');
    const captureFn = kind === 'turnstile'
      ? captureTurnstileParams
      : (c, o) => captureGenericWidget(kind, c, o);
    try {
      const proxied = new Proxy({}, {
        get(_empty, prop) {
          if (prop === 'render' || (kind === 'turnstile' && prop === 'execute')) {
            const orig = Reflect.get(target, prop, target);
            return function () {
              try { captureFn(arguments[0], arguments[1]); } catch (e) {}
              if (typeof orig === 'function') { return orig.apply(target, arguments); }
              return undefined;
            };
          }
          if (prop === 'getResponse') {
            const orig = Reflect.get(target, prop, target);
            return function () {
              if (window[injKey]) { return window[injKey]; }
              if (typeof orig === 'function') { return orig.apply(target, arguments); }
              return window[tokKey] || '';
            };
          }
          const val = Reflect.get(target, prop, target);
          return typeof val === 'function' ? val.bind(target) : val;
        },
        set(_empty, prop, val) {
          try { target[prop] = val; } catch (e) {}
          return true;
        },
        has(_empty, prop) {
          return prop in target;
        },
        ownKeys() {
          return Reflect.ownKeys(target);
        },
        getOwnPropertyDescriptor(_empty, prop) {
          const d = Object.getOwnPropertyDescriptor(target, prop);
          return d ? Object.assign({}, d, { configurable: true }) : undefined;
        }
      });
      if (proxyCache) {
        proxyCache.set(target, proxied);
        proxyCache.set(proxied, proxied);
      }
      return proxied;
    } catch (e) {
      return target;
    }
  };

  const hookTurnstile = (ts) => makeCaptchaProxy(ts, 'turnstile');
  const hookRecaptcha = (gr) => makeCaptchaProxy(gr, 'recaptcha');
  const hookHcaptcha = (hc) => makeCaptchaProxy(hc, 'hcaptcha');

  const hookByProp = (prop, val) => {
    if (prop === 'turnstile') { return hookTurnstile(val); }
    if (prop === 'grecaptcha') { return hookRecaptcha(val); }
    if (prop === 'hcaptcha') { return hookHcaptcha(val); }
    return val;
  };

  // Intercept Object.defineProperty(window, 'turnstile'|'grecaptcha'|'hcaptcha', ...)
  // so scripts that redefine window.turnstile via defineProperty cannot bypass our Proxy hook.
  try {
    const origDefineProperty = Object.defineProperty;
    Object.defineProperty = function (obj, prop, descriptor) {
      if (
        obj === window &&
        (prop === 'turnstile' || prop === 'grecaptcha' || prop === 'hcaptcha') &&
        descriptor &&
        typeof descriptor === 'object'
      ) {
        const nextDesc = Object.assign({}, descriptor);
        if ('value' in nextDesc && nextDesc.value) {
          nextDesc.value = hookByProp(prop, nextDesc.value);
        } else if (typeof nextDesc.get === 'function') {
          const origGet = nextDesc.get;
          nextDesc.get = function () {
            return hookByProp(prop, origGet.apply(this, arguments));
          };
        }
        return origDefineProperty.call(this, obj, prop, nextDesc);
      }
      return origDefineProperty.call(this, obj, prop, descriptor);
    };
  } catch (e) {}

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

_INSTALL_TURNSTILE_STUB_JS = r"""
() => {
  if (window.turnstile) { return false; }
  window.__tgCfStubInstalled = true;
  window.turnstile = {
    render: function () { return 'tg-stub-widget'; },
    execute: function () { return undefined; },
    reset: function () { return undefined; },
    remove: function () { return undefined; },
    getResponse: function () {
      return window.__tgCfInjectedToken || window.__tgCfToken || '';
    },
    isExpired: function () { return false; },
    ready: function (cb) {
      if (typeof cb === 'function') {
        try { cb(); } catch (e) {}
      }
    }
  };
  return true;
}
"""

_BLOCKED_TELEMETRY_RE = re.compile(
    r"(?:cloudflareinsights\.com|google-analytics\.com|googletagmanager\.com)",
    flags=re.I,
)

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

    # Inline JS literal fallback for Turnstile sitekey (e.g. sitekey: "0x4AAAAAAA...")
    m_js_cf = re.search(
        r"""(?:sitekey|site_key|siteKey|turnstileKey|turnstile_key|turnstileSiteKey|turnstile_site_key|cfSiteKey|cf_sitekey|cf_site_key)\s*["']?\s*[:=]\s*["'](0x[0-9A-Za-z_-]{10,})["']""",
        text,
        flags=re.I,
    )
    if m_js_cf:
        return {"kind": "turnstile", "sitekey": m_js_cf.group(1), "challenge_page": challenge_page}

    # Generic Cloudflare Turnstile sitekey literal fallback (0x4AAAAAAA...) when Turnstile markers exist
    if "turnstile" in lower or "challenges.cloudflare.com" in lower or text.lstrip().startswith("{"):
        m_any_cf = re.search(r"""["'](0x4[0-9A-Za-z_-]{16,40})["']""", text)
        if m_any_cf:
            return {"kind": "turnstile", "sitekey": m_any_cf.group(1), "challenge_page": challenge_page}

    if challenge_page:
        return {"kind": "turnstile", "sitekey": "", "challenge_page": True}
    return {"kind": "", "sitekey": "", "challenge_page": False}


def _extract_sitekey_from_frames(page: Any) -> Dict[str, str]:
    """Scan Playwright page.frames (including closed Shadow DOM iframes) for CAPTCHA sitekeys."""
    for frame in getattr(page, "frames", []) or []:
        try:
            f_url = str(getattr(frame, "url", "") or "")
        except Exception:
            continue
        if not f_url:
            continue
        if "challenges.cloudflare.com" in f_url:
            m_cf = re.search(r"/(0x[0-9A-Za-z_-]{10,})(?:/|$|\?)", f_url)
            if m_cf:
                return {"kind": "turnstile", "sitekey": m_cf.group(1)}
        if "recaptcha/api2/anchor" in f_url or "recaptcha/enterprise/anchor" in f_url:
            m_rc = re.search(r"[?&]k=([^&#]+)", f_url)
            if m_rc:
                return {"kind": "recaptcha", "sitekey": m_rc.group(1)}
        if "hcaptcha.com" in f_url:
            m_hc = re.search(r"sitekey=([^&#]+)", f_url)
            if m_hc:
                return {"kind": "hcaptcha", "sitekey": m_hc.group(1)}
    return {"kind": "", "sitekey": ""}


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
            "未配置打码平台或缺少 API Key；"
            "请在「系统设置 → 小程序人机验证」配置打码平台"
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
            "小程序静态页面中未解析到可纯 API 求解的验证码参数（可能是 JS 动态渲染页面）"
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


async def _run_webapp_actions(
    page: Any,
    actions: List[Dict[str, Any]],
    *,
    api_responses: Optional[Any] = None,
    log_fn: Callable[[str], None],
) -> Dict[str, str]:
    """Execute ordered post-verification Mini App actions (bounded to 10 steps)."""
    extracted: Dict[str, str] = {}
    if not actions:
        return extracted
    for idx, act in enumerate(actions[:10], start=1):
        if not isinstance(act, dict):
            continue
        act_type = str(act.get("type") or "").strip().lower()
        val = str(act.get("value") or "").strip()
        json_path = str(act.get("json_path") or "").strip()
        save_as = sanitize_var_name(act.get("save_as"), default="")
        optional = bool(act.get("optional", True))
        try:
            if act_type == "wait":
                try:
                    sec = float(val or 1.0)
                except ValueError:
                    sec = 1.0
                sec = max(0.1, min(sec, 15.0))
                await asyncio.sleep(sec)
                log_fn(f"小程序动作 {idx}: 等待 {sec:g}s")
            elif act_type == "click_text":
                if not val:
                    continue
                clicked = False
                for strategy in (
                    lambda v=val: page.get_by_role("button", name=v).first,
                    lambda v=val: page.get_by_text(v, exact=False).first,
                ):
                    try:
                        loc = strategy()
                        if await loc.count():
                            await loc.click(timeout=5000)
                            clicked = True
                            break
                    except Exception:
                        continue
                if not clicked:
                    raise RuntimeError(f"未找到文本按钮「{val}」")
                log_fn(f"小程序动作 {idx}: 已点击「{val}」✓")
                try:
                    await page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                await asyncio.sleep(0.4)
            elif act_type == "click_selector":
                if not val:
                    continue
                loc = page.locator(val).first
                if not await loc.count():
                    raise RuntimeError(f"未找到选择器 [{val}]")
                await loc.click(timeout=5000)
                log_fn(f"小程序动作 {idx}: 已点击选择器 [{val}] ✓")
                try:
                    await page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                await asyncio.sleep(0.4)
            elif act_type == "extract_text":
                if val:
                    loc = page.locator(val).first
                    if not await loc.count():
                        raise RuntimeError(f"未找到提取选择器 [{val}]")
                    raw_txt = str(await loc.inner_text(timeout=4000) or "")
                else:
                    raw_txt = str(
                        await page.evaluate(
                            "() => (document.body && document.body.innerText) ? String(document.body.innerText) : ''"
                        )
                        or ""
                    )
                cleaned = re.sub(r"\s+", " ", raw_txt).strip()[:1000]
                if save_as:
                    extracted[save_as] = cleaned
                    log_fn(f"小程序动作 {idx}: 已提取文本 {{{save_as}}} = {cleaned[:60]}")
                else:
                    log_fn(f"小程序动作 {idx}: 已提取文本 {cleaned[:60]}")
            elif act_type == "extract_api_json":
                found_val = ""
                items = list(api_responses) if api_responses else []
                for resp_url, resp_data in reversed(items):
                    if val and val.lower() not in str(resp_url).lower():
                        continue
                    if json_path:
                        found_val = str(extract_json_path(resp_data, json_path) or "").strip()
                    else:
                        found_val = json.dumps(resp_data, ensure_ascii=False)[:1000]
                    if found_val:
                        break
                if not found_val:
                    raise RuntimeError(f"未在接口响应中匹配到「{val or '*'}」{f' ({json_path})' if json_path else ''}")
                if save_as:
                    extracted[save_as] = found_val[:1000]
                    log_fn(f"小程序动作 {idx}: 已提取 API JSON {{{save_as}}} = {found_val[:60]}")
        except Exception as exc:
            if optional:
                log_fn(f"小程序可选动作 {idx} ({act_type}) 跳过: {exc}")
            else:
                raise RuntimeError(f"小程序动作 {idx} ({act_type}) 失败: {exc}") from exc
    return extracted


def _log_failure_diagnostics(
    log_fn: Callable[[str], None],
    *,
    state: Dict[str, Any],
    fallback_url: str,
    frames: Optional[list[str]] = None,
    dom_hints: Optional[str] = None,
    page_errors: Optional[list[str]] = None,
    cf_failed_errors: Optional[list[str]] = None,
) -> None:
    raw_url = str(state.get("url") or fallback_url).split("#", 1)[0].split("?", 1)[0]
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
    flags = (
        f"hasTurnstile={bool(state.get('hasTurnstile'))} "
        f"hasWidget={bool(state.get('hasWidget'))} "
        f"hasCb={bool(state.get('hasCallback'))}"
    )
    log_fn(
        f"排障诊断: url={raw_url} | title={title} | type={kind} | sitekey={masked_key} | {flags} | 页面摘要={excerpt}"
    )
    if frames:
        log_fn(f"排障诊断(frames): {' ; '.join(frames[:4])}")
    if dom_hints:
        log_fn(f"排障诊断(DOM): {dom_hints[:320]}")
    if page_errors:
        log_fn(f"排障诊断(JS异常): {' ; '.join(page_errors[:3])}")
    if cf_failed_errors:
        log_fn(f"排障诊断(请求失败): {' ; '.join(cf_failed_errors[:3])}")


_BROWSER_IDLE_TTL_SECONDS = 60.0


class _SharedBrowserPool:
    """Reuses a single Chromium process across consecutive Mini App runs with isolated contexts."""

    def __init__(self, idle_ttl: float = _BROWSER_IDLE_TTL_SECONDS) -> None:
        self._idle_ttl = max(5.0, float(idle_ttl))
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._browser_loop: Optional[asyncio.AbstractEventLoop] = None
        self._playwright_cm: Any = None
        self._playwright: Any = None
        self._browser: Any = None
        self._proxy_key: Optional[tuple[Any, ...]] = None
        self._factory_id: Optional[int] = None
        self._active_contexts = 0
        self._idle_handle: Optional[asyncio.TimerHandle] = None
        self._close_task: Optional[asyncio.Task[Any]] = None

    def _ensure_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    def _cancel_idle(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    @staticmethod
    def _make_proxy_key(proxy_cfg: Optional[Dict[str, Any]]) -> Optional[tuple[Any, ...]]:
        if not proxy_cfg:
            return None
        return tuple(sorted((str(k), str(v)) for k, v in proxy_cfg.items()))

    async def _close_unlocked(self) -> None:
        self._cancel_idle()
        browser = self._browser
        cm = self._playwright_cm
        prev_loop = self._browser_loop
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        same_loop = bool(prev_loop is not None and prev_loop is cur_loop)
        self._browser = None
        self._playwright = None
        self._playwright_cm = None
        self._browser_loop = None
        self._proxy_key = None
        self._factory_id = None
        if browser is not None and same_loop:
            try:
                await browser.close()
            except Exception:
                pass
        if cm is not None and same_loop:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass
        try:
            from backend.utils.memory import trim_memory

            trim_memory()
        except Exception:
            pass

    async def acquire(self, async_playwright_fn: Any, proxy_cfg: Optional[Dict[str, Any]]) -> Any:
        loop = asyncio.get_running_loop()
        lock = self._ensure_lock()
        desired_key = self._make_proxy_key(proxy_cfg)
        fid = id(async_playwright_fn)
        async with lock:
            self._cancel_idle()
            same_loop = self._browser_loop is loop
            connected = bool(
                same_loop
                and self._browser is not None
                and getattr(self._browser, "is_connected", lambda: True)()
            )
            if (
                not connected
                or not same_loop
                or self._proxy_key != desired_key
                or self._factory_id != fid
            ):
                await self._close_unlocked()
                cm = async_playwright_fn()
                p = await cm.__aenter__()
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
                try:
                    browser = await p.chromium.launch(**launch_kwargs)
                except Exception:
                    try:
                        await cm.__aexit__(None, None, None)
                    except Exception:
                        pass
                    raise
                self._playwright_cm = cm
                self._playwright = p
                self._browser = browser
                self._browser_loop = loop
                self._proxy_key = desired_key
                self._factory_id = fid
            self._active_contexts += 1
            return self._browser

    async def release(self, browser: Any) -> None:
        lock = self._ensure_lock()
        async with lock:
            self._active_contexts = max(0, self._active_contexts - 1)
            if self._active_contexts == 0 and self._browser is browser:
                self._cancel_idle()
                loop = asyncio.get_running_loop()

                def _schedule_close() -> None:
                    self._idle_handle = None
                    if self._active_contexts == 0 and self._browser is not None:
                        self._close_task = loop.create_task(self.close())

                self._idle_handle = loop.call_later(self._idle_ttl, _schedule_close)

    def session(self, async_playwright_fn: Any, proxy_cfg: Optional[Dict[str, Any]]):
        from contextlib import asynccontextmanager

        pool = self

        @asynccontextmanager
        async def _cm():
            browser = await pool.acquire(async_playwright_fn, proxy_cfg)
            try:
                yield browser
            finally:
                await pool.release(browser)

        return _cm()

    async def close(self) -> None:
        if self._lock is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._lock_loop is not loop:
            return
        async with self._lock:
            if self._active_contexts == 0:
                await self._close_unlocked()


_SHARED_BROWSER_POOL = _SharedBrowserPool()


async def close_shared_browser_pool() -> None:
    """Close the shared Playwright Chromium browser immediately (e.g., on app shutdown)."""
    await _SHARED_BROWSER_POOL.close()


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
    actions: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Open the signed Mini App URL and auto-pass Turnstile / reCAPTCHA v2 / hCaptcha.

    Returns a dict: ok, reason, token, cookies, cf_clearance, user_agent, final_url, page_text, extracted_vars.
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
        "extracted_vars": {},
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
            async with _SHARED_BROWSER_POOL.session(async_playwright, proxy_cfg) as browser:
                context = None
                page = None
                try:
                    ua = _desktop_chrome_ua(getattr(browser, "version", ""))
                    result["user_agent"] = ua
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 800},
                        locale="zh-CN",
                        timezone_id="Asia/Shanghai",
                        user_agent=ua,
                    )
                    await context.add_init_script(_CAPTCHA_HOOK_JS)
                    page = await context.new_page()

                    net_discovered: Dict[str, str] = {"kind": "", "sitekey": ""}
                    want_api_json = bool(
                        actions
                        and any(
                            isinstance(a, dict) and str(a.get("type") or "").lower() == "extract_api_json"
                            for a in actions
                        )
                    )
                    captured_api_json: deque[tuple[str, Any]] = deque(maxlen=30)
                    cf_failed_errors: list[str] = []
                    page_errors: list[str] = []
                    turnstile_script_failed = False
                    page_host = (urlparse(url).hostname or "").lower()
                    page_root = ".".join(page_host.split(".")[-2:]) if "." in page_host else page_host

                    def _on_request_failed(req: Any) -> None:
                        nonlocal turnstile_script_failed
                        try:
                            r_url = str(getattr(req, "url", "") or "")
                            failure = getattr(req, "failure", None)
                            if "challenges.cloudflare.com/turnstile/" in r_url.lower():
                                turnstile_script_failed = True
                            if len(cf_failed_errors) < 5:
                                cf_failed_errors.append(f"{r_url.split('#', 1)[0][:72]} ({failure or 'failed'})")
                        except Exception:
                            pass

                    def _on_page_error(err: Any) -> None:
                        try:
                            if len(page_errors) < 5:
                                page_errors.append(str(err)[:140])
                        except Exception:
                            pass

                    async def _inspect_json_response(resp: Any) -> None:
                        nonlocal turnstile_script_failed
                        try:
                            r_url = str(getattr(resp, "url", "") or "")
                            status = int(getattr(resp, "status", 0) or 0)
                            if "challenges.cloudflare.com/turnstile/" in r_url.lower() and status >= 400:
                                turnstile_script_failed = True
                                return
                        except Exception:
                            pass
                        if net_discovered.get("sitekey") and not want_api_json:
                            return
                        try:
                            r_url = str(getattr(resp, "url", "") or "")
                            if not net_discovered.get("sitekey") and "challenges.cloudflare.com" in r_url:
                                m_u = re.search(r"/(0x[0-9A-Za-z_-]{10,})(?:/|$|\?)", r_url)
                                if m_u:
                                    net_discovered["kind"] = "turnstile"
                                    net_discovered["sitekey"] = m_u.group(1)
                                    return
                            ctype = str((getattr(resp, "headers", None) or {}).get("content-type") or "").lower()
                            r_host = (urlparse(r_url).hostname or "").lower()
                            same_site = bool(page_root and (r_host == page_root or r_host.endswith(f".{page_root}")))
                            need_captcha_scan = not net_discovered.get("sitekey") and (
                                "json" in ctype or (same_site and ("javascript" in ctype or "html" in ctype))
                            )
                            need_api_capture = bool(want_api_json and "json" in ctype)
                            if not need_captcha_scan and not need_api_capture:
                                return
                            body_txt = await resp.text()
                            if not body_txt or len(body_txt) > 131072:
                                return
                            if need_api_capture and len(body_txt) <= 65536:
                                try:
                                    parsed_j = json.loads(body_txt)
                                    captured_api_json.append((r_url.split("#", 1)[0], parsed_j))
                                except Exception:
                                    pass
                            if net_discovered.get("sitekey"):
                                return
                            found = _extract_static_captcha_from_html(body_txt)
                            if found.get("sitekey"):
                                net_discovered["kind"] = str(found.get("kind") or "turnstile")
                                net_discovered["sitekey"] = str(found["sitekey"])
                        except Exception:
                            pass

                    async def _ssrf_guard_route(route: Any) -> None:
                        try:
                            req = getattr(route, "request", None)
                            req_url = str(getattr(req, "url", "") or "").strip()
                            if not req_url or _BLOCKED_TELEMETRY_RE.search(req_url):
                                await route.abort()
                                return
                            low_url = req_url.lower()
                            if low_url.startswith(("data:", "blob:", "about:")):
                                await route.continue_()
                                return
                            if not low_url.startswith(("http://", "https://")):
                                await route.abort()
                                return
                            safe = await is_safe_outbound_url_async(req_url, block_private=True)
                            if not safe:
                                log_fn(f"内置浏览器已拦截非安全请求目标: {req_url.split('?', 1)[0][:120]}")
                                await route.abort()
                                return
                            await route.continue_()
                        except Exception:
                            try:
                                await route.abort()
                            except Exception:
                                pass

                    try:
                        await page.route("**/*", _ssrf_guard_route)
                    except Exception:
                        try:
                            await page.route(
                                _BLOCKED_TELEMETRY_RE,
                                lambda route: asyncio.create_task(route.abort()),
                            )
                        except Exception:
                            pass

                    try:
                        page.on("requestfailed", _on_request_failed)
                        page.on("pageerror", _on_page_error)
                        page.on("response", lambda resp: asyncio.create_task(_inspect_json_response(resp)))
                    except Exception:
                        pass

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
                    reloaded_once = False
                    html_fallback_checked = False
                    pending_token = ""
                    pending_kind = "turnstile"
                    pending_action = ""
                    stub_installed_at = 0.0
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
                            pending_action = ""
                            stub_installed_at = 0.0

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

                        if (
                            provider
                            and captcha_kind == "turnstile"
                            and cf_markers
                            and not challenge_page
                            and not bool(state.get("hasTurnstile"))
                            and not bool(state.get("hasCallback"))
                            and stub_installed_at == 0.0
                            and (
                                turnstile_script_failed
                                or bool(pending_token)
                                or (time.monotonic() - page_started) >= 4.0
                            )
                        ):
                            try:
                                installed = await page.evaluate(_INSTALL_TURNSTILE_STUB_JS)
                                if installed:
                                    stub_installed_at = time.monotonic()
                                    log_fn(
                                        "Cloudflare 验证组件未及时就绪，已注入回调代理以捕获参数并回填 token..."
                                    )
                                    await asyncio.sleep(0.45)
                                    continue
                            except Exception:
                                pass

                        if pending_token and state.get("hasCallback"):
                            cur_action = str(explicit_params.get("action") or "").strip()
                            if cur_action and cur_action != pending_action and solve_count < 3:
                                log_fn(
                                    f"捕获到页面 Turnstile action={cur_action}，将使用完整参数重新求解..."
                                )
                                pending_token = ""
                                pending_action = ""
                            else:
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
                                        pending_action = ""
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
                            baseline_done = int(state.get("netCompleted") or 0)
                            settle_start = time.monotonic()
                            settle_deadline = min(deadline, settle_start + 5.5)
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
                                    cur_pending = int(s_now.get("pending") or 0)
                                    cur_done = int(s_now.get("done") or 0)
                                    if (
                                        cur_pending == 0
                                        and elapsed_s >= 0.4
                                        and (cur_done > baseline_done or elapsed_s >= 2.0)
                                    ):
                                        break
                                await asyncio.sleep(0.25)
                            try:
                                await page.wait_for_load_state("networkidle", timeout=2000)
                            except Exception:
                                pass
                            post_body = ""
                            try:
                                post_body = str(
                                    await page.evaluate(
                                        "() => (document.body && document.body.innerText) ? String(document.body.innerText).replace(/\\s+/g, ' ').trim().slice(0, 600) : ''"
                                    )
                                    or ""
                                )
                            except Exception:
                                post_body = ""
                            post_low = post_body.lower()
                            if not closed_by_webapp and any(
                                cue in post_low
                                for cue in (
                                    "验证没有通过",
                                    "验证未通过",
                                    "the check did not pass",
                                    "验证暂不可用",
                                    "the check is unavailable",
                                )
                            ):
                                result["reason"] = f"小程序提交打码 token 后服务端返回未通过: {post_body[:120]}"
                                break
                            if not closed_by_webapp and any(
                                cue in post_body
                                for cue in ("输入图中的", "换一张", "个字符")
                            ):
                                result["reason"] = "页面为复合图形字符验证，Turnstile 回填后仍需图形字符输入，无法自动通过"
                                break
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
                        waiting_for_explicit_render = (
                            bool(provider)
                            and captcha_kind == "turnstile"
                            and not challenge_page
                            and not str(explicit_params.get("sitekey") or "").strip()
                            and (
                                (not script_ready and (time.monotonic() - page_started) < 4.5)
                                or (stub_installed_at > 0.0 and (time.monotonic() - stub_installed_at) < 1.2)
                            )
                        )
                        allow_fallback_sitekey = (
                            not waiting_for_explicit_render
                            and (script_ready or (time.monotonic() - page_started >= 3.0))
                        )
                        if not sitekey and allow_fallback_sitekey:
                            frame_found = _extract_sitekey_from_frames(page)
                            if frame_found.get("sitekey"):
                                sitekey = frame_found["sitekey"]
                                if frame_found.get("kind"):
                                    captcha_kind = frame_found["kind"]
                        if not sitekey and allow_fallback_sitekey and net_discovered.get("sitekey"):
                            sitekey = str(net_discovered["sitekey"]).strip()
                            if net_discovered.get("kind"):
                                captcha_kind = str(net_discovered["kind"])
                        if not sitekey and not html_fallback_checked and (time.monotonic() - page_started >= 4.0):
                            html_fallback_checked = True
                            try:
                                static_found = _extract_static_captcha_from_html(await page.content())
                                if static_found.get("sitekey"):
                                    sitekey = str(static_found["sitekey"]).strip()
                                    if static_found.get("kind"):
                                        captcha_kind = str(static_found["kind"])
                            except Exception:
                                pass

                        # Fast recovery / fast-fail when Turnstile widget failed to load or page has a custom image captcha
                        body_txt = str(state.get("bodyText") or "")
                        elapsed_page = time.monotonic() - page_started
                        has_custom_graphic_captcha = any(
                            g_cue in body_txt
                            for g_cue in ("输入图中的", "个字符", "换一张")
                        )
                        if has_custom_graphic_captcha and not challenge_page:
                            result["reason"] = "页面包含自定义图形字符验证码（复合验证），不支持打码平台自动求解"
                            break
                        if not sitekey and not challenge_page and solve_count == 0:
                            cf_load_failed = any(
                                err_cue in body_txt
                                for err_cue in (
                                    "验证组件加载失败",
                                    "cloudflare 验证组件加载失败",
                                    "turnstile failed",
                                    "请刷新重试",
                                )
                            )
                            if cf_load_failed and not reloaded_once and elapsed_page >= 6.0:
                                reloaded_once = True
                                html_fallback_checked = False
                                log_fn("检测到 Cloudflare 验证组件加载失败，自动刷新页面重试一次...")
                                try:
                                    await page.reload(wait_until="domcontentloaded", timeout=20000)
                                    await asyncio.sleep(1.5)
                                    continue
                                except Exception:
                                    pass
                            if elapsed_page >= 22.0 and cf_load_failed:
                                result["reason"] = "Cloudflare 验证组件加载失败（未获取到 sitekey）"
                                break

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
                        sig = (page_url, captcha_kind, sitekey, action, cdata, challenge_page)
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
                                            pending_action = ""
                                            log_fn(
                                                "打码 token 已回填到页面"
                                                f"（type={captcha_kind}, inputs={inject.get('inputs', 0)}, "
                                                f"callback={bool(inject.get('called'))}）"
                                            )
                                            await asyncio.sleep(1.0)
                                            continue
                                        pending_token = solved_token
                                        pending_kind = captcha_kind
                                        pending_action = action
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

                    if passed and actions:
                        try:
                            ext_vars = await _run_webapp_actions(
                                page,
                                actions,
                                api_responses=captured_api_json,
                                log_fn=log_fn,
                            )
                            if ext_vars:
                                result["extracted_vars"] = ext_vars
                        except Exception as act_exc:
                            passed = False
                            result["ok"] = False
                            result["reason"] = str(act_exc)

                    if not passed:
                        if not result.get("reason"):
                            title = str(state.get("title") or "")
                            if bool(state.get("challengePage")):
                                result["reason"] = (
                                    f"CF 托管挑战未通过（{title or 'Just a moment'}）；"
                                    "请检查打码平台（CapSolver / CapMonster / Captcha.run / YesCaptcha）与代理配置"
                                )
                            elif state.get("hasWidget") or state.get("cfMarkers"):
                                kind_name = str(state.get("captchaKind") or "Turnstile")
                                if provider:
                                    result["reason"] = f"{kind_name} 未通过（打码平台未能完成验证）"
                                else:
                                    result["reason"] = (
                                        f"{kind_name} 需要人机验证，未配置打码平台；"
                                        "请在设置中配置打码平台（CapSolver / 2Captcha / CapMonster / Captcha.run / YesCaptcha）"
                                    )
                            else:
                                result["reason"] = "等待人机验证超时"
                        diag_frames: list[str] = []
                        try:
                            for fr in getattr(page, "frames", []) or []:
                                fu = str(getattr(fr, "url", "") or "").split("#", 1)[0]
                                if fu and fu != (url.split("#", 1)[0]):
                                    diag_frames.append(fu[:110])
                        except Exception:
                            pass
                        dom_hints = ""
                        try:
                            dom_hints = str(
                                await page.evaluate(
                                    """() => {
                                      const parts = [];
                                      document.querySelectorAll('script[src]').forEach((s) => {
                                        const src = s.getAttribute('src') || '';
                                        if (/turnstile|captcha|cloudflare|altcha|geetest|telegram/i.test(src)) {
                                          parts.push('script:' + src.slice(0, 75));
                                        }
                                      });
                                      document.querySelectorAll('[data-sitekey],[class*="turnstile"],[class*="captcha"],[id*="turnstile"],[id*="captcha"],altcha-widget,iframe').forEach((el) => {
                                        const attrs = Array.from(el.attributes || [])
                                          .filter((a) => /^(id|class|src|data-|challengeurl)/i.test(a.name))
                                          .map((a) => a.name + '=' + String(a.value || '').slice(0, 40))
                                          .join(' ');
                                        parts.push('<' + el.tagName.toLowerCase() + ' ' + attrs + '>');
                                      });
                                      return parts.slice(0, 6).join(' | ');
                                    }"""
                                )
                                or ""
                            )
                        except Exception:
                            dom_hints = ""
                        _log_failure_diagnostics(
                            log_fn,
                            state=state,
                            fallback_url=url,
                            frames=diag_frames,
                            dom_hints=dom_hints,
                            page_errors=page_errors,
                            cf_failed_errors=cf_failed_errors,
                        )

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
    except Exception as exc:
        result["reason"] = f"内置浏览器自动过验证初始化失败: {exc}"
    return result
