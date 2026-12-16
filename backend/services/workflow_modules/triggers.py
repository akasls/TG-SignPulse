"""Flexible workflow trigger parsing, next-run computation, and webhook secrets."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Iterable, List, Optional

_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")
_WEEKDAY_CRON_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def normalize_schedule_days_list(days: Optional[Iterable[Any]]) -> List[int]:
    if not days:
        return []
    out: List[int] = []
    seen: set[int] = set()
    for item in days:
        try:
            d = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= d <= 6 and d not in seen:
            seen.add(d)
            out.append(d)
    out.sort()
    return out


def validate_hhmm(raw: Any, default: str = "08:00") -> str:
    cleaned = str(raw or default).strip()
    m = _HHMM_RE.match(cleaned)
    if not m:
        raise ValueError(f"时间格式无效，请使用 HH:MM，例如 08:00（当前: {cleaned}）")
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def normalize_daily_times(
    raw: Any,
    fallback: str = "08:00",
    *,
    strict: bool = True,
) -> List[str]:
    """Normalize multi-slot daily times ('08:00, 12:30, 21:00' or list) into sorted HH:MM list."""
    if raw is None or raw == "" or raw == []:
        return [validate_hhmm(fallback, "08:00")] if fallback else []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[\n,，;；\s]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw if str(p).strip()]
    else:
        parts = []
    if not parts:
        return [validate_hhmm(fallback, "08:00")] if fallback else []
    out: List[str] = []
    seen: set[str] = set()
    for p in parts:
        try:
            norm = validate_hhmm(p, fallback)
        except ValueError:
            if strict:
                raise
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
        if len(out) >= 12:
            break
    out.sort()
    return out or ([validate_hhmm(fallback, "08:00")] if fallback else [])


def normalize_interval_minutes(raw: Any, default: int = 60) -> int:
    try:
        val = int(raw if raw is not None and raw != "" else default)
    except (TypeError, ValueError):
        val = default
    return max(5, min(val, 1440))


def generate_webhook_secret() -> str:
    return secrets.token_urlsafe(24)


def is_hhmm_in_quiet_hours(quiet_hours: Optional[str], now: Optional[datetime] = None) -> bool:
    raw = str(quiet_hours or "").strip()
    if not raw or "-" not in raw:
        return False
    parts = raw.split("-", 1)
    try:
        sh, sm = (int(x) for x in parts[0].strip().split(":")[:2])
        eh, em = (int(x) for x in parts[1].strip().split(":")[:2])
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            return False
    except (ValueError, IndexError):
        return False
    cur = now or datetime.now()
    cur_m = cur.hour * 60 + cur.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def compute_next_run_display(
    *,
    trigger_mode: str,
    schedule_time: str = "08:00",
    daily_times: Optional[List[str]] = None,
    range_start: str = "08:00",
    interval_minutes: int = 60,
    quiet_hours: str = "",
    schedule_days: Optional[List[int]] = None,
    enabled: bool = True,
    now: Optional[datetime] = None,
) -> Optional[str]:
    """Compute next scheduled run display string in local server time."""
    if not enabled or trigger_mode not in ("daily", "range", "interval"):
        return None
    base_now = now or datetime.now()
    allowed_days = set(normalize_schedule_days_list(schedule_days))

    if trigger_mode == "interval":
        step_mins = normalize_interval_minutes(interval_minutes, 60)
        candidate = (base_now + timedelta(minutes=step_mins)).replace(second=0, microsecond=0)
        # Advance out of disallowed weekdays or quiet hours efficiently (bounded <= 8 days)
        for _ in range(400):
            if allowed_days and candidate.weekday() not in allowed_days:
                candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                continue
            if is_hhmm_in_quiet_hours(quiet_hours, candidate):
                candidate += timedelta(minutes=step_mins)
                continue
            return candidate.strftime("%Y-%m-%d %H:%M")
        return candidate.strftime("%Y-%m-%d %H:%M")

    if trigger_mode == "daily":
        clocks = normalize_daily_times(daily_times, schedule_time or "08:00", strict=False)
    else:
        clocks = [range_start or "08:00"]

    parsed_clocks: List[tuple[int, int]] = []
    for c in clocks:
        parts = c.strip().split(":")
        try:
            parsed_clocks.append((int(parts[0]), int(parts[1])))
        except (ValueError, IndexError):
            continue
    if not parsed_clocks:
        return None
    parsed_clocks.sort()

    for offset in range(0, 8):
        day_dt = base_now + timedelta(days=offset)
        if allowed_days and day_dt.weekday() not in allowed_days:
            continue
        for hour, minute in parsed_clocks:
            candidate = day_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate > base_now:
                return candidate.strftime("%Y-%m-%d %H:%M")
    return None
