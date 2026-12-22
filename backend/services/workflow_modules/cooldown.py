"""Dynamic Bot cooldown parser and one-shot APScheduler rescheduler."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger("backend.workflows.cooldown")

_MIN_COOLDOWN_SECONDS = 10
_MAX_COOLDOWN_SECONDS = 72 * 3600

# Trigger phrases ensuring we only parse cooldown texts, not random numbers/timestamps
_COOLDOWN_CONTEXT_RE = re.compile(
    r"(?:冷却|稍后|再来|重试|等待|下一次|下次|距离|倒计时|remaining|cooldown|wait|try again|come back|next claim|available in)",
    flags=re.I,
)
_CLOCK_RE = re.compile(r"\b(\d{1,2}):([0-5]\d):([0-5]\d)\b")
_ZH_DUR_RE = re.compile(
    r"(?:(\d+)\s*(?:天|日))?\s*(?:(\d+)\s*(?:小时|时|个?钟头))?\s*(?:(\d+)\s*(?:分钟|分))?\s*(?:(\d+)\s*秒)?"
)
_EN_DUR_RE = re.compile(
    r"(?:(\d+)\s*d(?:ays?)?)?\s*(?:(\d+)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\s*(?:(\d+)\s*s(?:ec(?:ond)?s?)?)?",
    flags=re.I,
)


def parse_cooldown_seconds(text: str, *, buffer_seconds: int = 15) -> Optional[int]:
    """Parse remaining cooldown duration from a Bot reply/error into bounded seconds."""
    raw = str(text or "").strip()
    if not raw or not _COOLDOWN_CONTEXT_RE.search(raw):
        return None

    total: Optional[int] = None

    m_clk = _CLOCK_RE.search(raw)
    if m_clk:
        h, m, s = int(m_clk.group(1)), int(m_clk.group(2)), int(m_clk.group(3))
        cand = h * 3600 + m * 60 + s
        if cand > 0:
            total = cand

    if total is None:
        for pat in (_ZH_DUR_RE, _EN_DUR_RE):
            best = 0
            for match in pat.finditer(raw):
                d_s, h_s, m_s, s_s = match.groups()
                if not any((d_s, h_s, m_s, s_s)):
                    continue
                cand = (
                    int(d_s or 0) * 86400
                    + int(h_s or 0) * 3600
                    + int(m_s or 0) * 60
                    + int(s_s or 0)
                )
                if cand > best:
                    best = cand
            if best > 0:
                total = best
                break

    if total is None or total <= 0:
        return None
    total += max(0, int(buffer_seconds))
    return max(_MIN_COOLDOWN_SECONDS, min(total, _MAX_COOLDOWN_SECONDS))


def schedule_dynamic_cooldown_run(
    workflow_id: str,
    account_name: str,
    delay_seconds: int,
) -> Optional[str]:
    """Schedule a single one-shot workflow retry after a parsed cooldown duration."""
    safe_delay = max(_MIN_COOLDOWN_SECONDS, min(int(delay_seconds or 0), _MAX_COOLDOWN_SECONDS))
    run_at = datetime.now(timezone.utc) + timedelta(seconds=safe_delay)

    from backend import scheduler as sched_mod

    sched = getattr(sched_mod, "scheduler", None)
    if sched is None:
        return None

    async def _run_cooldown_followup() -> None:
        from backend.services.workflows import get_workflow_service

        svc = get_workflow_service()
        wf = svc.get_workflow(workflow_id)
        if not wf or not wf.get("enabled", True):
            return
        if svc.is_workflow_running(workflow_id):
            return
        try:
            await svc.start_workflow_run(
                workflow_id,
                account_names=[account_name] if account_name else None,
                is_auto_retry=True,
            )
        except Exception as exc:
            logger.warning("Dynamic cooldown run failed for %s/%s: %s", workflow_id, account_name, exc)

    try:
        from apscheduler.triggers.date import DateTrigger

        job_id = f"wf-cd-{workflow_id}-{account_name or 'all'}"
        sched.add_job(
            _run_cooldown_followup,
            trigger=DateTrigger(run_date=run_at),
            id=job_id,
            replace_existing=True,
        )
        return run_at.isoformat()
    except Exception as exc:
        logger.warning("Failed to schedule dynamic cooldown job: %s", exc)
        return None
