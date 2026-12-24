from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes.scripts import router as scripts_router
from backend.core.auth import get_current_user
from backend.services import scripts as scripts_svc
from backend.services.workflow_modules.diagnostics import validate_workflow_health_data
from backend.services.workflows import WorkflowService, is_local_only_workflow, normalize_step


def _make_fake_settings(tmp_path):
    s = MagicMock()
    s.resolve_base_dir.return_value = tmp_path
    s.resolve_workdir.return_value = tmp_path / "work"
    s.resolve_session_dir.return_value = tmp_path / "sessions"
    (tmp_path / "work").mkdir(parents=True, exist_ok=True)
    return s


def test_script_files_sandbox_and_traversal_blocked(tmp_path):
    fake_settings = _make_fake_settings(tmp_path)
    scripts_root = tmp_path / "my_scripts"
    scripts_root.mkdir()

    with patch("backend.services.scripts.get_settings", return_value=fake_settings):
        cfg = scripts_svc.save_scripts_config(scripts_dir=str(scripts_root))
        assert cfg["scripts_dir"] == str(scripts_root.resolve())
        assert cfg["exists"] is True

        saved = scripts_svc.save_script_file("中转站签到/demo.py", "print('hello')\n")
        assert saved["path"] == "中转站签到/demo.py"
        items = scripts_svc.list_script_files()
        assert len(items) == 1
        assert items[0]["folder"] == "中转站签到"

        for bad in ("../escape.py", "/etc/passwd", "C:/Windows/win.ini", "a/../../b.py"):
            with pytest.raises(ValueError):
                scripts_svc.resolve_script_path(bad, must_exist=False)

        assert scripts_svc.delete_script_file("中转站签到/demo.py") is True
        assert scripts_svc.list_script_files() == []


def test_encrypted_script_env_store_masking_and_batch_import(tmp_path):
    fake_settings = _make_fake_settings(tmp_path)
    with patch("backend.services.scripts.get_settings", return_value=fake_settings):
        created = scripts_svc.upsert_script_env(
            name="WZW_ACCOUNT",
            value="1001 alice secret_pass_1\n1002 bob secret_pass_2",
            remark="WONG accounts",
            enabled=True,
        )
        assert created["name"] == "WZW_ACCOUNT"
        assert created["line_count"] == 2
        assert "secret_pass_1" not in created["value_masked"]

        # Verify encrypted on disk (no plaintext leak)
        raw_disk = (tmp_path / "work" / "script_envs.json").read_text(encoding="utf-8")
        assert "secret_pass_1" not in raw_disk
        assert "secret_pass_2" not in raw_disk

        # Updating with masked placeholder preserves original encrypted secret
        updated = scripts_svc.upsert_script_env(
            env_id=created["id"],
            name="WZW_ACCOUNT",
            value="****",
            remark="updated remark",
            enabled=True,
        )
        assert updated["remark"] == "updated remark"
        decrypted = scripts_svc.get_decrypted_script_env_map()
        assert "secret_pass_1" in decrypted["WZW_ACCOUNT"]
        assert "secret_pass_2" in decrypted["WZW_ACCOUNT"]

        # System reserved secret names are rejected
        with pytest.raises(ValueError):
            scripts_svc.upsert_script_env(name="JWT_SECRET", value="hack")

        # Batch import supports export prefix and escaped newlines
        res = scripts_svc.batch_import_script_envs(
            'export PINGME_URL="https://a.example/1\\nhttps://a.example/2"\n# comment\nFOO=bar\n'
        )
        assert res["imported"] == 2
        assert res["errors"] == []
        dmap = scripts_svc.get_decrypted_script_env_map()
        assert dmap["PINGME_URL"] == "https://a.example/1\nhttps://a.example/2"
        assert dmap["FOO"] == "bar"

        assert scripts_svc.delete_script_env(created["id"]) is True


def test_real_subprocess_execution_sibling_import_secret_stripping_and_timeout(tmp_path, monkeypatch):
    fake_settings = _make_fake_settings(tmp_path)
    scripts_root = tmp_path / "scripts"
    (scripts_root / "配置").mkdir(parents=True)
    (scripts_root / "中转站签到").mkdir(parents=True)
    (scripts_root / "配置" / "helper.py").write_text(
        "def tag(x):\n    return f'HELPER:{x}'\n",
        encoding="utf-8",
    )
    (scripts_root / "中转站签到" / "run_ok.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '配置')))\n"
        "from helper import tag\n"
        "acct = os.environ.get('WZW_ACCOUNT', '')\n"
        "leaked = os.environ.get('JWT_SECRET', 'NONE')\n"
        "extra = os.environ.get('STEP_FLAG', '')\n"
        "print(tag(f'lines={len(acct.splitlines())},leaked={leaked},extra={extra}'))\n"
        "print('当前额度: 9876')\n",
        encoding="utf-8",
    )
    (scripts_root / "中转站签到" / "run_fail.py").write_text(
        "import sys\nprint('something broke')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    (scripts_root / "中转站签到" / "run_slow.py").write_text(
        "import time\ntime.sleep(30)\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("JWT_SECRET", "super-secret-host-jwt-do-not-leak")
    with patch("backend.services.scripts.get_settings", return_value=fake_settings):
        scripts_svc.save_scripts_config(scripts_dir=str(scripts_root))
        scripts_svc.upsert_script_env(name="WZW_ACCOUNT", value="u1\nu2", enabled=True)

        # 1. Success + sibling module + env injection + host secret stripping
        ok_res = asyncio.run(
            scripts_svc.run_script_subprocess(
                "中转站签到/run_ok.py",
                timeout_seconds=15,
                extra_env={"STEP_FLAG": "yes"},
            )
        )
        assert ok_res["ok"] is True
        assert ok_res["exit_code"] == 0
        assert "HELPER:lines=2,leaked=NONE,extra=yes" in ok_res["output"]

        # 2. Non-zero exit code failure
        fail_res = asyncio.run(scripts_svc.run_script_subprocess("中转站签到/run_fail.py", timeout_seconds=10))
        assert fail_res["ok"] is False
        assert fail_res["exit_code"] == 2
        assert "something broke" in fail_res["error"]

        # 3. Timeout kill (bypass minimum clamp via direct helper check with 5s or short script)
        slow_res = asyncio.run(scripts_svc.run_script_subprocess("中转站签到/run_slow.py", timeout_seconds=5))
        assert slow_res["ok"] is False
        assert slow_res["timed_out"] is True


def test_pure_script_workflow_runs_without_telegram_accounts(tmp_path):
    fake_settings = _make_fake_settings(tmp_path)
    scripts_root = tmp_path / "scripts"
    scripts_root.mkdir()
    (scripts_root / "checkin.py").write_text(
        "import os\nprint('签到成功，当前额度: 4321')\n",
        encoding="utf-8",
    )

    with (
        patch("backend.services.scripts.get_settings", return_value=fake_settings),
        patch("backend.services.workflows.get_settings", return_value=fake_settings),
    ):
        scripts_svc.save_scripts_config(scripts_dir=str(scripts_root))
        step = normalize_step(
            {
                "type": "run_script",
                "script_path": "checkin.py",
                "timeout_seconds": 30,
                "extract_regex": r"当前额度:\s*(\d+)",
            }
        )
        assert step["type"] == "run_script"

        svc = WorkflowService()
        wf = svc.create_workflow(
            name="LocalScriptFlow",
            account_names=["*"],
            target_bot="",
            steps=[step],
            trigger_mode="manual",
        )
        assert is_local_only_workflow(wf) is True

        # Diagnostics & dry-run both pass cleanly with ZERO Telegram accounts and ZERO target bots
        health = validate_workflow_health_data(
            wf,
            all_accounts=[],
            resolved_accounts=[],
            targets=[],
            has_ai_tools=False,
        )
        assert health["ok"] is True

        dry = svc.simulate_workflow_dry_run(wf["id"])
        assert dry["ok"] is True
        assert dry["steps"][0]["status"] == "pass"

        # Execute end-to-end with 0 Telegram accounts (never calls _build_client)
        async def _run():
            with patch.object(svc, "_build_client", side_effect=AssertionError("Must not open TG client")):
                await svc.start_workflow_run(wf["id"])
                task = svc._active_tasks.get(wf["id"])
                if task:
                    await task
            return svc.get_run_status(wf["id"])

        final = asyncio.run(_run())
        assert final["state"] == "finished"
        assert final["success"] is True
        assert final["total_accounts"] == 1
        assert final["account_results"][0]["account_name"] == "local"
        assert final["account_results"][0]["extracted"] == "4321"


def test_scripts_api_create_workflow_and_envs(tmp_path):
    fake_settings = _make_fake_settings(tmp_path)
    scripts_root = tmp_path / "scripts"
    scripts_root.mkdir()
    (scripts_root / "hello.py").write_text("print('API_OK')\n", encoding="utf-8")

    app = FastAPI()
    app.include_router(scripts_router, prefix="/api/scripts")
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id=1, username="admin")
    client = TestClient(app)
    wf_svc = WorkflowService()

    with (
        patch("backend.services.scripts.get_settings", return_value=fake_settings),
        patch("backend.services.workflows.get_settings", return_value=fake_settings),
        patch("backend.services.workflows.get_workflow_service", return_value=wf_svc),
        patch("backend.api.routes.workflows._sync_all_runtime", new=AsyncMock()),
    ):
        r_cfg = client.put("/api/scripts/config", json={"scripts_dir": str(scripts_root)})
        assert r_cfg.status_code == 200
        assert r_cfg.json()["script_count"] == 1

        r_run = client.post("/api/scripts/run", json={"path": "hello.py", "timeout_seconds": 20})
        assert r_run.status_code == 200
        assert r_run.json()["ok"] is True
        assert "API_OK" in r_run.json()["output"]

        r_wf = client.post(
            "/api/scripts/create-workflow",
            json={"path": "hello.py", "trigger_mode": "range", "range_start": "08:00", "range_end": "09:00"},
        )
        assert r_wf.status_code == 201, r_wf.text
        body = r_wf.json()
        assert body["account_names"] == ["local"]
        assert body["steps"][0]["type"] == "run_script"
        assert body["steps"][0]["script_path"] == "hello.py"

        r_env = client.post("/api/scripts/envs", json={"name": "MY_TOKEN", "value": "tok123456"})
        assert r_env.status_code == 201
        eid = r_env.json()["id"]
        assert client.get("/api/scripts/envs").json()["total"] == 1
        assert client.delete(f"/api/scripts/envs/{eid}").status_code == 200
        assert json.loads(client.get("/api/scripts/envs").text)["total"] == 0


def test_script_output_redaction_async_stop_upload_batch_workflows_and_backup(tmp_path):
    fake_settings = _make_fake_settings(tmp_path)
    scripts_root = tmp_path / "scripts"
    scripts_root.mkdir()
    (scripts_root / "leak_test.py").write_text(
        "import os\nprint('DEBUG:', os.environ.get('WZW_ACCOUNT', ''))\n",
        encoding="utf-8",
    )
    (scripts_root / "sleep_long.py").write_text(
        "import time\nprint('STARTED', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )

    app = FastAPI()
    app.include_router(scripts_router, prefix="/api/scripts")
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id=1, username="admin")
    client = TestClient(app)
    wf_svc = WorkflowService()

    with (
        patch("backend.services.scripts.get_settings", return_value=fake_settings),
        patch("backend.services.workflows.get_settings", return_value=fake_settings),
        patch("backend.services.workflows.get_workflow_service", return_value=wf_svc),
        patch("backend.api.routes.workflows._sync_all_runtime", new=AsyncMock()),
    ):
        scripts_svc.save_scripts_config(scripts_dir=str(scripts_root))
        scripts_svc.upsert_script_env(
            name="WZW_ACCOUNT",
            value="1001 alice SuperSecretPwd999",
            remark="secret test",
            enabled=True,
        )

        # 1. Output redaction hides encrypted env values
        res = asyncio.run(scripts_svc.run_script_subprocess("leak_test.py", timeout_seconds=10))
        assert res["ok"] is True
        assert "SuperSecretPwd999" not in res["output"]
        assert "[REDACTED_ENV:WZW_ACCOUNT]" in res["output"]

        # 2. Async run start -> stop cancels runaway script immediately
        async def _async_stop_flow():
            started = scripts_svc.start_script_run("sleep_long.py", timeout_seconds=30)
            assert started["status"] == "running"
            await asyncio.sleep(0.4)
            stopped = await scripts_svc.stop_script_run(started["run_id"])
            assert stopped is not None
            assert stopped["status"] == "cancelled"
            assert stopped["ok"] is False

        asyncio.run(_async_stop_flow())

        # 3. Upload script file into subfolder + relative_path folder upload + traversal check
        r_up = client.post(
            "/api/scripts/upload",
            data={"folder": "应用签到"},
            files={"file": ("uploaded_demo.py", b"print('UPLOADED_OK')\n", "text/x-python")},
        )
        assert r_up.status_code == 200, r_up.text
        assert r_up.json()["path"] == "应用签到/uploaded_demo.py"

        r_up_rel = client.post(
            "/api/scripts/upload",
            data={"relative_path": "中转站签到/nested.py"},
            files={"file": ("ignored_name.py", b"print('NESTED_OK')\n", "text/x-python")},
        )
        assert r_up_rel.status_code == 200, r_up_rel.text
        assert r_up_rel.json()["path"] == "中转站签到/nested.py"

        r_up_bad = client.post(
            "/api/scripts/upload",
            data={"relative_path": "../evil.py"},
            files={"file": ("evil.py", b"print('NO')\n", "text/x-python")},
        )
        assert r_up_bad.status_code == 400

        # 4. Batch create staggered workflows + dedup skip on second call
        r_batch1 = client.post(
            "/api/scripts/batch-create-workflows",
            json={
                "paths": ["leak_test.py", "应用签到/uploaded_demo.py"],
                "trigger_mode": "range",
                "start_time": "08:00",
                "window_minutes": 60,
                "stagger_minutes": 10,
            },
        )
        assert r_batch1.status_code == 201, r_batch1.text
        assert r_batch1.json()["created"] == 2
        assert r_batch1.json()["skipped"] == 0

        wfs = wf_svc.list_workflows()
        starts = sorted(w["range_start"] for w in wfs)
        assert starts == ["08:00", "08:10"]

        r_batch2 = client.post(
            "/api/scripts/batch-create-workflows",
            json={"paths": ["leak_test.py", "应用签到/uploaded_demo.py"]},
        )
        assert r_batch2.status_code == 201
        assert r_batch2.json()["created"] == 0
        assert r_batch2.json()["skipped"] == 2

        # 5. Config backup export/import parity for script_envs
        from backend.services.config import ConfigService

        cfg_svc = ConfigService()
        cfg_svc.workdir = fake_settings.resolve_workdir()
        redacted_json = cfg_svc.export_all_configs(include_secrets=False)
        redacted_data = json.loads(redacted_json)
        assert redacted_data["script_envs"][0]["redacted"] is True
        assert "SuperSecretPwd999" not in redacted_json

        full_json = cfg_svc.export_all_configs(include_secrets=True)
        assert "SuperSecretPwd999" in full_json

        # Delete existing env, then restore from full backup
        for e in scripts_svc.list_script_envs():
            scripts_svc.delete_script_env(e["id"])
        assert scripts_svc.list_script_envs() == []

        imp_red = cfg_svc.import_all_configs(redacted_json, overwrite=True)
        assert imp_red["script_envs_imported"] == 0

        imp_full = cfg_svc.import_all_configs(full_json, overwrite=True)
        assert imp_full["script_envs_imported"] == 1
        assert "SuperSecretPwd999" in scripts_svc.get_decrypted_script_env_map()["WZW_ACCOUNT"]

