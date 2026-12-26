"""Structured logging helpers and automatic secret redaction filter."""

from __future__ import annotations

import logging
import re

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Bearer JWT or opaque tokens
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+", re.IGNORECASE), r"\1[REDACTED_JWT]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-_.=]{20,}", re.IGNORECASE), r"\1[REDACTED_TOKEN]"),
    # TG-SignPulse Agent / MCP API keys
    (re.compile(r"\btgsp_[A-Za-z0-9\-_]{16,}\b"), "tgsp_[REDACTED_AGENT_KEY]"),
    # Fernet encrypted secrets at rest
    (re.compile(r"enc:v1:[A-Za-z0-9\-_=]{16,}"), "enc:v1:[REDACTED]"),
    # Telegram Bot API tokens (e.g. 123456789:AAH...)
    (re.compile(r"\b(\d{6,12}:)[A-Za-z0-9_-]{25,}\b"), r"\1[REDACTED_BOT_TOKEN]"),
    # OpenAI-style API keys (sk-..., sk-proj-...)
    (re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9\-_]{16,}\b"), "sk-[REDACTED_API_KEY]"),
    # Proxy / URL embedded credentials (http://user:pass@host)
    (re.compile(r"((?:https?|socks5h?|socks4)://[^/\s:@]+:)[^@\s/]+(@)", re.IGNORECASE), r"\1[REDACTED]\2"),
    # Webhook secret path segments (/api/workflows/webhook/<wf_id>/<secret>)
    (re.compile(r"(/api/workflows/webhook/[^/\s]+/)[A-Za-z0-9\-_]{12,}"), r"\1[REDACTED_SECRET]"),
    # Telegram Mini App signed initData / tgWebAppData
    (re.compile(r"((?:tgWebAppData|initData)=)[^&#\s\"']+", re.IGNORECASE), r"\1[REDACTED_INIT_DATA]"),
    # CAPTCHA / API key / token query parameters
    (re.compile(r"([?&](?:key|api_key|apikey|clientKey|token|access_token|bot_token|secret|password|auth)=)[^&#\s\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    # Sensitive header values in logs (preserve already-specific redacted markers)
    (re.compile(r"((?:Authorization\s*:\s*Basic|X-API-Key\s*:|Proxy-Authorization\s*:|Cookie\s*:)\s*)(?!(?:tgsp_|sk-)?\[REDACTED)[^\s,;\"']+", re.IGNORECASE), r"\1[REDACTED]"),
    # JSON / Python-dict credential / secret fields (preserve already-specific redacted markers)
    (re.compile(r"([\"'](?:clientKey|apiKey|api_key|api_hash|session_string|telegram_bot_token|webhook_secret|totp_secret|password|phone_code_hash)[\"']\s*:\s*[\"'])(?!(?:tgsp_|sk-|enc:v1:)?\[REDACTED)[^\"']+([\"'])", re.IGNORECASE), r"\1[REDACTED]\2"),
)


def redact_sensitive_text(text: str) -> str:
    """Mask tokens, API keys, proxy passwords, and webhook secrets in log text."""
    if not text:
        return text
    out = str(text)
    for pattern, repl in _REDACTION_PATTERNS:
        out = pattern.sub(repl, out)
    return out


class SecretRedactionFilter(logging.Filter):
    """Logging filter that scrubs sensitive credentials from messages and tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_sensitive_text(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
            if record.exc_info and not record.exc_text:
                import traceback

                record.exc_text = "".join(traceback.format_exception(*record.exc_info))
            if record.exc_text:
                record.exc_text = redact_sensitive_text(record.exc_text)
        except Exception:
            pass
        return True


def install_log_redaction() -> None:
    """Attach a single SecretRedactionFilter instance to root, backend, and uvicorn loggers."""
    target_names = ("", "backend", "uvicorn", "uvicorn.access", "uvicorn.error", "tg_signer")
    for name in target_names:
        lg = logging.getLogger(name)
        if not any(isinstance(f, SecretRedactionFilter) for f in lg.filters):
            lg.addFilter(SecretRedactionFilter())
        for handler in lg.handlers:
            if not any(isinstance(f, SecretRedactionFilter) for f in handler.filters):
                handler.addFilter(SecretRedactionFilter())
