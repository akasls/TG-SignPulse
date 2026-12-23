"""Account anti-dormancy light warmup service (read dialogs, mark read, optional reaction)."""

from __future__ import annotations

import logging
import random
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("backend.warmup")

_POSITIVE_REACTIONS = ("👍", "🔥", "❤️", "👏", "🎉")


def _parse_channels(raw: str) -> List[str]:
    parts = [p.strip() for p in str(raw or "").replace("，", ",").replace("\n", ",").split(",")]
    out: List[str] = []
    for p in parts:
        if not p:
            continue
        clean = p.lstrip("@").strip()
        if clean and clean not in out:
            out.append(clean)
    return out


async def run_account_warmup_sweep(
    *,
    client_factory: Optional[Callable[[str], Any]] = None,
    channels: Optional[List[str]] = None,
    react_enabled: Optional[bool] = None,
    max_accounts: Optional[int] = None,
) -> Dict[str, Any]:
    """Perform gentle organic-like activity across healthy non-quarantined accounts."""
    from backend.services.anti_ban import check_and_consume_daily_budget
    from backend.services.config import get_config_service
    from backend.services.proxy_pool import ProxyCircuitBreakerError, resolve_proxy_for_account
    from backend.utils.tg_session import (
        get_account_status,
        is_account_quarantined,
        list_account_names,
    )

    settings = get_config_service().get_global_settings() or {}
    chan_list = channels if channels is not None else _parse_channels(str(settings.get("warmup_channels") or "@telegram"))
    do_react = bool(settings.get("warmup_react_enabled", True)) if react_enabled is None else bool(react_enabled)
    daily_budget = max(0, int(settings.get("daily_account_action_budget") or 0))
    fallback_global = (str(settings.get("global_proxy") or "")).strip() or None

    accounts = list_account_names()
    if max_accounts is not None and max_accounts > 0:
        accounts = accounts[: int(max_accounts)]

    checked = 0
    warmed = 0
    skipped = 0
    failed = 0
    details: List[Dict[str, Any]] = []

    for acc in accounts:
        checked += 1
        st = get_account_status(acc)
        if st.get("needs_relogin") or str(st.get("status") or "").lower() == "invalid":
            skipped += 1
            details.append({"account": acc, "status": "skipped", "reason": "needs_relogin"})
            continue
        q_flag, q_reason, _ = is_account_quarantined(acc)
        if q_flag:
            skipped += 1
            details.append({"account": acc, "status": "skipped", "reason": f"quarantined: {q_reason}"})
            continue
        if daily_budget > 0:
            allowed, _ = check_and_consume_daily_budget(acc, daily_budget)
            if not allowed:
                skipped += 1
                details.append({"account": acc, "status": "skipped", "reason": "daily_budget_reached"})
                continue

        started_here = False
        client = None
        try:
            if client_factory is not None:
                client = client_factory(acc)
            else:
                from backend.core.config import get_settings as get_app_settings
                from backend.utils.proxy import build_proxy_dict
                from backend.utils.tg_session import (
                    get_account_session_string,
                    get_session_mode,
                    load_session_string_file,
                )
                from tg_signer.core import get_client

                proxy_url = resolve_proxy_for_account(acc, fallback_global=fallback_global, settings=settings)
                proxy_dict = build_proxy_dict(proxy_url) if proxy_url else None
                session_dir = get_app_settings().resolve_session_dir().resolve()
                session_mode = get_session_mode()
                session_str = None
                in_memory = False
                if session_mode == "string" or not (session_dir / f"{acc}.session").exists():
                    session_str = get_account_session_string(acc) or load_session_string_file(session_dir, acc)
                    in_memory = bool(session_str)
                client = get_client(
                    acc,
                    proxy=proxy_dict,
                    workdir=session_dir,
                    session_string=session_str,
                    in_memory=in_memory,
                    no_updates=True,
                )

            if hasattr(client, "is_connected") and not client.is_connected and hasattr(client, "start"):
                await client.start()
                started_here = True

            if hasattr(client, "get_dialogs"):
                try:
                    async for _ in client.get_dialogs(limit=5):
                        pass
                except Exception:
                    pass

            channel_used = ""
            reacted = False
            if chan_list:
                channel_used = random.choice(chan_list)
                if hasattr(client, "read_chat_history"):
                    try:
                        await client.read_chat_history(channel_used)
                    except Exception:
                        pass
                if do_react and hasattr(client, "get_chat_history") and hasattr(client, "send_reaction"):
                    try:
                        latest_mid = None
                        async for msg in client.get_chat_history(channel_used, limit=2):
                            mid = getattr(msg, "id", None)
                            if mid is not None:
                                latest_mid = mid
                                break
                        if latest_mid is not None:
                            await client.send_reaction(channel_used, latest_mid, random.choice(_POSITIVE_REACTIONS))
                            reacted = True
                    except Exception:
                        pass

            warmed += 1
            details.append({"account": acc, "status": "warmed", "channel": channel_used, "reacted": reacted})
        except ProxyCircuitBreakerError as cb_exc:
            skipped += 1
            details.append({"account": acc, "status": "skipped", "reason": str(cb_exc)})
        except Exception as exc:
            failed += 1
            logger.debug("Warmup failed for %s: %s", acc, exc)
            details.append({"account": acc, "status": "failed", "reason": str(exc)[:160]})
        finally:
            if started_here and client is not None and hasattr(client, "stop"):
                try:
                    await client.stop()
                except Exception:
                    pass

    return {
        "checked": checked,
        "warmed": warmed,
        "skipped": skipped,
        "failed": failed,
        "details": details,
    }
