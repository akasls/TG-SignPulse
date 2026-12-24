"""End-to-end tests for scoped AI Agent REST API (/api/agent/*) and native MCP (/mcp)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core.auth import create_access_token
from backend.core.database import Base, get_db, get_engine
from backend.core.logging_utils import redact_sensitive_text
from backend.core.security import hash_password
from backend.main import app
from backend.models.user import User
from backend.services.api_tokens import AgentTokenService
from backend.services.workflows import WorkflowService


@pytest.fixture
def agent_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    db_gen = get_db()
    db = next(db_gen)

    user = db.query(User).filter(User.username == "agent_admin").first()
    if not user:
        user = User(
            username="agent_admin",
            password_hash=hash_password("AgentAdminPass123!"),
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    jwt_token = create_access_token(data={"sub": user.username}, password_hash=user.password_hash)
    admin_headers = {"Authorization": f"Bearer {jwt_token}"}

    # Isolated token store and workflow store so tests never pollute live workspace data
    from backend.core.config import Settings

    workdir = tmp_path / "workdir"
    workdir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Settings, "resolve_workdir", lambda self: workdir)

    tok_svc = AgentTokenService(store_path=tmp_path / ".agent_api_tokens.json")
    wf_svc = WorkflowService()

    monkeypatch.setattr("backend.api.routes.agent.get_agent_token_service", lambda: tok_svc)
    monkeypatch.setattr("backend.services.agent_ops.get_workflow_service", lambda: wf_svc)
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: wf_svc)

    # Avoid touching real scheduler / monitors during unit tests
    async def _noop_sync():
        return None

    monkeypatch.setattr("backend.services.agent_ops._sync_all_runtime", _noop_sync)

    # Seed one workflow with webhook_enabled=True so we verify webhook_secret is NEVER leaked
    seeded = wf_svc.create_workflow(
        name="Emby 每日签到",
        description="测试自动化签到任务",
        target_bot="@demo_emby_bot",
        account_names=["*"],
        trigger_mode="range",
        range_start="08:00",
        range_end="09:30",
        webhook_enabled=True,
        enabled=True,
        steps=[
            {"id": "s1", "type": "send_message", "text": "/checkin", "enabled": True},
            {
                "id": "s2",
                "type": "check_result",
                "success_keywords": "签到成功",
                "extract_regex": r"积分[:：]\s*(\d+)",
                "enabled": True,
            },
        ],
    )

    client = TestClient(app)
    yield client, admin_headers, tok_svc, wf_svc, seeded


def test_agent_token_lifecycle_and_log_redaction(agent_env):
    client, admin_headers, tok_svc, _wf_svc, _seeded = agent_env

    # 1. Create scoped tokens via Admin JWT
    r_read = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "ReadBot", "scope": "read", "expires_days": 30},
    )
    assert r_read.status_code == 201, r_read.text
    read_data = r_read.json()
    assert read_data["token"].startswith("tgsp_")
    assert read_data["scope"] == "read"
    assert read_data["expires_at"] is not None

    # Log redaction scrubs both bare tgsp_ keys and Bearer headers automatically
    assert "tgsp_[REDACTED_AGENT_KEY]" in redact_sensitive_text(f"X-API-Key: {read_data['token']}")
    assert read_data["token"] not in redact_sensitive_text(
        f"header Authorization: Bearer {read_data['token']}"
    )

    # 2. Listing never returns plaintext token or hash
    r_list = client.get("/api/agent/tokens", headers=admin_headers)
    assert r_list.status_code == 200
    items = r_list.json()
    assert len(items) == 1
    assert "token" not in items[0]
    assert "hash" not in items[0]

    # 3. Agent token CANNOT mint or list tokens (Admin JWT strictly required)
    r_escalate = client.get(
        "/api/agent/tokens",
        headers={"Authorization": f"Bearer {read_data['token']}"},
    )
    assert r_escalate.status_code == 401

    # 4. Revoke token immediately invalidates access
    r_del = client.delete(f"/api/agent/tokens/{read_data['id']}", headers=admin_headers)
    assert r_del.status_code == 200
    r_after = client.get(
        "/api/agent/overview",
        headers={"Authorization": f"Bearer {read_data['token']}"},
    )
    assert r_after.status_code == 401


def test_agent_rest_api_scopes_and_secret_scrubbing(agent_env):
    client, admin_headers, _tok_svc, _wf_svc, seeded = agent_env

    # Unauthenticated blocked everywhere (including OpenAPI)
    assert client.get("/api/agent/overview").status_code == 401
    assert client.get("/api/agent/openapi.json").status_code == 401

    read_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "R", "scope": "read", "expires_days": 0},
    ).json()["token"]
    ctrl_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "C", "scope": "control", "expires_days": 0},
    ).json()["token"]
    write_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "W", "scope": "write", "expires_days": 0},
    ).json()["token"]

    # Read scope via X-API-Key header works and strips webhook_secret
    r_ov = client.get("/api/agent/overview", headers={"X-API-Key": read_tok})
    assert r_ov.status_code == 200
    assert r_ov.json()["runtime"]["total_workflows"] == 1

    r_wf = client.get("/api/agent/workflows/Emby 每日签到", headers={"X-API-Key": read_tok})
    assert r_wf.status_code == 200
    wf_body = r_wf.json()
    assert wf_body["id"] == seeded["id"]
    assert "webhook_secret" not in wf_body

    # OpenAPI schema accessible with valid read token
    r_oas = client.get("/api/agent/openapi.json", headers={"Authorization": f"Bearer {read_tok}"})
    assert r_oas.status_code == 200
    assert "/api/agent/workflows/{workflow}/run" in r_oas.json()["paths"]

    # Read token cannot toggle or create
    assert (
        client.post(
            f"/api/agent/workflows/{seeded['id']}/toggle",
            headers={"Authorization": f"Bearer {read_tok}"},
            json={"enabled": False},
        ).status_code
        == 403
    )

    # Control token CAN toggle and diagnose (with dry-run), CANNOT delete
    r_toggle = client.post(
        "/api/agent/workflows/Emby 每日签到/toggle",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={"enabled": False},
    )
    assert r_toggle.status_code == 200
    assert r_toggle.json()["enabled"] is False

    r_diag = client.post(
        f"/api/agent/workflows/{seeded['id']}/diagnose",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={"include_dry_run": True, "sample_reply": "签到成功！当前积分：88"},
    )
    assert r_diag.status_code == 200
    diag = r_diag.json()
    assert "health" in diag and "diagnosis" in diag and "dry_run" in diag

    assert (
        client.delete(
            f"/api/agent/workflows/{seeded['id']}",
            headers={"Authorization": f"Bearer {ctrl_tok}"},
        ).status_code
        == 403
    )

    # Write token CAN create, update, and delete
    r_create = client.post(
        "/api/agent/workflows",
        headers={"Authorization": f"Bearer {write_tok}"},
        json={
            "name": "AI 新建任务",
            "target_bot": "@test_bot",
            "trigger_mode": "manual",
            "steps": [{"id": "a1", "type": "send_message", "text": "/sign", "enabled": True}],
        },
    )
    assert r_create.status_code == 201, r_create.text
    created_id = r_create.json()["id"]

    r_patch = client.patch(
        f"/api/agent/workflows/{created_id}",
        headers={"Authorization": f"Bearer {write_tok}"},
        json={"description": "Updated by AI"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["description"] == "Updated by AI"

    r_delete = client.delete(
        f"/api/agent/workflows/{created_id}",
        headers={"Authorization": f"Bearer {write_tok}"},
    )
    assert r_delete.status_code == 200
    assert r_delete.json()["ok"] is True


def test_mcp_streamable_http_protocol_tools_and_resources(agent_env):
    client, admin_headers, _tok_svc, _wf_svc, seeded = agent_env

    # Unauthenticated /mcp rejected
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401

    read_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "MCP-Read", "scope": "read", "expires_days": 0},
    ).json()["token"]
    ctrl_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "MCP-Control", "scope": "control", "expires_days": 0},
    ).json()["token"]
    write_tok = client.post(
        "/api/agent/tokens",
        headers=admin_headers,
        json={"name": "MCP-Write", "scope": "write", "expires_days": 0},
    ).json()["token"]

    # 1. MCP Initialize handshake
    r_init = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-agent", "version": "1.0"},
            },
        },
    )
    assert r_init.status_code == 200
    assert r_init.headers.get("Mcp-Session-Id", "").startswith("mcp_")
    init_res = r_init.json()["result"]
    assert init_res["protocolVersion"] == "2025-03-26"
    assert init_res["serverInfo"]["name"] == "tg-signpulse"

    # 2. notifications/initialized -> 202 Accepted
    r_notif = client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {ctrl_tok}",
            "Mcp-Session-Id": r_init.headers["Mcp-Session-Id"],
        },
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert r_notif.status_code == 202

    # 3. tools/list strictly filters by scope
    def _list_tool_names(tok: str) -> list[str]:
        res = client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {tok}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert res.status_code == 200
        return [t["name"] for t in res.json()["result"]["tools"]]

    read_tools = _list_tool_names(read_tok)
    ctrl_tools = _list_tool_names(ctrl_tok)
    write_tools = _list_tool_names(write_tok)

    assert len(read_tools) == 16
    assert "get_daily_briefing" in read_tools
    assert "validate_workflow" in read_tools
    assert "dry_run_workflow" in read_tools
    assert "list_loot_items" in read_tools
    assert "list_alpha_drops" in read_tools
    assert "run_workflow" not in read_tools
    assert len(ctrl_tools) == 21
    assert "run_workflow" in ctrl_tools
    assert "resume_human_verification" not in ctrl_tools
    assert "delete_workflow" not in ctrl_tools
    assert len(write_tools) == 31
    assert "delete_workflow" in write_tools
    assert "cleanup_ephemeral_joins" in write_tools
    assert "trigger_daily_catchup" in write_tools
    assert "unquarantine_accounts" in write_tools
    assert "batch_update_account_tags" in write_tools
    assert "trigger_account_warmup" in write_tools

    # 3b. Daily briefing REST + MCP read tool
    r_brief_rest = client.get("/api/agent/briefing", headers={"Authorization": f"Bearer {read_tok}"})
    assert r_brief_rest.status_code == 200
    brief_rest = r_brief_rest.json()
    assert "today" in brief_rest and "upcoming_workflows" in brief_rest
    assert brief_rest["runtime"]["total_workflows"] == 1

    r_brief_mcp = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {read_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 22,
            "method": "tools/call",
            "params": {"name": "get_daily_briefing", "arguments": {}},
        },
    )
    assert r_brief_mcp.status_code == 200
    brief_mcp = json.loads(r_brief_mcp.json()["result"]["content"][0]["text"])
    assert brief_mcp["today"]["success_rate_pct"] == 100.0

    # 4. Read token calling control tool returns MCP isError=True (INSUFFICIENT_SCOPE)
    r_denied = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {read_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "toggle_workflow",
                "arguments": {"workflow": seeded["id"], "enabled": False},
            },
        },
    )
    assert r_denied.status_code == 200
    call_res = r_denied.json()["result"]
    assert call_res.get("isError") is True
    assert "INSUFFICIENT_SCOPE" in call_res["content"][0]["text"]

    # 5. Control token calling get_workflow (by name) & toggle_workflow succeeds
    r_get = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_workflow", "arguments": {"workflow": "Emby 每日签到"}},
        },
    )
    assert r_get.status_code == 200
    wf_payload = json.loads(r_get.json()["result"]["content"][0]["text"])
    assert wf_payload["id"] == seeded["id"]
    assert "webhook_secret" not in wf_payload

    r_tog = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {ctrl_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "toggle_workflow",
                "arguments": {"workflow": "Emby 每日签到", "enabled": False},
            },
        },
    )
    assert r_tog.status_code == 200
    tog_payload = json.loads(r_tog.json()["result"]["content"][0]["text"])
    assert tog_payload["ok"] is True
    assert tog_payload["enabled"] is False

    # 6. Resources list & read
    r_res_list = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {read_tok}"},
        json={"jsonrpc": "2.0", "id": 6, "method": "resources/list"},
    )
    assert r_res_list.status_code == 200
    uris = [x["uri"] for x in r_res_list.json()["result"]["resources"]]
    assert "tg-signpulse://overview" in uris
    assert "tg-signpulse://workflows" in uris

    r_res_read = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {read_tok}"},
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "resources/read",
            "params": {"uri": "tg-signpulse://overview"},
        },
    )
    assert r_res_read.status_code == 200
    ov_text = r_res_read.json()["result"]["contents"][0]["text"]
    assert json.loads(ov_text)["runtime"]["total_workflows"] == 1

    # 7. GET /mcp -> 405, DELETE /mcp -> 204
    assert client.get("/mcp", headers={"Authorization": f"Bearer {read_tok}"}).status_code == 405
    assert client.delete("/mcp", headers={"Authorization": f"Bearer {read_tok}"}).status_code == 204
