import pytest
from starlette.requests import Request
from backend.core.rate_limit import InMemoryRateLimiter, get_client_identifier


def test_rate_limiter_basic():
    limiter = InMemoryRateLimiter()
    # 3 hits allowed
    for _ in range(3):
        limiter.hit(scope="test_scope", key="key1", max_attempts=3, window_seconds=10, block_seconds=60, detail="Rate limit exceeded")

    # 4th hit should trigger 429
    with pytest.raises(Exception) as exc_info:
        limiter.hit(scope="test_scope", key="key1", max_attempts=3, window_seconds=10, block_seconds=60, detail="Rate limit exceeded")
    assert exc_info.value.status_code == 429


def test_rate_limiter_reset():
    limiter = InMemoryRateLimiter()
    limiter.hit(scope="test_scope", key="key1", max_attempts=1, window_seconds=10, block_seconds=60, detail="Rate limit exceeded")
    limiter.reset("test_scope", "key1")
    # should succeed again
    limiter.hit(scope="test_scope", key="key1", max_attempts=1, window_seconds=10, block_seconds=60, detail="Rate limit exceeded")


def test_get_client_identifier_ip_sanitization(monkeypatch):
    # By default (APP_TRUST_PROXY_HEADERS=false), proxy headers are ignored to prevent IP spoofing
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "false")
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"203.0.113.195, 70.41.3.18")],
        "client": ("127.0.0.1", 12345),
    }
    assert get_client_identifier(Request(scope)) == "127.0.0.1"

    # When APP_TRUST_PROXY_HEADERS=true, parse rightmost non-proxy hop (not spoofable leftmost)
    monkeypatch.setenv("APP_TRUST_PROXY_HEADERS", "true")
    assert get_client_identifier(Request(scope)) == "70.41.3.18"

    # Spoofed leftmost + real client + trusted internal proxy hop -> returns real client
    scope_chain = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.2.3.4, 198.51.100.77, 10.0.0.5")],
        "client": ("127.0.0.1", 12345),
    }
    assert get_client_identifier(Request(scope_chain)) == "198.51.100.77"

    # Malicious injection in X-Forwarded-For falls back to X-Real-IP or client
    scope_spoofed = {
        "type": "http",
        "headers": [
            (b"x-forwarded-for", b"../../attacker' OR 1=1--"),
            (b"x-real-ip", b"198.51.100.4"),
        ],
        "client": ("127.0.0.1", 12345),
    }
    assert get_client_identifier(Request(scope_spoofed)) == "198.51.100.4"


def test_rate_limiter_check_blocked_does_not_consume_attempt():
    limiter = InMemoryRateLimiter()
    limiter.check_blocked(scope="s", key="k", detail="blocked")
    limiter.hit(scope="s", key="k", max_attempts=1, window_seconds=30, block_seconds=60, detail="blocked")
    # 1 hit reached max_attempts=1; next hit blocks
    with pytest.raises(Exception) as exc:
        limiter.hit(scope="s", key="k", max_attempts=1, window_seconds=30, block_seconds=60, detail="blocked")
    assert exc.value.status_code == 429
    # check_blocked must now raise 429 before any credential check
    with pytest.raises(Exception) as exc2:
        limiter.check_blocked(scope="s", key="k", detail="blocked")
    assert exc2.value.status_code == 429
