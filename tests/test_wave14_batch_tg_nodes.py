from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from backend.services.workflow_modules.diagnostics import validate_workflow_health_data
from backend.services.workflow_modules.executor import WorkflowExecutorMixin
from backend.services.workflow_modules.templates import get_builtin_templates
from backend.services.workflows import normalize_step


class _DummyExecutor(WorkflowExecutorMixin):
    async def _call_tg_with_flood_retry(self, fn, log_fn, label=""):
        return await fn()

    async def _send_start_command(self, client, chat_id, username, start_param, log_fn):
        client.started.append((chat_id, username, start_param))
        return SimpleNamespace(id=101)

    async def _fetch_recent_messages(self, client, chat_id, limit=3):
        return []


class _FakeClient:
    def __init__(self, chat_types: dict | None = None, fail_leave: dict | None = None):
        self.chat_types = chat_types or {}
        self.fail_leave = fail_leave or {}
        self.started: list[tuple] = []
        self.left: list[tuple] = []
        self.blocked: list = []
        self.unblocked: list = []
        self.deleted_history: list[tuple] = []
        self.unarchived: list = []

    async def get_chat(self, peer):
        key = str(peer)
        ctype = self.chat_types.get(key, "ChatType.BOT")
        cid = int(peer) if isinstance(peer, int) or (isinstance(peer, str) and peer.lstrip("-").isdigit()) else abs(hash(key)) % 1000000
        return SimpleNamespace(
            id=cid,
            username=key.lstrip("@") if isinstance(peer, str) and not peer.lstrip("-").isdigit() else None,
            first_name=key,
            title=key,
            type=ctype,
        )

    async def leave_chat(self, peer, delete: bool = False):
        key = str(peer)
        if key in self.fail_leave:
            raise RuntimeError(self.fail_leave[key])
        self.left.append((peer, delete))

    async def block_user(self, user_id):
        self.blocked.append(user_id)
        return True

    async def unblock_user(self, user_id):
        self.unblocked.append(user_id)
        return True

    async def delete_chat_history(self, chat_id, max_id=0, revoke=None, just_clear=None):
        self.deleted_history.append((chat_id, revoke, just_clear))
        return 1

    async def unarchive_chats(self, chat_ids):
        self.unarchived.append(chat_ids)
        return True


def test_normalize_start_bot_multi_and_legacy_compat():
    # Legacy single bot_url still works seamlessly
    legacy = normalize_step({"id": "s1", "type": "start_bot", "bot_url": "https://t.me/demo_bot?start=abc"})
    assert legacy["targets"] == "https://t.me/demo_bot?start=abc"
    assert legacy["bot_url"] == "https://t.me/demo_bot?start=abc"
    assert legacy["ignore_errors"] is True

    # Multi-line targets
    multi = normalize_step(
        {
            "id": "s2",
            "type": "start_bot",
            "targets": "@alpha_bot\nhttps://t.me/beta_bot?start=ref42",
            "join_interval": "0",
            "wait_reply_seconds": 0,
            "auto_mute": True,
            "auto_archive": True,
        }
    )
    assert multi["targets"] == "@alpha_bot\nhttps://t.me/beta_bot?start=ref42"
    assert multi["bot_url"] == "@alpha_bot"
    assert multi["auto_mute"] is True
    assert multi["auto_archive"] is True

    with pytest.raises(ValueError):
        normalize_step({"id": "s3", "type": "start_bot", "enabled": True, "targets": ""})


def test_executor_start_bot_batch_and_mute_archive(monkeypatch):
    muted_calls: list[tuple] = []

    async def _fake_mute(client, chat_id, log_fn, mute=True, archive=True):
        muted_calls.append((chat_id, mute, archive))
        return mute, archive

    monkeypatch.setattr("backend.services.ephemeral_joins.mute_and_archive_chat", _fake_mute)

    client = _FakeClient()
    executor = _DummyExecutor()
    logs: list[str] = []
    ctx: dict = {"account_name": "acc1", "trigger_vars": {}}

    step = normalize_step(
        {
            "id": "sb1",
            "type": "start_bot",
            "targets": "@alpha_bot\nhttps://t.me/beta_bot?start=inv99",
            "join_interval": "0",
            "wait_reply_seconds": 0,
            "auto_mute": True,
            "auto_archive": True,
        }
    )
    asyncio.run(executor._execute_step(client, step, ctx, logs.append))
    assert len(client.started) == 2
    assert client.started[0][1] == "alpha_bot"
    assert client.started[1][1] == "beta_bot"
    assert client.started[1][2] == "inv99"
    assert len(muted_calls) == 2
    assert all(m is True and a is True for _, m, a in muted_calls)
    assert any("批量启动 Bot 完成 (2/2)" in line for line in logs)


def test_executor_leave_chat_batch_and_already_left_skip():
    step = normalize_step(
        {
            "id": "lc1",
            "type": "leave_chat",
            "targets": "@old_group\n-1001234567890\n@gone_chan",
            "delete_history": True,
            "interval": "0",
            "ignore_errors": True,
        }
    )
    client = _FakeClient(fail_leave={"gone_chan": "RPCError: USER_NOT_PARTICIPANT"})
    executor = _DummyExecutor()
    logs: list[str] = []
    ctx: dict = {"account_name": "acc1", "trigger_vars": {}}

    asyncio.run(executor._execute_step(client, step, ctx, logs.append))
    assert ("old_group", True) in client.left
    assert (-1001234567890, True) in client.left
    assert any("已不在会话" in line for line in logs)
    assert any("退群/取消订阅处理完成 (3/3)" in line for line in logs)

    # Fallback to current_chat_id when targets blank
    client2 = _FakeClient()
    step_cur = normalize_step({"id": "lc2", "type": "leave_chat", "targets": "", "interval": "0"})
    asyncio.run(
        executor._execute_step(
            client2, step_cur, {"account_name": "acc1", "current_chat_id": -100999, "trigger_vars": {}}, logs.append
        )
    )
    assert client2.left == [(-100999, False)]


def test_executor_manage_chat_actions(monkeypatch):
    muted_calls: list[tuple] = []

    async def _fake_mute(client, chat_id, log_fn, mute=True, archive=True):
        muted_calls.append((chat_id, mute, archive))
        return mute, archive

    monkeypatch.setattr("backend.services.ephemeral_joins.mute_and_archive_chat", _fake_mute)

    client = _FakeClient(
        chat_types={
            "spam_bot": "ChatType.BOT",
            "-100777": "ChatType.SUPERGROUP",
        }
    )
    executor = _DummyExecutor()
    logs: list[str] = []
    ctx: dict = {"account_name": "acc1", "trigger_vars": {}}

    # delete_and_block routes bot -> block+delete_chat_history, group -> leave_chat(delete=True)
    step_dab = normalize_step(
        {
            "id": "mc1",
            "type": "manage_chat",
            "targets": "@spam_bot\n-100777",
            "action": "delete_and_block",
            "revoke": True,
            "interval": "0",
        }
    )
    asyncio.run(executor._execute_step(client, step_dab, ctx, logs.append))
    assert len(client.blocked) == 1
    assert len(client.deleted_history) == 1
    assert client.deleted_history[0][1] is True  # revoke=True
    assert client.deleted_history[0][2] is False  # just_clear=False
    assert client.left == [(-100777, True)]

    for action, targets, check in [
        ("block_only", "@b1", lambda c: len(c.blocked) == 2),
        ("unblock", "@b1", lambda c: c.unblocked == ["b1"]),
        ("delete_history", "@d1", lambda c: len(c.deleted_history) == 2),
        ("mute_archive", "@m1", lambda _c: len(muted_calls) == 1 and muted_calls[0][1] and muted_calls[0][2]),
        ("unarchive", "@u1", lambda c: c.unarchived == ["u1"]),
    ]:
        st = normalize_step({"id": f"mc_{action}", "type": "manage_chat", "targets": targets, "action": action, "interval": "0"})
        asyncio.run(executor._execute_step(client, st, ctx, logs.append))
        assert check(client), f"action {action} assertion failed"


def test_batch_templates_and_health_without_top_level_target():
    templates = {t["id"]: t for t in get_builtin_templates()}
    for tid in (
        "batch_join_groups_channels",
        "batch_start_bots",
        "batch_leave_chats",
        "batch_delete_block_chats",
    ):
        assert tid in templates, f"missing template {tid}"
        assert templates[tid]["category"] == "workflow"
        assert templates[tid]["trigger_mode"] == "manual"

    # Health check passes with empty top-level target_bots when start_bot/leave_chat/manage_chat carries targets
    for st in (
        {"type": "start_bot", "targets": "@demo_bot", "enabled": True},
        {"type": "leave_chat", "targets": "@old_chan", "enabled": True},
        {"type": "manage_chat", "targets": "@spam_bot", "action": "delete_and_block", "enabled": True},
    ):
        health = validate_workflow_health_data(
            {"trigger_mode": "manual", "account_names": ["*"], "steps": [st]},
            all_accounts=["acc1"],
            resolved_accounts=["acc1"],
            targets=[],
            has_ai_tools=False,
        )
        assert not any(c["level"] == "error" for c in health["checks"])
