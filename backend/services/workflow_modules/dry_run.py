"""Offline step-by-step workflow Dry-Run simulator (zero Telegram or external network traffic)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from backend.services.workflow_modules.resilience import (
    detect_workflow_cycle,
    has_explicit_branches,
    resolve_condition_branch_target,
    resolve_next_cursor,
)
from backend.utils.names import validate_storage_name
from backend.utils.tg_session import get_account_vars
from backend.utils.url_safety import is_safe_outbound_url, sanitize_var_name


def run_workflow_dry_run(
    *,
    workflow_id: str,
    wf: Dict[str, Any],
    resolved_accounts: List[str],
    targets: List[str],
    has_ai_tools: bool,
    render_template: Callable[[str, Dict[str, str]], str],
    match_monitor: Callable[..., Optional[Dict[str, Any]]],
    sample_reply: str = "",
    account_name: str = "",
    sample_is_self: bool = False,
    sample_is_bot: bool = False,
) -> Dict[str, Any]:
    """Simulate step-by-step workflow execution without touching Telegram or external networks."""
    safe_id = validate_storage_name(workflow_id, field_name="workflow_id")
    sim_account = (account_name or "").strip() or (resolved_accounts[0] if resolved_accounts else "demo_account")
    current_target = targets[0] if targets else ""
    mode = str(wf.get("trigger_mode") or "manual")
    sample_text = str(sample_reply or "").strip() or "签到成功，今日获得 68 积分，当前余额 520 积分"

    now = datetime.now()
    sim_vars: Dict[str, str] = {
        "account": sim_account,
        "workflow": str(wf.get("name") or safe_id),
        "target": current_target or "(未指定目标)",
        "chat_title": current_target or "示例群组/机器人",
        "sender": "DemoUser",
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "text": sample_text,
        "last_reply": sample_text,
        "extracted": "",
        "keyword": "",
        "match": "",
        "group1": "",
        "referral_code": "DEMO_REF_CODE",
        "referral_source": sim_account,
        "url": "https://t.me/demo_chat/1001",
    }
    try:
        for vk, vv in get_account_vars(sim_account).items():
            sim_vars[f"var.{vk}"] = vv
    except Exception:
        pass

    triggered = True
    trigger_summary = ""
    if mode == "monitor":
        mon_cfg = wf.get("monitor_config") or {}
        match_info = match_monitor(
            mon_cfg,
            sample_text,
            is_self=sample_is_self,
            is_bot=sample_is_bot,
        )
        if match_info is None:
            triggered = False
            trigger_summary = "示例消息未命中监控规则（可能未含关键词、命中了排除词，或被忽略自身/机器人过滤）"
        else:
            sim_vars["keyword"] = str(match_info.get("keyword") or "")
            sim_vars["match"] = str(match_info.get("match") or "")
            sim_vars["group1"] = str(match_info.get("group1") or "")
            trigger_summary = f"命中监控关键词「{sim_vars['keyword']}」" + (
                f"，捕获分组1=「{sim_vars['group1']}」" if sim_vars["group1"] else ""
            )
    else:
        trigger_summary = f"触发账号 {sim_account}（共匹配 {len(resolved_accounts)} 个账号），目标 {', '.join(targets) if targets else '未填'}"

    trace: List[Dict[str, Any]] = []
    extracted_vals: List[str] = []
    overall_ok = True
    halted = not triggered

    def _split_kw(raw_str: Any) -> List[str]:
        parts = str(raw_str or "").replace("，", ",").replace("\n", ",").split(",")
        return [p.strip() for p in parts if p.strip()]

    all_steps = wf.get("steps") or []
    wf_edges = list(wf.get("edges") or [])
    valid_step_ids = {str(s.get("id") or "") for s in all_steps if s.get("id")}
    step_index_by_id = {str(s.get("id") or ""): i for i, s in enumerate(all_steps) if s.get("id")}

    cycle = detect_workflow_cycle(all_steps, wf_edges)
    if cycle:
        overall_ok = False
        halted = True
        trace.append({
            "index": 1,
            "id": cycle[0],
            "type": "condition",
            "status": "error",
            "target": current_target,
            "summary": f"检测到循环连线：{' → '.join(cycle)}",
            "detail": "请断开闭环连线后再执行或演练。",
            "rendered_preview": "",
        })

    cursor: Optional[int] = 0 if (all_steps and not halted) else None
    visited_indices: set[int] = set()
    exec_guard = 0
    max_execs = max(len(all_steps) * 2 + 4, 20)

    while cursor is not None and 0 <= cursor < len(all_steps) and not halted:
        if exec_guard >= max_execs:
            overall_ok = False
            trace.append({
                "index": cursor + 1,
                "id": str(all_steps[cursor].get("id") or f"s_{cursor + 1}"),
                "type": str(all_steps[cursor].get("type") or ""),
                "status": "error",
                "target": current_target,
                "summary": "演练步数超过安全上限，已中止",
                "detail": "请检查是否存在循环分支连线。",
                "rendered_preview": "",
            })
            break
        exec_guard += 1
        visited_indices.add(cursor)
        step = all_steps[cursor]
        idx = cursor + 1
        st_type = str(step.get("type") or "")
        step_id = str(step.get("id") or f"s_{idx}")
        jump_id: Optional[str] = None

        if step.get("enabled") is False:
            trace.append({
                "index": idx,
                "id": step_id,
                "type": st_type,
                "status": "skipped",
                "target": current_target,
                "summary": "该节点已禁用，跳过执行",
                "detail": "",
                "rendered_preview": "",
            })
            cursor = resolve_next_cursor(step, cursor, all_steps, step_index_by_id, wf_edges, None)
            continue

        eff_target = str(step.get("target") or "").strip() or current_target

        if st_type == "smart_checkin":
            hint = str(step.get("action_hint") or "").strip()
            succ_kws = _split_kw(step.get("success_keywords")) or [
                "签到成功", "已签到", "打卡成功", "领取成功", "获得", "积分", "金币", "成功",
            ]
            fail_kws = _split_kw(step.get("failure_keywords")) or [
                "黑名单", "已封禁", "签到失败", "验证失败", "维护中",
            ]
            ex_re = str(step.get("extract_regex") or "").strip() or (
                r"(\d+(?:\.\d+)?)\s*(?:积分|金币|分|GB|MB|天|元)"
            )
            save_var = sanitize_var_name(step.get("save_as"), default="")
            sample_lower = sample_text.lower()
            fail_hit = next((k for k in fail_kws if k.lower() in sample_lower), None)
            succ_hit = next((k for k in succ_kws if k.lower() in sample_lower), None)
            ex_val = ""
            if sample_text and ex_re:
                try:
                    m = re.search(ex_re, sample_text)
                    if m:
                        ex_val = (m.group(1) if m.groups() else m.group(0)).strip()
                        if ex_val:
                            extracted_vals.append(ex_val)
                            sim_vars["extracted"] = ", ".join(extracted_vals)
                            if save_var:
                                sim_vars[save_var] = ex_val
                except re.error:
                    pass
            caps = []
            if step.get("auto_join", True):
                caps.append("自动加群")
            if step.get("auto_verify", True):
                caps.append("自动过小程序/算术/AI验证")
            action_desc = f"优先「{hint}」" if hint else "自动识别签到按钮或 /checkin"
            if fail_hit:
                overall_ok = False
                halted = True
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": eff_target,
                    "summary": f"智能签到命中失败词「{fail_hit}」",
                    "detail": f"{action_desc} · {' + '.join(caps)}",
                    "rendered_preview": sample_text[:120],
                })
            else:
                detail_parts = [action_desc] + caps
                if succ_hit:
                    detail_parts.append(f"命中「{succ_hit}」")
                if ex_val:
                    detail_parts.append(f"提取={ex_val}" + (f" -> {{{save_var}}}" if save_var else ""))
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": eff_target,
                    "summary": f"智能签到闭环（{eff_target or '当前目标'}）",
                    "detail": " · ".join(detail_parts),
                    "rendered_preview": ex_val,
                })
        elif st_type == "switch_target":
            nxt = str(step.get("target") or "").strip()
            if not nxt:
                overall_ok = False
                halted = True
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": current_target, "summary": "缺少目标会话", "detail": "请填写要切换的目标机器人或群组。", "rendered_preview": "",
                })
            else:
                current_target = nxt
                sim_vars["target"] = nxt
                sim_vars["chat_title"] = "收藏夹" if nxt.lower() == "me" else nxt
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": current_target, "summary": f"后续目标已切换为 {nxt}",
                    "detail": "同时发送 /start" if step.get("auto_start") else "", "rendered_preview": "",
                })
        elif st_type == "send_message":
            rendered = render_template(str(step.get("text") or ""), sim_vars)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass" if rendered else "error",
                "target": eff_target, "summary": f"模拟发送消息到 {eff_target or '当前会话'}",
                "detail": f"等待回复 {step.get('wait_reply_seconds', 2)}s", "rendered_preview": rendered,
            })
            if not rendered:
                overall_ok = False
        elif st_type == "click_button":
            btn = str(step.get("button_text") or "").strip()
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass" if btn else "error",
                "target": eff_target, "summary": f"查找并点击包含「{btn}」的按钮" if btn else "未填写按钮文字",
                "detail": f"超时 {step.get('wait_timeout', 15)}s" + (" · 找不到时忽略" if step.get("optional") else ""),
                "rendered_preview": "",
            })
            if not btn:
                overall_ok = False
        elif st_type == "condition":
            op = str(step.get("operator") or "contains").lower()
            src_tpl = str(step.get("source_template") or "").strip()
            eval_text = render_template(src_tpl, sim_vars) if src_tpl else sample_text
            raw_kw_rendered = render_template(str(step.get("keywords") or "").strip(), sim_vars)
            kws = _split_kw(raw_kw_rendered)
            on_match = str(step.get("on_match") or "stop_success")
            matched = False
            hit_kw = ""
            if op in ("gte", "lte", "gt", "lt", "eq_num"):
                num_re = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")
                lhs_src = render_template(src_tpl, sim_vars) if src_tpl else (extracted_vals[-1] if extracted_vals else sample_text)
                m_lhs = num_re.search(str(lhs_src or ""))
                m_rhs = num_re.search(str(raw_kw_rendered or ""))
                if m_lhs and m_rhs:
                    lhs = float(m_lhs.group(0).replace(",", ""))
                    rhs = float(m_rhs.group(0).replace(",", ""))
                    if op == "gte":
                        matched = lhs >= rhs
                    elif op == "lte":
                        matched = lhs <= rhs
                    elif op == "gt":
                        matched = lhs > rhs
                    elif op == "lt":
                        matched = lhs < rhs
                    else:
                        matched = abs(lhs - rhs) < 1e-9
                    hit_kw = f"{lhs:g} {op} {rhs:g}"
                else:
                    hit_kw = f"无法解析数值 ({lhs_src!r} vs {raw_kw_rendered!r})"
            elif op == "regex":
                for pat in kws:
                    try:
                        if re.search(pat, eval_text, re.IGNORECASE):
                            matched = True
                            hit_kw = pat
                            break
                    except re.error:
                        pass
            elif op == "not_contains":
                matched = all(k.lower() not in eval_text.lower() for k in kws) if kws else False
                hit_kw = "均未包含"
            else:
                for k in kws:
                    if k.lower() in eval_text.lower():
                        matched = True
                        hit_kw = k
                        break
            if has_explicit_branches(step):
                branch_target = resolve_condition_branch_target(step, matched)
                if branch_target and branch_target in valid_step_ids:
                    jump_id = branch_target
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type,
                        "status": "pass",
                        "target": eff_target,
                        "summary": f"条件判断：{'命中 (True)' if matched else '未命中 (False)'}（{hit_kw or ', '.join(kws)}）→ 跳转分支节点 {branch_target}",
                        "detail": f"基于示例文本：{sample_text[:80]}",
                        "rendered_preview": "",
                    })
                else:
                    halted = True
                    trace.append({
                        "index": idx, "id": step_id, "type": st_type,
                        "status": "stopped",
                        "target": eff_target,
                        "summary": f"条件判断：{'命中 (True)' if matched else '未命中 (False)'}（{hit_kw or ', '.join(kws)}）→ 该分支结束",
                        "detail": f"基于示例文本：{sample_text[:80]}",
                        "rendered_preview": "",
                    })
            else:
                should_stop = (on_match == "stop_success" and matched) or (on_match == "continue" and not matched)
                if should_stop:
                    halted = True
                trace.append({
                    "index": idx, "id": step_id, "type": st_type,
                    "status": "stopped" if should_stop else "pass",
                    "target": eff_target,
                    "summary": f"条件判断：{'命中' if matched else '未命中'}（{hit_kw or ', '.join(kws)}）→ {'提前正常结束' if should_stop else '继续后续节点'}",
                    "detail": f"基于示例文本：{sample_text[:80]}",
                    "rendered_preview": "",
                })
        elif st_type == "check_result":
            s_kws = _split_kw(step.get("success_keywords"))
            f_kws = _split_kw(step.get("failure_keywords"))
            ex_re = str(step.get("extract_regex") or "").strip()
            save_var = sanitize_var_name(step.get("save_as"), default="")
            fail_hit = next((k for k in f_kws if k.lower() in sample_text.lower()), None)
            succ_hit = next((k for k in s_kws if k.lower() in sample_text.lower()), None)
            if fail_hit:
                overall_ok = False
                if step.get("on_error") != "continue":
                    halted = True
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": eff_target, "summary": f"验证失败：命中失败关键词「{fail_hit}」",
                    "detail": sample_text[:100], "rendered_preview": "",
                })
            elif s_kws and not succ_hit:
                overall_ok = False
                if step.get("on_error") != "continue":
                    halted = True
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": eff_target, "summary": f"验证失败：未命中成功关键词（{', '.join(s_kws)}）",
                    "detail": sample_text[:100], "rendered_preview": "",
                })
            else:
                ex_val = ""
                if ex_re:
                    try:
                        m = re.search(ex_re, sample_text)
                        if m:
                            ex_val = (m.group(1) if m.groups() else m.group(0)).strip()
                            if ex_val:
                                extracted_vals.append(ex_val)
                                sim_vars["extracted"] = ", ".join(extracted_vals)
                                if save_var:
                                    sim_vars[save_var] = ex_val
                    except re.error:
                        pass
                detail_parts = []
                if succ_hit:
                    detail_parts.append(f"命中「{succ_hit}」")
                if ex_val:
                    detail_parts.append(f"提取={ex_val}" + (f" -> {{{save_var}}}" if save_var else ""))
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": eff_target, "summary": "结果验证通过" + (f"（{' · '.join(detail_parts)}）" if detail_parts else ""),
                    "detail": "", "rendered_preview": ex_val,
                })
        elif st_type == "push_notify":
            title_r = render_template(str(step.get("title") or ""), sim_vars)
            body_r = render_template(str(step.get("body") or ""), sim_vars)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass",
                "target": str(step.get("channel") or "default"),
                "summary": f"模拟推送通知（渠道: {step.get('channel') or 'default'}）",
                "detail": f"标题：{title_r}",
                "rendered_preview": body_r,
            })
        elif st_type == "open_webapp":
            btn_lbl = str(step.get("button_text") or "").strip()
            raw_url = render_template(str(step.get("webapp_url") or "").strip(), sim_vars)
            safe = (not raw_url) or is_safe_outbound_url(raw_url)
            save_prefix = sanitize_var_name(step.get("save_as"), default="webapp")
            mock_init_data = "query_id=AAHdF6IQAAAAAN0XohDhrOrc&user=%7B%22id%22%3A123456%7D&hash=mock_sig"
            mock_url = raw_url or "https://miniapp.example.com/checkin"
            if safe:
                sim_vars["webapp.url"] = mock_url
                sim_vars["webapp.init_data"] = mock_init_data
                sim_vars[f"{save_prefix}_url"] = mock_url
                sim_vars[f"{save_prefix}_init_data"] = mock_init_data
                sim_vars["webapp.status"] = "200"
                if step.get("captcha_auto_solve"):
                    mock_cookies = "cf_clearance=mock_cf_clearance"
                    mock_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"
                    mock_token = "0.mock_turnstile_token"
                    mock_page_text = "签到成功！今日获得 +10 积分"
                    sim_vars["webapp.cookies"] = mock_cookies
                    sim_vars["webapp.cf_clearance"] = "mock_cf_clearance"
                    sim_vars["webapp.user_agent"] = mock_ua
                    sim_vars["webapp.turnstile_token"] = mock_token
                    sim_vars["webapp.captcha_token"] = mock_token
                    sim_vars["webapp.page_text"] = mock_page_text
                    sim_vars[f"{save_prefix}_cookies"] = mock_cookies
                    sim_vars[f"{save_prefix}_cf_clearance"] = "mock_cf_clearance"
                    sim_vars[f"{save_prefix}_user_agent"] = mock_ua
                    sim_vars[f"{save_prefix}_turnstile_token"] = mock_token
                    sim_vars[f"{save_prefix}_captcha_token"] = mock_token
                    sim_vars[f"{save_prefix}_page_text"] = mock_page_text
            else:
                overall_ok = False
            post_click_note = ""
            if str(step.get("post_click_text") or step.get("post_click_selector") or "").strip():
                post_click_note = f"页内点击「{step.get('post_click_text') or step.get('post_click_selector')}」 · "
            confirm_btn = str(step.get("confirm_button_text") or "").strip()
            confirm_note = f"验证后点击「{confirm_btn}」 · " if confirm_btn else ""
            opt_note = "未出现则跳过 · " if step.get("optional") else ""
            auto_note = f"自动过人机验证 · {post_click_note}{confirm_note}{opt_note}" if step.get("captcha_auto_solve") else f"{confirm_note}{opt_note}"
            trace.append({
                "index": idx,
                "id": step_id,
                "type": st_type,
                "status": "pass" if safe else "error",
                "target": raw_url or eff_target,
                "summary": (
                    f"模拟小程序验证（{btn_lbl or raw_url or '自动匹配按钮'}）"
                    f"{f' → 点「{confirm_btn}」' if confirm_btn else ''}"
                    if safe
                    else f"小程序直连 URL 校验不通过：{raw_url}"
                ),
                "detail": auto_note.rstrip(" ·") or "直接打开小程序并提取 initData",
                "rendered_preview": mock_init_data if safe else "",
            })
        elif st_type == "http_request":
            method = str(step.get("method") or "POST").upper()
            url_r = render_template(str(step.get("url") or "").strip(), sim_vars)
            body_r = render_template(str(step.get("body") or "").strip(), sim_vars)
            safe = is_safe_outbound_url(url_r)
            if not safe:
                overall_ok = False
            else:
                save_var = sanitize_var_name(step.get("save_as"), default="http_value")
                sim_vars["http_status"] = "200"
                sim_vars[save_var] = "<mock_http_value>"
            trace.append({
                "index": idx, "id": step_id, "type": st_type,
                "status": "pass" if safe else "error",
                "target": url_r or "(未填URL)",
                "summary": f"模拟 {method} {url_r}" if safe else f"URL 校验不通过：{url_r or '空'}",
                "detail": f"期望状态 {step.get('expect_status', '2xx')} · 超时 {step.get('timeout', 10)}s",
                "rendered_preview": body_r,
            })
        elif st_type == "reply_message":
            rendered = render_template(str(step.get("text") or ""), sim_vars)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass" if rendered else "error",
                "target": eff_target, "summary": "在原群快捷回复",
                "detail": "引用触发消息" if step.get("quote_trigger", True) else "直接发送",
                "rendered_preview": rendered,
            })
        elif st_type == "forward_message":
            tgt_c = str(step.get("target_chat") or "me")
            prefix_r = render_template(str(step.get("copy_prefix") or ""), sim_vars)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass",
                "target": tgt_c, "summary": f"{'复制发送' if step.get('mode') == 'copy' else '转发'}到 {tgt_c}",
                "detail": f"前缀：{prefix_r}" if prefix_r else "",
                "rendered_preview": f"{prefix_r}\n{sample_text}".strip() if prefix_r else sample_text[:120],
            })
        elif st_type == "set_var":
            var_name = sanitize_var_name(step.get("var_name"), default="")
            rendered = render_template(str(step.get("value_template") if step.get("value_template") is not None else "{extracted}"), sim_vars).strip()
            if var_name:
                if bool(step.get("increment", False)):
                    num_re = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")
                    cur_m = num_re.search(str(sim_vars.get(f"var.{var_name}") or sim_vars.get(var_name) or "0"))
                    del_m = num_re.search(rendered or "0")
                    total = (float(cur_m.group(0).replace(",", "")) if cur_m else 0.0) + (float(del_m.group(0).replace(",", "")) if del_m else 0.0)
                    rendered = str(int(round(total))) if abs(total - round(total)) < 1e-9 else f"{total:.4f}".rstrip("0").rstrip(".")
                sim_vars[var_name] = rendered
                sim_vars[f"var.{var_name}"] = rendered
            trace.append({
                "index": idx, "id": step_id, "type": st_type,
                "status": "pass" if var_name else "error",
                "target": var_name or "(未命名)",
                "summary": f"模拟设置变量 {{{var_name}}} = {rendered}" if var_name else "缺少变量名",
                "detail": "模拟模式不会写入 accounts.json" if step.get("persist_to_account", True) else "仅本次流程内有效",
                "rendered_preview": rendered,
            })
        elif st_type == "run_workflow":
            target_wf_id = str(step.get("target_workflow_id") or "").strip()
            if not target_wf_id:
                overall_ok = False
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": "(未选择)", "summary": "缺少目标子工作流 ID",
                    "detail": "请在节点设置中选择要触发的子工作流。", "rendered_preview": "",
                })
            elif target_wf_id == safe_id:
                overall_ok = False
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "error",
                    "target": target_wf_id, "summary": "检测到自循环调用（不能触发自身）",
                    "detail": "请改为选择其他子工作流。", "rendered_preview": "",
                })
            else:
                mode_lbl = "同步等待完成" if bool(step.get("wait_completion", True)) else "异步触发"
                trace.append({
                    "index": idx, "id": step_id, "type": st_type, "status": "pass",
                    "target": target_wf_id, "summary": f"模拟级联触发子工作流 {target_wf_id}（{mode_lbl}）",
                    "detail": f"透传变量: {step.get('pass_vars') or '*'}",
                    "rendered_preview": target_wf_id,
                })
        elif st_type == "react_message":
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass",
                "target": eff_target,
                "summary": f"模拟发送表情互动 ({step.get('emojis') or '👍'}) x{step.get('count', 1)}",
                "detail": "标记已读: " + ("是" if step.get("mark_read", True) else "否"),
                "rendered_preview": str(step.get("emojis") or "👍"),
            })
        elif st_type == "loop":
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass",
                "target": str(step.get("target_step_id") or "prev"),
                "summary": f"模拟循环节点（上限 {step.get('max_iterations', 3)} 次）",
                "detail": f"终止条件: {step.get('break_pattern') or '无'}",
                "rendered_preview": "",
            })
        elif st_type == "run_script":
            sp = str(step.get("script_path") or "").strip()
            script_ok = False
            detail_msg = ""
            try:
                from backend.services.scripts import resolve_script_path

                resolve_script_path(sp, must_exist=True)
                script_ok = True
                detail_msg = f"超时上限 {step.get('timeout_seconds', 180)}s（模拟演练不真实执行子进程）"
            except Exception as exc:
                overall_ok = False
                detail_msg = str(exc)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass" if script_ok else "error",
                "target": sp,
                "summary": f"模拟执行本地脚本 {sp}" if script_ok else f"本地脚本不可用: {sp}",
                "detail": detail_msg,
                "rendered_preview": sp,
            })
        elif st_type == "ai_reply":
            prompt_r = render_template(str(step.get("prompt") or ""), sim_vars)
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass" if has_ai_tools else "stopped",
                "target": str(step.get("action") or "push"),
                "summary": f"AI 处理（动作: {step.get('action') or 'push'}）" + ("" if has_ai_tools else " · 提示：尚未配置 AI Key"),
                "detail": f"Prompt：{prompt_r[:90]}",
                "rendered_preview": "",
            })
        else:
            trace.append({
                "index": idx, "id": step_id, "type": st_type, "status": "pass",
                "target": eff_target, "summary": f"模拟执行节点 {st_type}",
                "detail": "", "rendered_preview": "",
            })

        if halted:
            break
        cursor = resolve_next_cursor(step, cursor, all_steps, step_index_by_id, wf_edges, jump_id)

    # Append unvisited steps (untaken sibling branches or steps after early halt) as skipped
    for u_idx, u_step in enumerate(all_steps):
        if u_idx in visited_indices:
            continue
        u_id = str(u_step.get("id") or f"s_{u_idx + 1}")
        u_type = str(u_step.get("type") or "")
        if any(item.get("id") == u_id for item in trace):
            continue
        trace.append({
            "index": u_idx + 1,
            "id": u_id,
            "type": u_type,
            "status": "skipped",
            "target": current_target,
            "summary": "前序节点已终止流程，未执行" if halted else "条件分支未走此路径，已跳过",
            "detail": "",
            "rendered_preview": "",
        })
    trace.sort(key=lambda item: int(item.get("index") or 0))

    return {
        "ok": overall_ok and triggered,
        "triggered": triggered,
        "trigger_summary": trigger_summary,
        "resolved_accounts": resolved_accounts,
        "targets": targets,
        "final_vars": {k: v for k, v in sim_vars.items() if v},
        "steps": trace,
    }
