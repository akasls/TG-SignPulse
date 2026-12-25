"""Tests for Wave 11 optimizations: event-driven WS notifier, error summary, batch proxy clear, and accounts chats route."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from backend.services.workflow_modules.run_events import WorkflowRunNotifier
from backend.services.workflows import WorkflowService


@pytest.mark.asyncio
async def test_workflow_run_notifier_wakes_and_cleans_up():
    notifier = WorkflowRunNotifier()
    ev = notifier.subscribe("wf_test_1")
    assert not ev.is_set()

    async def _trigger():
        await asyncio.sleep(0.02)
        notifier.notify("wf_test_1")

    task = asyncio.create_task(_trigger())
    await asyncio.wait_for(ev.wait(), timeout=1.0)
    await task
    assert ev.is_set()

    notifier.unsubscribe("wf_test_1", ev)
    assert "wf_test_1" not in notifier._waiters


def test_workflow_last_run_exposes_redacted_error_summary():
    entry = {
        "run_id": "r1",
        "state": "finished",
        "success": False,
        "total_accounts": 1,
        "success_count": 0,
        "failed_count": 1,
        "account_results": [
            {
                "account_name": "acc1",
                "status": "failed",
                "error": "Bot token 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef123 rejected",
            }
        ],
        "logs": [],
    }
    summary = WorkflowService._build_history_summary(entry)
    assert summary is not None
    err = summary.get("error_summary") or ""
    assert err.startswith("acc1: ")
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in err

    ok_summary = WorkflowService._build_history_summary(
        {"run_id": "r2", "state": "finished", "success": True, "account_results": []}
    )
    assert ok_summary is not None
    assert ok_summary.get("error_summary") is None


def test_clear_assigned_proxies_and_route(monkeypatch):
    from backend.api.routes import proxies as proxies_route
    from backend.core.auth import get_current_user
    from backend.main import app
    from backend.services import proxy_pool

    store = {"acc1": "http://1.2.3.4:8080", "acc2": "http://5.6.7.8:8080", "acc3": ""}

    monkeypatch.setattr(proxy_pool, "list_account_names", lambda: list(store.keys()))
    monkeypatch.setattr(proxy_pool, "get_account_proxy", lambda name: store.get(name, ""))

    def _fake_set(name, proxy=""):
        store[name] = proxy

    monkeypatch.setattr(proxy_pool, "set_account_profile", _fake_set)

    # Clear only acc1
    res = proxy_pool.clear_assigned_proxies(["acc1", "acc3"])
    assert res["cleared_count"] == 1
    assert res["accounts"] == ["acc1"]
    assert store["acc1"] == ""
    assert store["acc2"] == "http://5.6.7.8:8080"

    # Also verify HTTP route
    fake_user = MagicMock(id=1, username="admin")
    app.dependency_overrides[get_current_user] = lambda: fake_user
    try:
        client = TestClient(app)
        resp = client.post("/api/proxies/clear-assign", json={"account_names": ["acc2"]})
        assert resp.status_code == 200
        assert resp.json()["cleared_count"] == 1
        assert store["acc2"] == ""
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    del proxies_route


def test_accounts_chats_route_mounted_and_maps_invalid_session():
    from backend.core.auth import get_current_user
    from backend.main import app

    fake_user = MagicMock(id=1, username="admin")
    app.dependency_overrides[get_current_user] = lambda: fake_user
    try:
        client = TestClient(app)
        mock_svc = MagicMock()
        mock_svc.get_account_chats = AsyncMock(
            return_value=[{"id": 123, "title": "Demo Bot", "type": "bot"}]
        )
        with patch("backend.services.sign_tasks.get_sign_task_service", return_value=mock_svc):
            r_ok = client.get("/api/accounts/demo_acc/chats")
            assert r_ok.status_code == 200
            assert r_ok.json()[0]["title"] == "Demo Bot"

        mock_svc.get_account_chats = AsyncMock(side_effect=ValueError("账号登录已失效"))
        with patch("backend.services.sign_tasks.get_sign_task_service", return_value=mock_svc):
            r_err = client.get("/api/accounts/demo_acc/chats")
            assert r_err.status_code == 409
            assert r_err.json()["code"] == "ACCOUNT_SESSION_INVALID"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
