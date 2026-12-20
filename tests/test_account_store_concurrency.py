import asyncio
import concurrent.futures
import shutil
import tempfile
from pathlib import Path
import pytest
from backend.utils.tg_session import (
    set_account_profile,
    get_account_profile,
    get_account_status,
    list_account_names,
)
from backend.services.telegram import TelegramService


def test_concurrent_account_store_updates(monkeypatch):
    temp_dir = Path(tempfile.mkdtemp())
    try:
        store_file = temp_dir / "accounts.json"
        monkeypatch.setattr("backend.utils.tg_session._account_store_path", lambda: store_file)

        def worker(i):
            acc_name = f"account_{i % 5}"
            set_account_profile(acc_name, remark=f"remark_{i}", proxy=f"socks5://127.0.0.1:{1080 + i}")
            profile = get_account_profile(acc_name)
            assert profile is not None

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(worker, i) for i in range(50)]
            for f in concurrent.futures.as_completed(futures):
                f.result()

        names = list_account_names()
        assert len(names) == 5
        assert set(names) == {f"account_{i}" for i in range(5)}
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.mark.asyncio
async def test_check_account_status_persists_all_error_and_invalid_states(monkeypatch, tmp_path):
    store_file = tmp_path / "accounts.json"
    monkeypatch.setattr("backend.utils.tg_session._account_store_path", lambda: store_file)
    monkeypatch.setattr("backend.services.telegram.get_session_mode", lambda: "file")

    svc = TelegramService()
    monkeypatch.setattr(svc, "account_exists", lambda _name: True)

    class _FakeClient:
        def __init__(self, exc=None):
            self.exc = exc

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get_me(self):
            if self.exc is not None:
                raise self.exc
            return type("Me", (), {"id": 123456})()

    # 1. Timeout persists status='error'
    monkeypatch.setattr("tg_signer.core.get_client", lambda *a, **kw: _FakeClient(asyncio.TimeoutError()))
    res = await svc.check_account_status("acc_timeout")
    assert res["ok"] is False
    assert res["status"] == "error"
    persisted = get_account_status("acc_timeout")
    assert persisted["status"] == "error"
    assert persisted["needs_relogin"] is False
    assert persisted["message"]

    # 2. SESSION_REVOKED persists status='invalid' + needs_relogin=True
    monkeypatch.setattr("tg_signer.core.get_client", lambda *a, **kw: _FakeClient(RuntimeError("401 SESSION_REVOKED")))
    res = await svc.check_account_status("acc_revoked")
    assert res["ok"] is False
    assert res["status"] == "invalid"
    assert res["needs_relogin"] is True
    persisted = get_account_status("acc_revoked")
    assert persisted["status"] == "invalid"
    assert persisted["needs_relogin"] is True

    # 3. Generic error persists status='error'
    monkeypatch.setattr("tg_signer.core.get_client", lambda *a, **kw: _FakeClient(RuntimeError("Proxy rejected handshake")))
    res = await svc.check_account_status("acc_proxy_err")
    assert res["ok"] is False
    assert res["status"] == "error"
    persisted = get_account_status("acc_proxy_err")
    assert persisted["status"] == "error"
    assert "Proxy rejected handshake" in persisted["message"]

    # 4. Subsequent healthy check resets back to connected
    monkeypatch.setattr("tg_signer.core.get_client", lambda *a, **kw: _FakeClient(None))
    res = await svc.check_account_status("acc_proxy_err")
    assert res["ok"] is True
    assert res["status"] == "connected"
    persisted = get_account_status("acc_proxy_err")
    assert persisted["status"] == "connected"
    assert persisted["message"] == ""
