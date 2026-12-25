from __future__ import annotations

from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.core.auth import get_current_user
from backend.api.routes.accounts import router as accounts_router
from backend.services.workflow_modules.templates import get_builtin_templates
from backend.services.workflows import WorkflowService, normalize_step
from backend.utils.tg_session import (
    get_account_profile,
    is_account_quarantined,
    record_account_run_outcome,
    set_account_profile,
)


def _make_accounts_client(tmp_path):
    app = FastAPI()
    app.include_router(accounts_router, prefix="/api/accounts")
    app.dependency_overrides[get_current_user] = lambda: MagicMock(id=1, username="admin")
    fake_settings = MagicMock()
    fake_settings.resolve_session_dir.return_value = tmp_path
    fake_settings.resolve_workdir.return_value = tmp_path
    return TestClient(app), fake_settings


def test_builtin_templates_include_wave8_and_normalize():
    templates = get_builtin_templates()
    by_id = {t["id"]: t for t in templates}
    expected_ids = {
        "loop_blindbox_loot_vault",
        "channel_react_and_verify",
        "star_referral_checkin",
        "precision_snipe_claim",
        "monitor_grab_code_to_vault",
    }
    assert expected_ids.issubset(by_id.keys())

    for tpl in templates:
        assert tpl.get("steps"), f"Template {tpl['id']} has no steps"
        is_wave8 = tpl["id"] in expected_ids
        for raw_step in tpl["steps"]:
            candidate = dict(raw_step)
            if not is_wave8:
                if candidate["type"] == "switch_target" and not candidate.get("target"):
                    candidate["target"] = "@PlaceholderBot"
                elif candidate["type"] == "join_chat" and not candidate.get("targets"):
                    candidate["targets"] = "@placeholder_channel"
                elif candidate["type"] == "start_bot" and not candidate.get("targets") and not candidate.get("bot_url"):
                    candidate["targets"] = "@placeholder_bot"
            norm = normalize_step(candidate)
            assert norm["type"] == raw_step["type"]
            assert norm["id"]

    # Spot-check key Wave 1-7 fields survived normalization
    loop_steps = [normalize_step(s) for s in by_id["loop_blindbox_loot_vault"]["steps"]]
    assert loop_steps[1]["save_to_vault"] is True
    assert loop_steps[1]["vault_category"] == "voucher"
    assert loop_steps[2]["type"] == "loop"
    assert loop_steps[2]["max_iterations"] == 5
    assert loop_steps[2]["target_step_id"] == "tpl_1"
    assert loop_steps[2]["break_pattern"] == "今日次数已用完"

    react_steps = [normalize_step(s) for s in by_id["channel_react_and_verify"]["steps"]]
    assert react_steps[0]["type"] == "react_message"
    assert react_steps[0]["mark_read"] is True
    assert react_steps[1]["follow_url"] is True

    assert by_id["star_referral_checkin"]["referral_mode"] == "star"
    assert by_id["precision_snipe_claim"]["snipe_enabled"] is True
    assert by_id["monitor_grab_code_to_vault"]["monitor_config"]["dispatch_mode"] == "race"


def test_list_workflows_exposes_next_cooldown_at(tmp_path):
    fake_settings = MagicMock()
    fake_settings.resolve_workdir.return_value = tmp_path
    with patch("backend.services.workflows.get_settings", return_value=fake_settings):
        svc = WorkflowService()
        wf = svc.create_workflow(
            name="CooldownCapsule",
            target_bot="@TestBot",
            account_names=["acc1"],
            steps=[{"type": "send_message", "text": "/sign"}],
            auto_reschedule_cooldown=True,
        )
        wf_id = wf["id"]

        with patch(
            "backend.services.workflow_modules.cooldown.get_all_pending_cooldowns",
            return_value={wf_id: "2026-12-23T18:45:00+00:00"},
        ):
            items = svc.list_workflows()
            matched = next(item for item in items if item["id"] == wf_id)
            assert matched["next_cooldown_at"] == "2026-12-23T18:45:00+00:00"

        with patch(
            "backend.services.workflow_modules.cooldown.get_all_pending_cooldowns",
            side_effect=RuntimeError("boom"),
        ):
            items = svc.list_workflows()
            matched = next(item for item in items if item["id"] == wf_id)
            assert matched["next_cooldown_at"] is None


def test_batch_account_tags_add_remove_and_set(tmp_path):
    client, fake_settings = _make_accounts_client(tmp_path)
    fake_tg = MagicMock()
    fake_tg.list_accounts.return_value = [{"name": "acc1"}, {"name": "acc2"}]
    with (
        patch("backend.utils.tg_session.get_settings", return_value=fake_settings),
        patch("backend.api.routes.accounts.get_telegram_service", return_value=fake_tg),
    ):
        set_account_profile("acc1", tags=["vip", "old"])
        set_account_profile("acc2", tags=["old"])

        res_rem = client.post(
            "/api/accounts/batch-tags",
            json={"account_names": ["acc1", "acc2"], "tags": ["old"], "mode": "remove"},
        )
        assert res_rem.status_code == 200
        assert res_rem.json() == {"ok": True, "updated": 2}

        res_add = client.post(
            "/api/accounts/batch-tags",
            json={"account_names": ["acc1", "acc2"], "tags": ["farm", "VIP"], "mode": "add"},
        )
        assert res_add.status_code == 200
        assert res_add.json() == {"ok": True, "updated": 2}
        assert get_account_profile("acc1")["tags"] == ["vip", "farm"]
        assert get_account_profile("acc2")["tags"] == ["farm", "VIP"]

        bad_mode = client.post(
            "/api/accounts/batch-tags",
            json={"account_names": ["acc1"], "tags": ["x"], "mode": "invalid"},
        )
        assert bad_mode.status_code == 400


def test_batch_unquarantine_specific_and_all(tmp_path):
    client, fake_settings = _make_accounts_client(tmp_path)
    with patch("backend.utils.tg_session.get_settings", return_value=fake_settings):
        record_account_run_outcome("q1", ok=False, error="err", threshold=1, cooldown_hours=12)
        record_account_run_outcome("q2", ok=False, error="err", threshold=1, cooldown_hours=12)
        record_account_run_outcome("q3", ok=False, error="err", threshold=1, cooldown_hours=12)
        record_account_run_outcome("ok1", ok=True, threshold=1, cooldown_hours=12)
        set_account_profile("ok1", remark="healthy")

        assert is_account_quarantined("q1")[0] is True
        assert is_account_quarantined("q2")[0] is True
        assert is_account_quarantined("q3")[0] is True

        # Specific release
        res_one = client.post("/api/accounts/batch-unquarantine", json={"account_names": ["q1"]})
        assert res_one.status_code == 200
        assert res_one.json() == {"released": 1, "accounts": ["q1"]}
        assert is_account_quarantined("q1")[0] is False
        assert is_account_quarantined("q2")[0] is True

        # Release all remaining quarantined accounts
        res_all = client.post("/api/accounts/batch-unquarantine", json={"account_names": []})
        assert res_all.status_code == 200
        assert res_all.json()["released"] == 2
        assert set(res_all.json()["accounts"]) == {"q2", "q3"}
        assert is_account_quarantined("q2")[0] is False
        assert is_account_quarantined("q3")[0] is False

        bad = client.post("/api/accounts/batch-unquarantine", json={"account_names": ["../bad"]})
        assert bad.status_code == 400
