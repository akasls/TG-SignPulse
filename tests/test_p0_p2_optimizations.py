from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.api.routes import events as events_mod
from backend.services.workflow_modules.history_cache import BoundedLRUCache
from backend.services.workflows import WorkflowService


def test_p0_deployment_configs_hardened():
    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    docker_wf = (root / ".github" / "workflows" / "docker.yml").read_text(encoding="utf-8")

    assert "ARG INSTALL_BROWSER=false" in dockerfile
    assert "playwright install --with-deps chromium" in dockerfile
    assert "--forwarded-allow-ips=" in dockerfile
    assert "APP_BLOCK_PRIVATE_WEBHOOKS: ${APP_BLOCK_PRIVATE_WEBHOOKS:-true}" in compose
    assert "tg-signpulse-browser:" in compose
    assert "APP_BLOCK_PRIVATE_WEBHOOKS=true" in env_example
    assert "WORKFLOW_MAX_CONCURRENT_RUNS=2" in env_example
    assert "WEBAPP_BROWSER_CONCURRENCY=1" in env_example
    assert "build-and-push-browser:" in docker_wf
    assert "INSTALL_BROWSER=true" in docker_wf


def test_bounded_lru_cache_eviction_and_touch():
    cache: BoundedLRUCache[str, int] = BoundedLRUCache(max_size=2)
    cache.put("a", 1)
    cache.put("b", 2)
    assert cache.get_touch("a") == 1
    cache.put("c", 3)
    assert "a" in cache and "c" in cache and "b" not in cache
    assert len(cache) == 2


@pytest.mark.asyncio
async def test_workflow_sse_broadcast_drops_oldest_when_full():
    events_mod._WORKFLOW_SUBSCRIBERS.clear()
    q: asyncio.Queue = asyncio.Queue(maxsize=2)
    events_mod._WORKFLOW_SUBSCRIBER_LOOPS[q] = asyncio.get_running_loop()
    events_mod._WORKFLOW_SUBSCRIBERS.add(q)
    try:
        for i in range(4):
            events_mod.notify_workflow_event(
                {"type": "workflow_status", "workflow_id": f"wf_{i}", "state": "running"}
            )
        items = [q.get_nowait(), q.get_nowait()]
        assert [it["workflow_id"] for it in items] == ["wf_2", "wf_3"]
    finally:
        events_mod._WORKFLOW_SUBSCRIBERS.discard(q)
        events_mod._WORKFLOW_SUBSCRIBER_LOOPS.pop(q, None)


@pytest.mark.asyncio
async def test_workflow_sse_endpoint_auth_and_subscriber_cap(monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request

    scope = {"type": "http", "method": "GET", "path": "/api/events/workflows", "headers": []}

    async def _receive():
        return {"type": "http.disconnect"}

    req = Request(scope, _receive)
    dummy_user = object()

    events_mod._WORKFLOW_SUBSCRIBERS.clear()
    # Cap enforcement -> 429
    dummies = [asyncio.Queue() for _ in range(events_mod._MAX_WORKFLOW_SUBSCRIBERS)]
    events_mod._WORKFLOW_SUBSCRIBERS.update(dummies)
    try:
        with pytest.raises(HTTPException) as exc_info:
            await events_mod.workflow_events(req, current_user=dummy_user)
        assert exc_info.value.status_code == 429
    finally:
        events_mod._WORKFLOW_SUBSCRIBERS.clear()

    # Streaming response emits connected comment and cleans up subscriber
    resp = await events_mod.workflow_events(req, current_user=dummy_user)
    assert resp.media_type == "text/event-stream"
    assert resp.headers.get("X-Accel-Buffering") == "no"
    chunks = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk)
        break
    await resp.body_iterator.aclose()
    assert b"connected" in chunks[0]
    assert len(events_mod._WORKFLOW_SUBSCRIBERS) == 0


@pytest.mark.asyncio
async def test_workflow_service_emits_sse_lifecycle_events(monkeypatch):
    emitted: list[dict] = []
    monkeypatch.setattr(events_mod, "notify_workflow_event", emitted.append)

    svc = WorkflowService()
    svc._max_concurrent_runs = 1
    gate = asyncio.Event()

    async def fake_execute_for_account(
        *, account_name, workflow, steps, log_fn, extra_vars=None, step_callback=None
    ):
        await gate.wait()
        return True, "", len(steps), "ok"

    monkeypatch.setattr(svc, "_resolve_execution_accounts", lambda wf, accs: ["acc1"])
    monkeypatch.setattr(svc, "_execute_for_account", fake_execute_for_account)

    wf1 = svc.create_workflow(name="sse-wf-1", target_bots=["me"], steps=[{"type": "wait", "seconds": "0"}])
    wf2 = svc.create_workflow(name="sse-wf-2", target_bots=["me"], steps=[{"type": "wait", "seconds": "0"}])

    await svc.start_workflow_run(wf1["id"])
    await svc.start_workflow_run(wf2["id"])
    await asyncio.sleep(0.05)

    # Cancel queued wf2 immediately
    await svc.stop_workflow_run(wf2["id"])

    gate.set()
    t1 = svc._active_tasks.get(wf1["id"])
    if t1 is not None:
        await t1

    wf1_states = [e["state"] for e in emitted if e["workflow_id"] == wf1["id"]]
    wf2_states = [e["state"] for e in emitted if e["workflow_id"] == wf2["id"]]
    assert "running" in wf1_states and "finished" in wf1_states
    assert "queued" in wf2_states and "cancelled" in wf2_states
    assert all(json.dumps(e) for e in emitted)


def test_log_redaction_scrubs_webapp_initdata_and_captcha_keys():
    from backend.core.logging_utils import redact_sensitive_text

    raw = (
        "https://mini.example.com/app#tgWebAppData=query_id%3DABC%26hash%3Ddeadbeef&tgWebAppVersion=9.1 "
        "initData=user%3D123%26hash%3Dxyz "
        "https://api.2captcha.com/res.php?key=SECRET_KEY_12345&action=get "
        '{"clientKey": "CAP_SECRET_999", "taskId": 1}'
    )
    scrubbed = redact_sensitive_text(raw)
    assert "query_id%3DABC" not in scrubbed
    assert "user%3D123" not in scrubbed
    assert "SECRET_KEY_12345" not in scrubbed
    assert "CAP_SECRET_999" not in scrubbed
    assert "[REDACTED_INIT_DATA]" in scrubbed
    assert "[REDACTED]" in scrubbed


def test_rebuild_workflow_history_index_and_disaster_backup_zip(tmp_path):
    import io
    import zipfile

    from fastapi.testclient import TestClient

    from backend.core.auth import create_access_token
    from backend.core.database import get_session_local
    from backend.main import app
    from backend.models.user import User
    from backend.models.workflow_history import WorkflowRunHistory
    from backend.services.workflow_modules.history_index import rebuild_workflow_history_index

    hist_dir = tmp_path / "history"
    hist_dir.mkdir()
    (hist_dir / "wf_rebuild_1.json").write_text(
        json.dumps(
            [
                {
                    "run_id": "r_reb_1",
                    "state": "finished",
                    "success": True,
                    "finished_at": "2026-12-22T01:00:00+00:00",
                    "account_results": [
                        {
                            "account_name": "acc_reb",
                            "status": "success",
                            "extracted": "42",
                            "finished_at": "2026-12-22T01:00:00+00:00",
                        }
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    (hist_dir / "wf_corrupt.json").write_text("{not-json", encoding="utf-8")

    count = rebuild_workflow_history_index(hist_dir, {"wf_rebuild_1": "Rebuild Task"})
    assert count == 1
    with get_session_local()() as db:
        rows = db.query(WorkflowRunHistory).all()
        assert len(rows) == 1
        assert rows[0].workflow_id == "wf_rebuild_1"
        assert rows[0].workflow_name == "Rebuild Task"
        assert rows[0].extracted == "42"

        admin = db.query(User).first()
        if not admin:
            from backend.core.security import hash_password

            admin = User(username="dr_admin", password_hash=hash_password("StrongPass!123"))
            db.add(admin)
            db.commit()
            db.refresh(admin)
        tok = create_access_token(
            {"sub": admin.username, "tv": int(getattr(admin, "token_version", 0) or 0)}
        )

    client = TestClient(app)
    res = client.get(
        "/api/config/disaster-backup/download",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert res.status_code == 200
    assert res.headers.get("content-type", "").startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(res.content), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "config_export.json" in names
        assert not any(n.endswith(".session") for n in names)
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["redacted"] is False
        assert manifest["contains_db_snapshot"] is ("db.sqlite" in names)
        assert manifest["excludes_sessions"] is True

    reb_res = client.post(
        "/api/config/db-backups/rebuild-index",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert reb_res.status_code == 200
    assert reb_res.json()["success"] is True


def test_slow_request_warning_logged(monkeypatch, caplog):
    import logging

    from fastapi.testclient import TestClient

    from backend.main import app

    monkeypatch.setenv("APP_SLOW_REQUEST_MS", "0")
    client = TestClient(app)
    with caplog.at_level(logging.WARNING, logger="backend.perf"):
        res = client.get("/healthz")
    assert res.status_code == 200
    assert any("Slow request GET /healthz" in rec.message for rec in caplog.records)
