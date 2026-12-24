"""Workflow failure root-cause diagnostics and pre-flight configuration health checks."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from backend.utils.tg_session import get_accounts_by_tag
from backend.utils.url_safety import is_safe_outbound_url, validate_safe_regex


def diagnose_workflow_failures_data(
    wf: Dict[str, Any],
    history: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Analyze recent workflow execution history and emit actionable root-cause findings & 1-click fixes."""
    workflow_id = str(wf.get("id") or "")
    failed_samples: List[Dict[str, str]] = []
    for run in history:
        for ar in run.get("account_results") or []:
            if not isinstance(ar, dict):
                continue
            if ar.get("status") == "failed" or ar.get("error"):
                failed_samples.append(
                    {
                        "account": str(ar.get("account_name") or ""),
                        "error": str(ar.get("error") or ""),
                        "reply": str(ar.get("last_reply") or ""),
                    }
                )
        if run.get("success") is False and not (run.get("account_results") or []):
            logs_tail = " ".join(str(x) for x in (run.get("logs") or [])[-6:])
            failed_samples.append({"account": "", "error": logs_tail, "reply": ""})

    buckets: Dict[str, Dict[str, Any]] = {}

    def _hit(code: str, account: str, snippet: str) -> None:
        b = buckets.setdefault(code, {"count": 0, "accounts": [], "sample": ""})
        b["count"] += 1
        if account and account not in b["accounts"]:
            b["accounts"].append(account)
        if snippet and not b["sample"]:
            b["sample"] = snippet[:160]

    for sample in failed_samples:
        combined = f"{sample['error']} {sample['reply']}".lower()
        acc = sample["account"]
        if any(k in combined for k in ("floodwait", "flood_wait", "too many requests", "速率限制", "频繁")):
            _hit("flood_wait", acc, sample["error"])
        if any(k in combined for k in ("auth_key", "session_revoked", "unauthorized", "未授权", "登录已失效", "user_deactivated")):
            _hit("auth_expired", acc, sample["error"])
        if any(k in combined for k in ("未找到按钮", "button", "找不到按钮", "未匹配按钮")):
            _hit("button_not_found", acc, sample["error"])
        if any(k in combined for k in ("加入群", "加入频道", "关注频道", "未加入", "人机验证", "captcha", "验证失败", "verify")):
            _hit("group_verify_required", acc, sample["error"] or sample["reply"])
        if any(k in combined for k in ("timeout", "超时", "connection", "proxy", "无法连接", "network", "dns")):
            _hit("network_proxy", acc, sample["error"])
        if any(k in combined for k in ("验证结果", "未命中成功", "命中失败关键词", "check_result")):
            _hit("check_result_mismatch", acc, sample["error"] or sample["reply"])

    findings: List[Dict[str, Any]] = []
    rule_meta = {
        "flood_wait": {
            "severity": "high",
            "title": "触发 Telegram 速率限制 (FloodWait)",
            "explanation": "多账号或多步骤请求过于密集。建议拉大账号与目标间隔、为步骤补充随机等待并启用随机时段触发。",
            "patch_id": "increase_intervals",
            "patch_label": "一键拉大间隔并随机防风控",
            "action_hint": None,
        },
        "auth_expired": {
            "severity": "high",
            "title": "部分账号 Session 已失效或被登出",
            "explanation": "这些账号在 Telegram 端已失效，请前往「账号管理」重新扫码或导入新 Session String。",
            "patch_id": None,
            "patch_label": None,
            "action_hint": "open_accounts",
        },
        "button_not_found": {
            "severity": "medium",
            "title": "未找到目标按钮（按钮文字变更或未先发 /start）",
            "explanation": "机器人回复可能慢于等待超时，或需要重新发送 /start 唤出菜单。",
            "patch_id": "enable_auto_start_and_timeout",
            "patch_label": "一键开启自动 /start 并延长等待至 25s",
            "action_hint": None,
        },
        "group_verify_required": {
            "severity": "medium",
            "title": "机器人要求先加入频道/群组或完成入群验证",
            "explanation": "可在流程最前面自动插入「自动加群并过验证」节点，满足前置条件后再执行签到。",
            "patch_id": "insert_auto_join_verify",
            "patch_label": "一键前置「自动加群+过验证」节点",
            "action_hint": None,
        },
        "network_proxy": {
            "severity": "medium",
            "title": "网络或代理连接超时",
            "explanation": "可能是代理波动或 Telegram DC 瞬时抖动。建议开启失败 15 分钟自动重跑并在设置页测试代理连通性。",
            "patch_id": "enable_auto_retry",
            "patch_label": "一键开启失败 15 分钟自动重跑",
            "action_hint": "open_settings",
        },
        "check_result_mismatch": {
            "severity": "low",
            "title": "验证结果关键词或正则未命中",
            "explanation": "机器人回复文案可能已微调，建议用「模拟演练」粘贴最新回复测试关键词与提取正则。",
            "patch_id": None,
            "patch_label": None,
            "action_hint": "open_dry_run",
        },
    }

    for code in (
        "auth_expired",
        "flood_wait",
        "group_verify_required",
        "button_not_found",
        "network_proxy",
        "check_result_mismatch",
    ):
        if code in buckets:
            meta = rule_meta[code]
            b = buckets[code]
            findings.append(
                {
                    "code": code,
                    "severity": meta["severity"],
                    "title": meta["title"],
                    "explanation": meta["explanation"],
                    "occurrences": b["count"],
                    "affected_accounts": b["accounts"][:8],
                    "sample_error": b["sample"],
                    "patch_id": meta["patch_id"],
                    "patch_label": meta["patch_label"],
                    "action_hint": meta["action_hint"],
                }
            )

    if not findings:
        if wf.get("trigger_mode") in ("daily", "range") and int(wf.get("retry_failed_after_minutes") or 0) == 0:
            findings.append(
                {
                    "code": "resilience_retry_tip",
                    "severity": "info",
                    "title": "建议为定时任务开启失败自动补跑",
                    "explanation": "近期无失败记录，开启失败后 15 分钟自动仅重跑失败账号可进一步提升夜间无人值守成功率。",
                    "occurrences": 0,
                    "affected_accounts": [],
                    "sample_error": "",
                    "patch_id": "enable_auto_retry",
                    "patch_label": "一键开启 15 分钟失败补跑",
                    "action_hint": None,
                }
            )

    return {
        "workflow_id": workflow_id,
        "analyzed_runs": len(history),
        "failed_samples": len(failed_samples),
        "healthy": len(failed_samples) == 0,
        "findings": findings,
    }


def validate_workflow_health_data(
    wf: Dict[str, Any],
    *,
    all_accounts: List[str],
    resolved_accounts: List[str],
    targets: List[str],
    has_ai_tools: bool,
    global_settings_getter: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run pre-flight configuration diagnostics on a workflow before execution."""
    checks: List[Dict[str, str]] = []
    mode = str(wf.get("trigger_mode") or "manual")
    steps = [s for s in (wf.get("steps") or []) if s.get("enabled", True)]
    from backend.services.workflows import is_local_only_workflow

    local_only = is_local_only_workflow(wf)

    # 1. Accounts check
    bound = wf.get("account_names") or ["*"]
    if local_only and ("*" in bound or "local" in bound or not all_accounts):
        checks.append({
            "level": "ok",
            "title": "本地脚本运行模式（无需 Telegram 账号）",
            "detail": "将直接由本机/容器脚本引擎单次调度执行，不占用 Telegram 连接。",
        })
    elif not all_accounts:
        checks.append({
            "level": "error",
            "title": "未检测到已登录账号",
            "detail": "请先在「账号管理」登录至少一个 Telegram 账号。",
        })
    elif "*" not in bound:
        missing = [a for a in bound if not a.lower().startswith("@tag:") and a not in all_accounts]
        empty_tags = [
            a for a in bound if a.lower().startswith("@tag:") and not get_accounts_by_tag(a[5:])
        ]
        if missing:
            checks.append({
                "level": "warning",
                "title": f"存在 {len(missing)} 个缺失账号",
                "detail": f"账号 {', '.join(missing)} 未找到本地 Session，运行时会跳过或失败。",
            })
        elif empty_tags:
            checks.append({
                "level": "warning",
                "title": f"分组下暂无匹配账号 ({', '.join(empty_tags)})",
                "detail": "请前往「账号管理」为至少一个账号打上对应分组标签。",
            })
        else:
            checks.append({
                "level": "ok",
                "title": f"关联账号就绪 ({len(resolved_accounts)} 个)",
                "detail": ", ".join(resolved_accounts[:4]) + ("..." if len(resolved_accounts) > 4 else ""),
            })
    else:
        checks.append({
            "level": "ok",
            "title": f"关联全部账号 ({len(all_accounts)} 个)",
            "detail": "将按顺序依次执行。",
        })

    # 2. Targets / Monitor rules check
    if mode == "monitor":
        mon = wf.get("monitor_config") or {}
        kws = str(mon.get("keywords") or "").strip()
        if not kws:
            checks.append({
                "level": "error",
                "title": "未填写监控关键词",
                "detail": "请在触发器中至少填写一个监控关键词或正则。",
            })
        else:
            if mon.get("match_mode") == "regex":
                try:
                    validate_safe_regex(kws)
                    checks.append({"level": "ok", "title": "监控正则语法正常", "detail": kws[:50]})
                except ValueError as exc:
                    checks.append({"level": "error", "title": "监控正则表达式有误或存在风险", "detail": str(exc)})
            else:
                checks.append({"level": "ok", "title": "监控关键词已配置", "detail": kws[:50]})
    else:
        has_step_target = any(
            str(s.get("target") or s.get("bot_url") or s.get("targets") or "").strip()
            for s in steps
        )
        if local_only:
            checks.append({
                "level": "ok",
                "title": "本地脚本工作流（无需目标 Bot）",
                "detail": "将按配置直接运行本地脚本节点。",
            })
        elif not targets and not has_step_target:
            checks.append({
                "level": "error",
                "title": "缺少目标机器人或群组",
                "detail": "请在开始触发节点添加至少一个目标机器人、群组或频道。",
            })
        else:
            checks.append({
                "level": "ok",
                "title": f"目标会话已配置 ({len(targets) or 1} 个)",
                "detail": ", ".join(targets[:3]) + ("..." if len(targets) > 3 else ""),
            })

    # 3. Step-level regex & external dependencies check
    if not steps:
        checks.append({
            "level": "warning",
            "title": "未配置启用中的执行节点",
            "detail": "当前流程没有可执行的步骤，运行将直接结束。",
        })
    needs_ai = False
    needs_push = False
    needs_captcha_browser = False
    enabled_step_ids = {str(s.get("id") or "") for s in steps}
    for idx, s in enumerate(steps, start=1):
        st = s.get("type")
        if st == "ai_reply":
            needs_ai = True
        elif st == "verify_group" and s.get("use_ai", True):
            needs_ai = True
        elif st == "push_notify":
            needs_push = True
        elif st == "smart_checkin":
            if str(s.get("extract_regex") or "").strip():
                try:
                    validate_safe_regex(str(s["extract_regex"]))
                except ValueError as exc:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步智能签到提取正则无效或存在风险",
                        "detail": str(exc),
                    })
        elif st == "check_result" and str(s.get("extract_regex") or "").strip():
            try:
                validate_safe_regex(str(s["extract_regex"]))
            except ValueError as exc:
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步提取正则无效或存在风险",
                    "detail": str(exc),
                })
        elif st == "condition":
            if s.get("operator") == "regex":
                try:
                    validate_safe_regex(str(s.get("keywords") or ""))
                except ValueError as exc:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步条件正则无效或存在风险",
                        "detail": str(exc),
                    })
            cur_sid = str(s.get("id") or "")
            for branch_label, ref_key in (("True", "true_step_id"), ("False", "false_step_id")):
                ref_id = str(s.get(ref_key) or "").strip()
                if not ref_id:
                    continue
                if ref_id == cur_sid:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步 {branch_label} 分支指向自身",
                        "detail": "条件分支不能跳转到当前节点本身，请重新选择目标节点。",
                    })
                elif ref_id not in enabled_step_ids:
                    checks.append({
                        "level": "warning",
                        "title": f"第 {idx} 步 {branch_label} 分支目标不存在或已禁用",
                        "detail": f"目标节点 ID ({ref_id}) 未在启用步骤列表中，运行时将自动跳过。",
                    })
        elif st == "open_webapp":
            raw_wurl = str(s.get("webapp_url") or "").strip()
            if raw_wurl and "{" not in raw_wurl and not is_safe_outbound_url(raw_wurl):
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步小程序链接不安全",
                    "detail": "小程序直连 URL 必须为合法 http(s) 地址，且禁止访问内网或云元数据地址。",
                })
            if s.get("captcha_auto_solve") or bool(s.get("actions")):
                needs_captcha_browser = True
        elif st == "loop":
            cur_sid = str(s.get("id") or "")
            tgt_sid = str(s.get("target_step_id") or "").strip()
            if tgt_sid == cur_sid:
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步循环目标不能指向自身",
                    "detail": "请选择要循环执行的前序节点。",
                })
            elif tgt_sid and tgt_sid not in enabled_step_ids:
                checks.append({
                    "level": "warning",
                    "title": f"第 {idx} 步循环目标节点不存在或已禁用",
                    "detail": f"目标节点 ID ({tgt_sid}) 未在启用步骤列表中。",
                })
            if s.get("break_match_mode") == "regex" and s.get("break_pattern"):
                try:
                    validate_safe_regex(str(s.get("break_pattern") or ""))
                except ValueError as exc:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步循环终止正则无效",
                        "detail": str(exc),
                    })
        elif st == "set_var":
            if not str(s.get("var_name") or "").strip():
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步设置变量未填写变量名",
                    "detail": "请填写合法的变量名（如 points_total）。",
                })
        elif st == "run_script":
            sp = str(s.get("script_path") or "").strip()
            if not sp:
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步执行脚本未选择脚本文件",
                    "detail": "请填写或选择脚本根目录下的相对路径（如 中转站签到/WONG中转站_签到.py）。",
                })
            else:
                try:
                    from backend.services.scripts import resolve_script_path

                    resolve_script_path(sp, must_exist=True)
                except Exception as exc:
                    checks.append({
                        "level": "error",
                        "title": f"第 {idx} 步脚本文件不可用",
                        "detail": str(exc),
                    })
        elif st == "run_workflow":
            target_wf_id = str(s.get("target_workflow_id") or "").strip()
            if not target_wf_id:
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步子工作流未选择目标",
                    "detail": "请选择要级联触发的子工作流。",
                })
            elif target_wf_id == str(wf.get("id") or ""):
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步子工作流指向自身",
                    "detail": "不能递归触发当前工作流自身，请改选其他工作流。",
                })
        elif st == "http_request":
            raw_url = str(s.get("url") or "").strip()
            if not raw_url:
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步外部接口未填写 URL",
                    "detail": "请填写 http:// 或 https:// 接口地址。",
                })
            elif "{" not in raw_url and not is_safe_outbound_url(raw_url):
                checks.append({
                    "level": "error",
                    "title": f"第 {idx} 步外部接口 URL 不安全",
                    "detail": "禁止访问非 HTTP(S) 协议或云元数据地址。",
                })

    if needs_ai and not has_ai_tools:
        checks.append({
            "level": "warning",
            "title": "未配置 AI API Key",
            "detail": "流程含 AI 处理或 AI 识图验证节点，建议前往「系统设置」配置模型 API Key。",
        })
    if needs_push and global_settings_getter is not None:
        try:
            gs = global_settings_getter()
            has_channel = bool(
                gs.get("notify_bark_url")
                or gs.get("notify_webhook_url")
                or (gs.get("telegram_bot_token") and gs.get("telegram_bot_chat_id"))
            )
            if not has_channel:
                checks.append({
                    "level": "warning",
                    "title": "未配置通知推送渠道",
                    "detail": "流程含「推送通知」节点，但尚未在系统设置中配置 Telegram Bot / Bark / Webhook。",
                })
        except Exception:
            pass

    if needs_captcha_browser and global_settings_getter is not None:
        try:
            from backend.services.captcha_solver import normalize_provider

            gs = global_settings_getter() or {}
            prov = normalize_provider(gs.get("captcha_provider"))
            api_key = str(gs.get("captcha_api_key") or "").strip()
            if not prov:
                checks.append({
                    "level": "warning",
                    "title": "未配置小程序打码平台",
                    "detail": "流程含小程序自动过验证步骤，建议在「设置 → 常用设置 → 小程序人机验证」配置 CapMonster / Captcha.run / YesCaptcha / 2Captcha。",
                })
            elif not api_key:
                checks.append({
                    "level": "warning",
                    "title": "打码平台缺少 API Key",
                    "detail": f"系统设置已选择打码平台「{prov}」，但未填写 API Key / Token，请补全后再运行。",
                })
        except Exception:
            pass

    has_error = any(c["level"] == "error" for c in checks)
    return {
        "ok": not has_error,
        "checks": checks,
    }
