"""Points ledger aggregation helpers extracted from backend/services/workflows.py."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional


def parse_extracted_number(raw: str) -> tuple[Optional[float], str]:
    text = str(raw or "").strip()
    if not text:
        return None, ""
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*([^\d\s,，;；/()（）]{0,12})", text)
    if not m:
        return None, ""
    try:
        num = float(m.group(1))
    except ValueError:
        return None, ""
    unit = (m.group(2) or "").strip()
    return num, unit


def build_extracted_ledger(
    workflows: List[Dict[str, Any]],
    history_getter: Callable[[str, int], List[Dict[str, Any]]],
    *,
    account_name: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Aggregate extracted points/balances & check-in streaks per (account, workflow)."""
    acc_filter = str(account_name or "").strip()
    wf_name_map = {
        str(w.get("id") or ""): str(w.get("name") or w.get("id") or "")
        for w in workflows
    }
    wf_enabled_map = {
        str(w.get("id") or ""): bool(w.get("enabled", True))
        for w in workflows
    }
    now_date = datetime.now().date()
    rows: List[Dict[str, Any]] = []

    for wf_id, wf_name in wf_name_map.items():
        if not wf_id:
            continue
        history = history_getter(wf_id, 60)
        if not history:
            continue

        by_acc: Dict[str, List[Dict[str, Any]]] = {}
        for entry in reversed(history):
            run_time = str(entry.get("finished_at") or entry.get("started_at") or "").strip()
            for ar in entry.get("account_results") or []:
                if not isinstance(ar, dict):
                    continue
                acc = str(ar.get("account_name") or "").strip()
                if not acc:
                    continue
                if acc_filter and acc != acc_filter:
                    continue
                by_acc.setdefault(acc, []).append(
                    {
                        "time": str(ar.get("finished_at") or run_time),
                        "status": str(ar.get("status") or ""),
                        "extracted": str(ar.get("extracted") or "").strip(),
                    }
                )

        for acc, samples in by_acc.items():
            total_runs = len(samples)
            success_runs = sum(1 for s in samples if s["status"] == "success")
            extracted_samples = [s for s in samples if s["extracted"]]
            if not extracted_samples and success_runs == 0:
                continue

            success_dates = sorted(
                {
                    s["time"][:10]
                    for s in samples
                    if s["status"] == "success" and len(s["time"]) >= 10
                }
            )
            streak = 0
            if success_dates:
                streak = 1
                for i in range(len(success_dates) - 1, 0, -1):
                    try:
                        d_cur = datetime.strptime(success_dates[i], "%Y-%m-%d").date()
                        d_prev = datetime.strptime(success_dates[i - 1], "%Y-%m-%d").date()
                        if (d_cur - d_prev).days == 1:
                            streak += 1
                        else:
                            break
                    except ValueError:
                        break

            latest_raw = extracted_samples[-1]["extracted"] if extracted_samples else ""
            latest_num, unit = parse_extracted_number(latest_raw)
            prev_num: Optional[float] = None
            if len(extracted_samples) >= 2:
                prev_num, _ = parse_extracted_number(extracted_samples[-2]["extracted"])
            delta: Optional[float] = None
            if latest_num is not None and prev_num is not None:
                delta = round(latest_num - prev_num, 4)

            recent_points = []
            for s in extracted_samples[-7:]:
                n_val, _ = parse_extracted_number(s["extracted"])
                recent_points.append(
                    {
                        "date": s["time"][5:10] if len(s["time"]) >= 10 else s["time"],
                        "raw": s["extracted"],
                        "num": n_val,
                    }
                )

            last_updated = samples[-1]["time"]
            success_rate = round((success_runs / total_runs) * 100.0, 1) if total_runs > 0 else 0.0
            consec_failures = 0
            for s in reversed(samples):
                if s["status"] == "success":
                    break
                consec_failures += 1

            days_since_last_success: Optional[int] = None
            if success_dates:
                try:
                    last_ok_date = datetime.strptime(success_dates[-1], "%Y-%m-%d").date()
                    days_since_last_success = max(0, (now_date - last_ok_date).days)
                except ValueError:
                    days_since_last_success = None

            numeric_vals = [
                p["num"] for p in recent_points if p.get("num") is not None
            ]
            avg_daily_delta: Optional[float] = None
            if len(numeric_vals) >= 2:
                step_deltas = [
                    numeric_vals[i] - numeric_vals[i - 1]
                    for i in range(1, len(numeric_vals))
                ]
                avg_daily_delta = round(sum(step_deltas) / len(step_deltas), 4)

            if (
                consec_failures >= 3
                or (days_since_last_success is not None and days_since_last_success >= 7)
                or (total_runs >= 5 and success_runs == 0)
            ):
                health_status = "zombie"
            elif len(numeric_vals) >= 5 and max(numeric_vals[-5:]) == min(numeric_vals[-5:]):
                health_status = "stagnant"
            else:
                health_status = "healthy"

            rows.append(
                {
                    "account_name": acc,
                    "workflow_id": wf_id,
                    "workflow_name": wf_name,
                    "latest_raw": latest_raw,
                    "latest_num": latest_num,
                    "unit": unit,
                    "previous_num": prev_num,
                    "delta": delta,
                    "success_runs": success_runs,
                    "total_runs": total_runs,
                    "streak_days": streak,
                    "last_updated": last_updated,
                    "success_rate": success_rate,
                    "consecutive_failures": consec_failures,
                    "avg_daily_delta": avg_daily_delta,
                    "days_since_last_success": days_since_last_success,
                    "health_status": health_status,
                    "workflow_enabled": wf_enabled_map.get(wf_id, True),
                    "recent_points": recent_points,
                }
            )

    rows.sort(
        key=lambda r: (
            bool(r["latest_raw"]),
            str(r["last_updated"] or ""),
        ),
        reverse=True,
    )
    return rows[: max(1, min(limit, 500))]
