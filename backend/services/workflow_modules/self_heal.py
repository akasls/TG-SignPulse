"""Bot change detection snapshots and AI/heuristic one-click self-heal."""

from __future__ import annotations

import copy
import inspect
import logging
import re
from typing import Any, Dict, List, Optional

from backend.utils.time import utc_now_iso

logger = logging.getLogger("backend.workflows.self_heal")

_CHECKIN_HINT_KEYWORDS = ("签", "打", "领", "奖", "check", "claim", "sign", "daily", "bonus", "reward")
_VERIFY_HINT_KEYWORDS = ("验", "继续", "确认", "完成", "verify", "confirm", "continue", "done")
_ALREADY_SIGNED_PHRASES = ("已签到", "今日已签", "重复签到", "明天再来", "already checked", "already signed")


def _extract_message_buttons(msg: Any) -> List[Dict[str, Any]]:
    buttons: List[Dict[str, Any]] = []
    markup = getattr(msg, "reply_markup", None)
    if markup is None:
        return buttons
    for row in getattr(markup, "inline_keyboard", None) or []:
        for btn in row or []:
            label = str(getattr(btn, "text", "") or "").strip()
            if not label:
                continue
            has_webapp = bool(getattr(getattr(btn, "web_app", None), "url", None))
            buttons.append({"text": label[:80], "kind": "inline", "has_webapp": has_webapp})
    for row in getattr(markup, "keyboard", None) or []:
        for btn in row or []:
            label = btn if isinstance(btn, str) else str(getattr(btn, "text", "") or "").strip()
            if not label:
                continue
            buttons.append({"text": label[:80], "kind": "reply", "has_webapp": False})
    return buttons[:20]


async def capture_failure_snapshot(
    executor: Any,
    client: Any,
    ctx: Dict[str, Any],
    *,
    error_msg: str,
    failed_step_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Best-effort capture recent Bot messages and button layouts when a workflow fails."""
    chat_id = ctx.get("current_chat_id")
    messages_data: List[Dict[str, Any]] = []
    if client is not None and chat_id is not None and hasattr(executor, "_fetch_recent_messages"):
        try:
            recent = await executor._fetch_recent_messages(client, chat_id, limit=4)
            for msg in recent:
                from_user = getattr(msg, "from_user", None)
                if getattr(from_user, "is_self", False):
                    continue
                txt = str(getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()[:400]
                btns = _extract_message_buttons(msg)
                if txt or btns:
                    messages_data.append({"text": txt, "buttons": btns})
                if len(messages_data) >= 3:
                    break
        except Exception as exc:
            logger.debug("capture_failure_snapshot fetch skipped: %s", exc)

    return {
        "captured_at": utc_now_iso(),
        "account_name": str(ctx.get("account_name") or ""),
        "failed_step_id": failed_step_id or None,
        "error": str(error_msg or "")[:400],
        "target": str((ctx.get("trigger_vars") or {}).get("target") or chat_id or ""),
        "messages": messages_data,
    }


def _compute_step_changes(
    old_steps: List[Dict[str, Any]], new_steps: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    old_by_id = {str(s.get("id") or ""): s for s in old_steps if isinstance(s, dict)}
    changes: List[Dict[str, Any]] = []
    for n_step in new_steps:
        if not isinstance(n_step, dict):
            continue
        sid = str(n_step.get("id") or "")
        o_step = old_by_id.get(sid)
        if o_step is None:
            changes.append(
                {
                    "step_id": sid,
                    "step_type": str(n_step.get("type") or ""),
                    "field": "(new_step)",
                    "before": "",
                    "after": str(n_step.get("type") or ""),
                    "reason": "新增补救节点",
                }
            )
            continue
        for k in sorted(set(o_step.keys()) | set(n_step.keys())):
            if k in ("id", "x", "y"):
                continue
            ov = o_step.get(k)
            nv = n_step.get(k)
            if ov != nv:
                changes.append(
                    {
                        "step_id": sid,
                        "step_type": str(n_step.get("type") or ""),
                        "field": k,
                        "before": str(ov if ov is not None else "")[:200],
                        "after": str(nv if nv is not None else "")[:200],
                        "reason": "基于最新消息快照建议调整",
                    }
                )
    return changes


def _heuristic_heal_steps(
    wf: Dict[str, Any], snapshot: Dict[str, Any]
) -> tuple[List[Dict[str, Any]], str]:
    """Deterministic local healer that adapts buttons/keywords from the captured Bot snapshot."""
    steps = copy.deepcopy(wf.get("steps") or [])
    failed_id = str(snapshot.get("failed_step_id") or "")
    err_text = str(snapshot.get("error") or "")
    messages = snapshot.get("messages") or []

    all_buttons: List[Dict[str, Any]] = []
    combined_text = ""
    for m in messages:
        if isinstance(m, dict):
            combined_text += "\n" + str(m.get("text") or "")
            for b in m.get("buttons") or []:
                if isinstance(b, dict) and b.get("text"):
                    all_buttons.append(b)
    low_combined = combined_text.lower()
    reasons: List[str] = []

    target_step = None
    if failed_id:
        for s in steps:
            if str(s.get("id") or "") == failed_id:
                target_step = s
                break
    if target_step is None and steps:
        for s in steps:
            if s.get("type") in ("click_button", "open_webapp", "check_result", "smart_checkin"):
                target_step = s
                break

    if target_step is not None:
        st_type = str(target_step.get("type") or "")
        if st_type == "click_button" and all_buttons:
            cur_btn = str(target_step.get("button_text") or "")
            scored: List[tuple[int, str]] = []
            for b in all_buttons:
                lbl = str(b.get("text") or "").strip()
                if not lbl:
                    continue
                low_lbl = lbl.lower()
                score = 0
                if any(k in low_lbl for k in _CHECKIN_HINT_KEYWORDS):
                    score += 3
                if any(k in low_lbl for k in _VERIFY_HINT_KEYWORDS):
                    score += 1
                if cur_btn and cur_btn.lower() in low_lbl:
                    score += 2
                scored.append((score, lbl))
            scored.sort(key=lambda x: x[0], reverse=True)
            best_label = scored[0][1] if scored else ""
            if best_label and best_label not in cur_btn:
                target_step["button_text"] = best_label if not cur_btn else f"{cur_btn}, {best_label}"
                reasons.append(f"将按钮匹配候选更新为「{target_step['button_text']}」")

        elif st_type == "open_webapp" and all_buttons:
            wa_btns = [str(b["text"]).strip() for b in all_buttons if b.get("has_webapp")]
            if wa_btns:
                cur_btn = str(target_step.get("button_text") or "")
                cand = wa_btns[0]
                if cand not in cur_btn:
                    target_step["button_text"] = cand if not cur_btn else f"{cur_btn}, {cand}"
                    reasons.append(f"检测到新小程序按钮「{cand}」，已补充进匹配列表")

        elif st_type == "check_result":
            cur_ok = str(target_step.get("success_keywords") or "")
            cur_low = cur_ok.lower()
            matched_phrases = [p for p in _ALREADY_SIGNED_PHRASES if p in low_combined and p not in cur_low]
            if matched_phrases:
                add_kw = matched_phrases[0]
                target_step["success_keywords"] = f"{cur_ok}, {add_kw}".strip(", ")
                reasons.append(f"回复中出现「{add_kw}」，已加入成功关键词")

        elif st_type == "smart_checkin" and ("t.me/" in low_combined or "加群" in err_text or "频道" in err_text):
            if not target_step.get("auto_join", False):
                target_step["auto_join"] = True
                reasons.append("检测到需先加群/关注频道，已开启自动加群")

    summary = "；".join(reasons) if reasons else "未发现明显可自动替换的按钮或关键词，请结合快照手动微调。"
    return steps, summary


async def generate_heal_proposal(wf_service: Any, workflow_id: str) -> Dict[str, Any]:
    """Generate a self-heal step diff proposal using AI when configured, else local heuristics."""
    from backend.services.workflows import normalize_step

    wf = wf_service.get_workflow(workflow_id)
    if not wf:
        raise ValueError(f"工作流 {workflow_id} 不存在")

    old_steps = list(wf.get("steps") or [])
    snapshot = wf.get("last_failure_snapshot")
    if not isinstance(snapshot, dict):
        hist = wf_service.get_history(workflow_id, limit=5)
        fallback_err = ""
        fallback_sid = None
        for entry in hist:
            if isinstance(entry, dict) and not entry.get("success", True):
                for ar in entry.get("account_results") or []:
                    if isinstance(ar, dict) and ar.get("status") == "failed":
                        fallback_err = str(ar.get("error") or "")
                        fallback_sid = ar.get("failed_step_id")
                        break
                if fallback_err:
                    break
        snapshot = {
            "captured_at": utc_now_iso(),
            "account_name": "",
            "failed_step_id": fallback_sid,
            "error": fallback_err,
            "target": wf.get("target_bot") or "",
            "messages": [],
        }

    mode = "heuristic"
    proposed_steps: Optional[List[Dict[str, Any]]] = None
    summary = ""

    ai_tools = wf_service._get_ai_tools() if hasattr(wf_service, "_get_ai_tools") else None
    if ai_tools is not None and (snapshot.get("messages") or snapshot.get("error")):
        try:
            import json
            import json_repair

            sys_prompt = (
                "你是 TG-SignPulse 工作流自愈助手。根据失败原因、Bot 最新消息与按钮快照，最小化修复现有 steps。\n"
                "只返回严格 JSON：{\"summary\": \"一句中文说明\", \"steps\": [...]}\n"
                "保持每个原有 step 的 id/type/x/y 不变，只修改需要修正的字段（如 button_text、success_keywords、auto_join 等）。"
            )
            user_prompt = json.dumps(
                {"workflow_name": wf.get("name"), "steps": old_steps, "snapshot": snapshot},
                ensure_ascii=False,
            )
            sig = inspect.signature(ai_tools.get_reply)
            params = [
                p
                for p in sig.parameters.values()
                if p.name != "self"
                and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) >= 2:
                raw_reply = await ai_tools.get_reply(sys_prompt, user_prompt)
            else:
                raw_reply = await ai_tools.get_reply(f"{sys_prompt}\n\n{user_prompt}")
            text_reply = str(raw_reply or "").strip()
            if text_reply.startswith("```"):
                text_reply = re.sub(
                    r"^```(?:json)?\s*|\s*```$", "", text_reply, flags=re.IGNORECASE | re.DOTALL
                ).strip()
            parsed = json_repair.loads(text_reply)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list) and parsed["steps"]:
                proposed_steps = [normalize_step(s) for s in parsed["steps"] if isinstance(s, dict)]
                summary = str(parsed.get("summary") or "AI 已根据最新快照生成修复方案").strip()
                mode = "ai"
        except Exception as exc:
            logger.debug("AI self-heal proposal fallback to heuristic: %s", exc)

    if proposed_steps is None:
        raw_steps, summary = _heuristic_heal_steps(wf, snapshot)
        proposed_steps = [normalize_step(s) for s in raw_steps]

    changes = _compute_step_changes(old_steps, proposed_steps)
    return {
        "workflow_id": str(wf.get("id") or workflow_id),
        "workflow_name": str(wf.get("name") or ""),
        "mode": mode,
        "summary": summary,
        "snapshot": snapshot,
        "changes": changes,
        "proposed_steps": proposed_steps,
    }


def apply_heal_proposal(
    wf_service: Any, workflow_id: str, proposed_steps: List[Dict[str, Any]]
) -> Dict[str, Any]:
    if not isinstance(proposed_steps, list) or not proposed_steps:
        raise ValueError("修复节点列表不能为空")
    updated = wf_service.update_workflow(workflow_id, steps=proposed_steps)
    if hasattr(wf_service, "save_failure_snapshot"):
        wf_service.save_failure_snapshot(workflow_id, None)
    if hasattr(wf_service, "reset_consecutive_failures"):
        wf_service.reset_consecutive_failures(workflow_id)
    return updated
