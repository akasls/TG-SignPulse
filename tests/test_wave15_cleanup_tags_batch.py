from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from backend.services.telegram_control_bot import TelegramControlBotService
from backend.services.workflow_modules.diagnostics import validate_workflow_health_data
from backend.services.workflow_modules.executor import WorkflowExecutorMixin
from backend.services.workflow_modules.templates import get_builtin_templates
from backend.services.workflows import WorkflowService, normalize_step, normalize_workflow_tags


class _DummyExecutor(WorkflowExecutorMixin):
    async def _call_tg_with_flood_retry(self, fn, log_fn, label=""):
        return await fn()

    async def _send_start_command(self, client, chat_id, username, start_param, log_fn):
        client.started.append((chat_id, username, start_param))
        return SimpleNamespace(id=1)

    async def _fetch_recent_messages(self, client, chat_id, limit=3):
        return []


class _FakeDialogClient:
    def __init__(self, dialogs):
        self._dialogs = list(dialogs)
        self.left = []
        self.blocked = []
        self.deleted_history = []
        self.started = []

    async def get_dialogs(self, limit=200):
        for d in self._dialogs[:limit]:
            yield d

    async def get_chat(self, peer):
        return SimpleNamespace(id=1, username=str(peer), first_name=str(peer), type="ChatType.BOT")

    async def leave_chat(self, chat_id, delete=False):
        self.left.append((chat_id, delete))

    async def block_user(self, chat_id):
        self.blocked.append(chat_id)

    async def delete_chat_history(self, chat_id, revoke=False, just_clear=False):
        self.deleted_history.append((chat_id, revoke, just_clear))


def _make_dialog(cid, ctype, title="", username="", days_ago=60, pinned=False, folder_id=0, is_deleted=False):
    msg_dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    chat = SimpleNamespace(
        id=cid,
        type=ctype,
        title=title,
        first_name=title if "PRIVATE" in ctype or "BOT" in ctype else "",
        last_name="",
        username=username,
        is_deleted=is_deleted,
        is_deactivated=False,
    )
    return SimpleNamespace(
        chat=chat,
        top_message=SimpleNamespace(date=msg_dt),
        is_pinned=pinned,
        folder_id=folder_id,
    )


def test_cleanup_dialogs_dry_run_and_filters():
    dialogs = [
        _make_dialog(-1001, "ChatType.SUPERGROUP", title="Dead Group", days_ago=45),
        _make_dialog(-1002, "ChatType.SUPERGROUP", title="Main Official Group", days_ago=60),  # whitelist
        _make_dialog(-1003, "ChatType.CHANNEL", title="Pinned Chan", days_ago=90, pinned=True),
        _make_dialog(-1004, "ChatType.CHANNEL", title="Active Chan", days_ago=5),
        _make_dialog(5001, "ChatType.PRIVATE", title="", is_deleted=True, days_ago=100),
        _make_dialog(5002, "ChatType.BOT", title="SpamBot", username="spam_bot", days_ago=50, folder_id=1),
    ]
    client = _FakeDialogClient(dialogs)
    ex = _DummyExecutor()
    logs: list[str] = []
    ctx = {"account_name": "a1", "trigger_vars": {}}

    step = normalize_step(
        {
            "id": "cd1",
            "type": "cleanup_dialogs",
            "chat_types": ["group", "channel", "deleted", "bot"],
            "action": "leave",
            "exclude_keywords": "Official",
            "inactive_days": 30,
            "exclude_pinned": True,
            "max_count": 10,
            "dry_run": True,
        }
    )
    asyncio.run(ex._execute_step(client, step, ctx, logs.append))
    # Dry-run never mutates
    assert client.left == []
    assert client.deleted_history == []
    assert "预览模式" in ctx["trigger_vars"]["last_reply"]
    assert "命中 3 个" in ctx["trigger_vars"]["last_reply"]

    # Now execute delete_and_block on only_archived=True -> matches SpamBot only
    step_exec = normalize_step(
        {
            "id": "cd2",
            "type": "cleanup_dialogs",
            "chat_types": ["bot"],
            "action": "delete_and_block",
            "inactive_days": 30,
            "only_archived": True,
            "dry_run": False,
            "interval": "0",
        }
    )
    asyncio.run(ex._execute_step(client, step_exec, ctx, logs.append))
    assert client.blocked == [5002]
    assert client.deleted_history == [(5002, False, False)]

    # Real leave on groups/deleted with max_count=2
    step_leave = normalize_step(
        {
            "id": "cd3",
            "type": "cleanup_dialogs",
            "chat_types": ["group", "deleted"],
            "action": "leave",
            "exclude_keywords": "Official",
            "inactive_days": 30,
            "max_count": 2,
            "dry_run": False,
            "interval": "0",
        }
    )
    asyncio.run(ex._execute_step(client, step_leave, ctx, logs.append))
    assert (-1001, False) in client.left
    assert (5001, False, False) in client.deleted_history


def test_shuffle_targets_and_max_per_run():
    client = _FakeDialogClient([])
    ex = _DummyExecutor()
    logs: list[str] = []
    ctx = {"account_name": "a1", "trigger_vars": {}}

    step = normalize_step(
        {
            "id": "sb1",
            "type": "start_bot",
            "targets": "@alpha_bot\n@beta_bot\n@gamma_bot\n@delta_bot",
            "shuffle_targets": True,
            "max_per_run": 2,
            "join_interval": "0",
            "wait_reply_seconds": 0,
        }
    )
    assert step["shuffle_targets"] is True
    assert step["max_per_run"] == 2
    asyncio.run(ex._execute_step(client, step, ctx, logs.append))
    assert len(client.started) == 2
    assert any("已随机打乱" in ln for ln in logs)
    assert any("单次上限截取前 2/4" in ln for ln in logs)


def test_workflow_tags_crud_and_control_bot(tmp_path: Path, monkeypatch):
    assert normalize_workflow_tags("#机场签到, 空投  机场签到 #运维") == ["机场签到", "空投", "运维"]

    fake_settings = SimpleNamespace(
        resolve_data_dir=lambda: tmp_path,
        resolve_workdir=lambda: tmp_path,
        resolve_session_dir=lambda: tmp_path / "sessions",
    )
    monkeypatch.setattr("backend.services.workflows.get_settings", lambda: fake_settings)
    svc = WorkflowService()
    wf1 = svc.create_workflow(
        name="Airport A",
        tags=["#机场签到", "主力"],
        steps=[{"id": "s1", "type": "send_message", "text": "/sign"}],
    )
    wf2 = svc.create_workflow(
        name="Cleanup B",
        tags=["运维"],
        steps=[{"id": "c1", "type": "cleanup_dialogs", "dry_run": True}],
    )
    assert wf1["tags"] == ["机场签到", "主力"]
    upd = svc.update_workflow(wf1["id"], tags=["空投"])
    assert upd is not None and upd["tags"] == ["空投"]

    # Control Bot /tasks #tag & /run #tag
    started_ids: list[str] = []

    async def _fake_start(wid: str):
        started_ids.append(wid)

    monkeypatch.setattr(svc, "start_workflow_run", _fake_start)
    monkeypatch.setattr("backend.services.workflows.get_workflow_service", lambda: svc)
    bot = TelegramControlBotService()

    txt_list, _ = asyncio.run(bot.handle_command_rich("/tasks #空投"))
    assert "Airport A" in txt_list
    assert "Cleanup B" not in txt_list

    txt_run, _ = asyncio.run(bot.handle_command_rich("/run #运维"))
    assert "成功 1/1" in txt_run
    assert started_ids == [wf2["id"]]


def test_cleanup_template_and_health_check():
    templates = {t["id"]: t for t in get_builtin_templates()}
    assert "batch_cleanup_dialogs" in templates
    assert templates["batch_cleanup_dialogs"]["steps"][0]["dry_run"] is True

    health = validate_workflow_health_data(
        {"trigger_mode": "manual", "account_names": ["*"], "steps": [{"type": "cleanup_dialogs", "enabled": True}]},
        all_accounts=["acc1"],
        resolved_accounts=["acc1"],
        targets=[],
        has_ai_tools=False,
    )
    assert not any(c["level"] == "error" for c in health["checks"])
