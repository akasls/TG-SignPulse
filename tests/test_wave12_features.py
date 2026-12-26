from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.api.routes import proxies as proxies_route
from backend.api.routes import workflows as workflows_route
from backend.core.auth import get_current_user
from backend.core.database import Base, get_db
from backend.models.proxy_node import ProxyNode
from backend.services.proxy_pool import (
    _encrypt_proxy_url,
    check_proxy_node,
    compute_proxy_health,
    reassign_degraded_proxies,
    record_proxy_runtime_outcome,
)
from backend.services.workflow_modules.executor import WorkflowExecutorMixin
from backend.services.workflows import WorkflowService, normalize_step


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def test_proxy_health_scoring_and_reassign_degraded(monkeypatch):
    SessionLocal = _make_memory_db()
    db = SessionLocal()
    try:
        good_url = "http://127.0.0.1:8001"
        bad_url = "http://127.0.0.1:8002"
        good = ProxyNode(
            name="good",
            url=_encrypt_proxy_url(good_url),
            protocol="http",
            status="healthy",
            latency_ms=120,
            check_count=10,
            success_count=10,
            fail_count=0,
            flood_count=0,
            enabled=True,
        )
        bad = ProxyNode(
            name="bad",
            url=_encrypt_proxy_url(bad_url),
            protocol="http",
            status="dead",
            latency_ms=2000,
            check_count=5,
            success_count=1,
            fail_count=4,
            flood_count=3,
            enabled=True,
        )
        db.add_all([good, bad])
        db.commit()
        db.refresh(good)
        db.refresh(bad)

        g_score, g_rate, g_deg = compute_proxy_health(good)
        assert g_score == 100
        assert g_rate == 100
        assert g_deg is False

        b_score, b_rate, b_deg = compute_proxy_health(bad)
        assert b_score <= 15
        assert b_rate == 20
        assert b_deg is True

        # Check node increments counters
        async def _probe_ok(_url: str):
            return True, 180, "1.2.3.4", ""

        res = asyncio.run(check_proxy_node(db, good.id, probe_fn=_probe_ok))
        assert res is not None
        assert res["check_count"] == 11
        assert res["success_count"] == 11
        assert res["health_score"] == 100

        # Runtime outcome hook updates flood_count
        monkeypatch.setattr("backend.services.proxy_pool.get_session_local", lambda: SessionLocal)
        record_proxy_runtime_outcome(good_url, ok=False, flood_wait=True)
        db.refresh(good)
        assert good.flood_count == 1
        assert good.check_count == 12

        # Reassign accounts bound to degraded proxy onto healthy proxy
        assigned: dict[str, str] = {"acc_bad": bad_url, "acc_good": good_url}
        monkeypatch.setattr(
            "backend.services.proxy_pool._count_assigned_accounts",
            lambda: {bad_url: ["acc_bad"], good_url: ["acc_good"]},
        )
        monkeypatch.setattr(
            "backend.services.proxy_pool.set_account_profile",
            lambda name, proxy=None, **_kw: assigned.__setitem__(name, proxy or ""),
        )
        r_res = reassign_degraded_proxies(db)
        assert r_res["reassigned_count"] == 1
        assert r_res["affected_accounts"] == ["acc_bad"]
        assert assigned["acc_bad"] == good_url

        # Route mounting check
        app = FastAPI()
        app.include_router(proxies_route.router, prefix="/api/proxies")
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
        app.dependency_overrides[get_db] = lambda: db
        client = TestClient(app)
        resp = client.post("/api/proxies/reassign-degraded")
        assert resp.status_code == 200
        assert resp.json()["reassigned_count"] == 1
    finally:
        db.close()


def test_workflow_versioning_rollback_and_schedule_dry_run(tmp_path: Path, monkeypatch):
    fake_settings = SimpleNamespace(
        resolve_base_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        resolve_session_dir=lambda: tmp_path / "sessions",
    )
    monkeypatch.setattr("backend.services.workflows.get_settings", lambda: fake_settings)
    monkeypatch.setattr("backend.services.workflow_modules.versions.get_settings", lambda: fake_settings)

    svc = WorkflowService()
    wf = svc.create_workflow(
        name="Alpha",
        trigger_mode="daily",
        schedule_time="08:00",
        daily_times=["08:00", "20:00"],
        steps=[{"id": "s1", "type": "send_message", "text": "/v1"}],
    )
    wf2 = svc.create_workflow(
        name="Beta",
        trigger_mode="daily",
        schedule_time="08:00",
        steps=[{"id": "b1", "type": "send_message", "text": "/b1"}],
    )

    # Update records snapshot of v1
    updated = svc.update_workflow(
        wf["id"],
        name="Alpha v2",
        steps=[{"id": "s1", "type": "send_message", "text": "/v2"}],
    )
    assert updated is not None
    assert updated["name"] == "Alpha v2"

    # Second save records Alpha v2 (since latest snapshot was Alpha v1);
    # third identical save dedupes against latest snapshot (still 2 versions).
    svc.update_workflow(
        wf["id"],
        name="Alpha v2",
        steps=[{"id": "s1", "type": "send_message", "text": "/v2"}],
    )
    svc.update_workflow(
        wf["id"],
        name="Alpha v2",
        steps=[{"id": "s1", "type": "send_message", "text": "/v2"}],
    )
    versions = svc.list_workflow_versions(wf["id"])
    assert len(versions) == 2
    assert versions[-1]["name"] == "Alpha"
    assert versions[-1]["steps_count"] == 1

    # Modify to Alpha v3 so current state differs from latest snapshot, then rollback to Alpha v1
    svc.update_workflow(
        wf["id"],
        name="Alpha v3",
        steps=[{"id": "s1", "type": "send_message", "text": "/v3"}],
    )
    restored = svc.rollback_workflow_version(wf["id"], versions[-1]["version_id"])
    assert restored is not None
    assert restored["name"] == "Alpha"
    assert restored["steps"][0]["text"] == "/v1"
    versions_after = svc.list_workflow_versions(wf["id"])
    assert versions_after[0]["reason"] == "before_rollback"
    assert versions_after[0]["name"] == "Alpha v3"

    # Schedule overview includes multi-slot daily_times
    overview = svc.get_schedule_overview()
    assert overview["daily_count"] == 3
    assert len(overview["conflicts"]) >= 1

    # Stagger dry_run does NOT persist
    preview = svc.stagger_schedules(gap_minutes=10, dry_run=True)
    assert preview["dry_run"] is True
    assert preview["updated_count"] == 1
    assert svc.get_workflow(wf2["id"])["schedule_time"] == "08:00"

    # API route check for versions
    app = FastAPI()
    app.include_router(workflows_route.router, prefix="/api/workflows")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, username="admin")
    monkeypatch.setattr(workflows_route, "get_workflow_service", lambda: svc)

    async def _noop():
        return None

    monkeypatch.setattr(workflows_route, "_sync_all_runtime", _noop)
    client = TestClient(app)
    r_list = client.get(f"/api/workflows/{wf['id']}/versions")
    assert r_list.status_code == 200
    assert len(r_list.json()["items"]) == 3


def test_vote_poll_and_comment_post_normalization_and_execution():
    poll_step = normalize_step(
        {"type": "vote_poll", "option_text": "Yes", "option_index": 2, "strategy": "match_or_first"}
    )
    assert poll_step["type"] == "vote_poll"
    assert poll_step["option_text"] == "Yes"
    assert poll_step["option_index"] == 2

    comment_step = normalize_step(
        {"type": "comment_post", "text": "Nice!|Great!", "use_ai": False}
    )
    assert comment_step["type"] == "comment_post"
    assert comment_step["text"] == "Nice!|Great!"

    class _DummyExec(WorkflowExecutorMixin):
        async def _resolve_step_chat(self, client, explicit_target, ctx, log_fn, prefer_joined=False):
            return 1001, None

        async def _fetch_recent_messages(self, client, chat_id, limit=5):
            return list(client.messages)

    class _FakeClient:
        def __init__(self):
            self.votes = []
            self.sent = []
            self.messages = [
                SimpleNamespace(
                    id=55,
                    text="Post body",
                    poll=SimpleNamespace(
                        is_closed=False,
                        options=[
                            SimpleNamespace(text="No", voter_count=1),
                            SimpleNamespace(text="Yes please", voter_count=5),
                        ],
                    ),
                )
            ]

        async def vote_poll(self, chat_id, msg_id, options):
            self.votes.append((chat_id, msg_id, options))

        async def get_discussion_message(self, chat_id, msg_id):
            return SimpleNamespace(id=99, chat=SimpleNamespace(id=-100999))

        async def send_message(self, chat_id, text, reply_to_message_id=None):
            self.sent.append((chat_id, text, reply_to_message_id))

    ex = _DummyExec()
    fake = _FakeClient()
    logs: list[str] = []
    ctx: dict = {"trigger_vars": {}, "extracted_values": []}

    asyncio.run(ex._execute_step(fake, poll_step, ctx, logs.append))
    assert fake.votes == [(1001, 55, [1])]
    assert ctx["last_reply"] == "Yes please"

    asyncio.run(ex._execute_step(fake, comment_step, ctx, logs.append))
    assert len(fake.sent) == 1
    assert fake.sent[0][0] == -100999
    assert fake.sent[0][2] == 99
    assert fake.sent[0][1] in ("Nice!", "Great!")


def test_workflow_run_records_step_timings(tmp_path: Path, monkeypatch):
    fake_settings = SimpleNamespace(
        resolve_base_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        resolve_session_dir=lambda: tmp_path / "sessions",
    )
    monkeypatch.setattr("backend.services.workflows.get_settings", lambda: fake_settings)
    monkeypatch.setattr("backend.services.workflow_modules.versions.get_settings", lambda: fake_settings)

    svc = WorkflowService()
    wf = svc.create_workflow(
        name="TimingFlow",
        account_names=["acc1"],
        steps=[{"id": "s1", "type": "send_message", "text": "/ping"}],
    )

    async def _fake_exec(
        *, account_name, workflow, steps, log_fn, extra_vars=None, step_callback=None, **_kw
    ):
        if step_callback:
            step_callback("running", "s1")
            await asyncio.sleep(0.01)
            step_callback("done", "s1")
        return True, "", 1, "ok"

    monkeypatch.setattr(svc, "_execute_for_account", _fake_exec)
    monkeypatch.setattr(svc, "_resolve_execution_accounts", lambda *_a, **_kw: ["acc1"])

    async def _run():
        await svc.start_workflow_run(wf["id"], account_names=["acc1"])
        for _ in range(100):
            st = svc.get_run_status(wf["id"])
            if st["state"] in ("finished", "cancelled"):
                return st
            await asyncio.sleep(0.02)
        return svc.get_run_status(wf["id"])

    status = asyncio.run(_run())
    assert status["state"] == "finished"
    assert status["success_count"] == 1
    timings = status["account_results"][0].get("step_timings") or []
    assert len(timings) == 1
    assert timings[0]["step_id"] == "s1"
    assert timings[0]["status"] == "success"
    assert timings[0]["duration_ms"] >= 0
