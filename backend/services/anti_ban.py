"""Anti-ban utilities: @SpamBot restriction probe, daily action budget, and typing humanization."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("backend.anti_ban")

_BUDGET_LOCK = Lock()
_DAILY_ACTION_COUNTS: Dict[str, Dict[str, int]] = {}
_BUDGET_LOADED = False


def parse_spambot_reply(text: str) -> tuple[str, str]:
    """Classify Telegram @SpamBot reply into (clean|limited|banned|unknown, summary)."""
    raw = str(text or "").strip()
    low = raw.lower()
    if not raw:
        return "unknown", "未收到 @SpamBot 回复"
    if (
        "good news" in low
        or "no limits" in low
        or "free as a bird" in low
        or "没有任何限制" in raw
        or "好消息" in raw
    ):
        return "clean", "账号正常，无双向限制"
    if (
        "permanently" in low
        or "blocked" in low
        or "account was frozen" in low
        or "永久限制" in raw
    ):
        return "banned", raw[:180]
    if (
        "limited" in low
        or "cannot send messages to non-contacts" in low
        or "until " in low
        or "受到限制" in raw
        or "暂时无法" in raw
    ):
        return "limited", raw[:180]
    return "unknown", raw[:180]


async def check_account_spambot(
    account_name: str,
    *,
    client_factory: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """Probe @SpamBot for an account and persist its restriction status in accounts.json."""
    from backend.utils.tg_session import set_account_spambot_status

    clean_acc = str(account_name or "").strip()
    if not clean_acc:
        raise ValueError("账号名不能为空")

    if client_factory is not None:
        client = client_factory(clean_acc)
    else:
        from backend.core.config import get_settings
        from backend.services.workflows import get_workflow_service
        from backend.utils.tg_session import (
            build_pyrogram_client,
            get_account_session_string,
            load_session_string_file,
        )

        settings = get_settings()
        session_dir = settings.resolve_session_dir()
        proxy = get_workflow_service()._get_effective_proxy(clean_acc)
        session_str = get_account_session_string(clean_acc) or load_session_string_file(
            session_dir, clean_acc
        )
        client = build_pyrogram_client(
            account_name=clean_acc,
            api_id=settings.tg_api_id,
            api_hash=settings.tg_api_hash,
            session_dir=session_dir,
            session_string=session_str,
            proxy=proxy,
        )

    started_here = False
    reply_text = ""
    try:
        if hasattr(client, "is_connected") and not client.is_connected and hasattr(client, "start"):
            await client.start()
            started_here = True
        await client.send_message("SpamBot", "/start")
        await asyncio.sleep(1.5)
        async for msg in client.get_chat_history("SpamBot", limit=3):
            from_user = getattr(msg, "from_user", None)
            if getattr(from_user, "is_self", False):
                continue
            txt = str(getattr(msg, "text", None) or "").strip()
            if txt:
                reply_text = txt
                break
    except Exception as exc:
        err_msg = str(exc)[:180]
        set_account_spambot_status(clean_acc, status="unknown", message=f"探测失败: {err_msg}")
        return {
            "account_name": clean_acc,
            "status": "unknown",
            "message": f"探测失败: {err_msg}",
        }
    finally:
        if started_here and hasattr(client, "stop"):
            try:
                await client.stop()
            except Exception:
                pass

    st, summary = parse_spambot_reply(reply_text)
    set_account_spambot_status(clean_acc, status=st, message=summary)
    return {
        "account_name": clean_acc,
        "status": st,
        "message": summary,
    }


def _today_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _budget_store_path() -> Path:
    from backend.core.config import get_settings

    return get_settings().resolve_workdir() / "daily_action_budget.json"


def _prune_budget_days_locked(keep_days: int = 3) -> None:
    today = datetime.now().date()
    cutoff = (today - timedelta(days=max(1, keep_days))).strftime("%Y-%m-%d")
    stale = [k for k in _DAILY_ACTION_COUNTS if str(k) < cutoff]
    for sk in stale:
        _DAILY_ACTION_COUNTS.pop(sk, None)


def _ensure_loaded_locked() -> None:
    global _BUDGET_LOADED
    if _BUDGET_LOADED:
        return
    _BUDGET_LOADED = True
    path = _budget_store_path()
    try:
        if not path.exists():
            return
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return
        for dk, bucket in raw.items():
            if not isinstance(dk, str) or not isinstance(bucket, dict):
                continue
            cleaned: Dict[str, int] = {}
            for acc, cnt in bucket.items():
                try:
                    val = int(cnt)
                except (TypeError, ValueError):
                    continue
                if val > 0:
                    cleaned[str(acc)] = val
            if cleaned:
                _DAILY_ACTION_COUNTS[dk] = cleaned
        _prune_budget_days_locked()
    except Exception as exc:
        logger.debug("Failed to load daily action budget store: %s", exc)


def _persist_budgets_locked() -> None:
    path = _budget_store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(f".tmp.{os.getpid()}")
        payload = json.dumps(_DAILY_ACTION_COUNTS, ensure_ascii=False, sort_keys=True)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception as exc:
        logger.debug("Failed to persist daily action budget store: %s", exc)


def get_daily_action_count(account_name: str, *, day_key: Optional[str] = None) -> int:
    dk = day_key or _today_key()
    with _BUDGET_LOCK:
        _ensure_loaded_locked()
        return int((_DAILY_ACTION_COUNTS.get(dk) or {}).get(account_name, 0))


def check_and_consume_daily_budget(
    account_name: str,
    limit: int,
    *,
    day_key: Optional[str] = None,
) -> tuple[bool, int]:
    """Increment and check daily action count for an account. Returns (allowed, new_or_current_count)."""
    safe_limit = max(0, int(limit or 0))
    dk = day_key or _today_key()
    with _BUDGET_LOCK:
        _ensure_loaded_locked()
        _prune_budget_days_locked()
        bucket = _DAILY_ACTION_COUNTS.setdefault(dk, {})
        cur = int(bucket.get(account_name, 0))
        if safe_limit > 0 and cur >= safe_limit:
            return False, cur
        bucket[account_name] = cur + 1
        _persist_budgets_locked()
        return True, cur + 1


def reset_daily_budgets(*, clear_disk: bool = True) -> None:
    global _BUDGET_LOADED
    with _BUDGET_LOCK:
        _DAILY_ACTION_COUNTS.clear()
        _BUDGET_LOADED = False
        if clear_disk:
            try:
                path = _budget_store_path()
                if path.exists():
                    path.unlink()
            except Exception as exc:
                logger.debug("Failed to remove daily action budget store: %s", exc)


async def maybe_humanize_typing(client: Any, chat_id: Any, *, enabled: bool) -> None:
    """Best-effort send TYPING chat action with short random jitter before messaging."""
    if not enabled or client is None or chat_id is None:
        return
    if not hasattr(client, "send_chat_action"):
        return
    try:
        from pyrogram.enums import ChatAction

        await client.send_chat_action(chat_id, ChatAction.TYPING)
        await asyncio.sleep(random.uniform(0.35, 0.95))
    except Exception as exc:
        logger.debug("maybe_humanize_typing skipped: %s", exc)
