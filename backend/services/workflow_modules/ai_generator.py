"""AI & heuristic natural-language workflow generation and editing mixin."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional


class WorkflowAIGeneratorMixin:
    """Mixin providing AI-assisted and heuristic workflow drafting & NL editing."""

    async def generate_workflow_draft(
        self,
        prompt: str,
        *,
        preferred_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate a normalized visual workflow draft from plain-language description.

        Uses configured OpenAI-compatible AI model when available, and gracefully
        falls back to a deterministic local parser so beginners can test immediately.
        """
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            raise ValueError("请输入任务描述，例如：每天早上8点给 @my_bot 点击签到并检查包含签到成功")
        if len(clean_prompt) > 1500:
            clean_prompt = clean_prompt[:1500]

        warnings: List[str] = []
        raw_obj: Optional[Dict[str, Any]] = None
        mode = "local"

        available_scripts: List[str] = []
        try:
            from backend.services.scripts import list_script_files

            available_scripts = [str(f.get("path") or "") for f in list_script_files(include_non_runnable=False)[:30] if f.get("path")]
        except Exception:
            available_scripts = []

        ai_tools = self._get_ai_tools()
        if ai_tools is not None:
            scripts_hint = (
                "当前本地脚本库可用文件（最多前30个）：" + ", ".join(available_scripts) + "\n"
                if available_scripts
                else ""
            )
            system_prompt = (
                "你是 TG-SignPulse 的 Telegram 自动化工作流编排专家（支持 Telegram 动作 + HTTP/AI 混编）。"
                "请把用户的白话需求转换成严格合法的 JSON 对象（不要输出任何 Markdown 代码块或额外解释）。\n"
                f"{scripts_hint}"
                "JSON 结构如下：\n"
                "{\n"
                '  "name": "简短中文任务名(<=24字)",\n'
                '  "description": "一句话说明",\n'
                '  "category": "scheduled | monitor | workflow",\n'
                '  "trigger_mode": "daily | range | monitor | manual",\n'
                '  "target_bots": ["@bot1", "@bot2"],\n'
                '  "auto_start_target": false,\n'
                '  "target_interval": "2-5",\n'
                '  "continue_on_target_error": true,\n'
                '  "schedule_time": "08:00",\n'
                '  "range_start": "08:00",\n'
                '  "range_end": "09:30",\n'
                '  "schedule_days": [],\n'
                '  "retry_failed_after_minutes": 0,\n'
                '  "monitor_config": {\n'
                '    "listen_chats": "",\n'
                '    "keywords": "",\n'
                '    "exclude_keywords": "",\n'
                '    "match_mode": "contains | exact | regex",\n'
                '    "ignore_self": true,\n'
                '    "ignore_bots": false,\n'
                '    "cooldown_seconds": 3,\n'
                '    "quiet_hours": ""\n'
                "  },\n"
                '  "steps": [\n'
                "    // 支持的 step.type:\n"
                '    // 0. smart_checkin（推荐用于绝大多数机器人签到！一步全自动处理 /start、加群、小程序/算术/AI验证、点签到按钮、验结果与提积分）: {"type":"smart_checkin","action_hint":"","auto_join":true,"auto_verify":true}\n'
                '    // 1. click_button: {"type":"click_button","button_text":"签到","optional":false,"wait_timeout":15}\n'
                '    // 2. send_message: {"type":"send_message","text":"/checkin","wait_reply_seconds":2}\n'
                '    // 3. switch_target: {"type":"switch_target","target":"@bot2","auto_start":false,"wait_reply_seconds":2}\n'
                '    // 4. verify_group: {"type":"verify_group","use_ai":true,"optional":true,"wait_timeout":12}\n'
                '    // 5. join_chat: {"type":"join_chat","targets":"","auto_extract_from_reply":true,"auto_verify_group":true}\n'
                '    // 6. check_result: {"type":"check_result","success_keywords":"签到成功,已签到","failure_keywords":"失败,错误","extract_regex":""}\n'
                '    // 7. condition: {"type":"condition","operator":"contains","keywords":"已签到","on_match":"stop_success"}\n'
                '    // 8. forward_message: {"type":"forward_message","target_chat":"me","mode":"forward"}\n'
                '    // 9. push_notify: {"type":"push_notify","channel":"default","title":"监控命中","body":"{群名}: {消息内容}","include_url":true}\n'
                '    // 10. reply_message: {"type":"reply_message","text":"{正则提取}","quote_trigger":true}\n'
                '    // 11. ai_reply: {"type":"ai_reply","prompt":"总结重点","action":"push","target_chat":"me"}\n'
                '    // 12. open_webapp: {"type":"open_webapp","button_text":"立即验证, 安全验证","captcha_auto_solve":true,"confirm_button_text":"已验证，继续, 已验证","optional":true,"actions":[]}\n'
                '    // 13. http_request: {"type":"http_request","method":"POST","url":"https://api.example.com/sign","headers":"Authorization: {小程序凭证}"}\n'
                '    // 14. react_message: {"type":"react_message","target":"","emojis":"👍,🔥,🎉","count":1,"mark_read":true,"react_trigger_message":false,"optional":true}\n'
                '    // 15. loop: {"type":"loop","max_iterations":3,"target_step_id":"","break_pattern":"今日次数已用完","break_match_mode":"contains","iteration_delay":"1"}\n'
                '    // 16. set_var: {"type":"set_var","var_name":"累计积分","value_template":"{提取值}","persist_to_account":true,"increment":false}\n'
                '    // 17. run_workflow: {"type":"run_workflow","target_workflow_id":"wf_xxx","pass_vars":"*","wait_completion":true}\n'
                '    // 18. start_bot（批量启动/加入 Bot，支持多行链接与 ?start= 参数）: {"type":"start_bot","targets":"@bot1\\nhttps://t.me/bot2?start=ref","wait_reply_seconds":2,"join_interval":"1-3","auto_mute":false,"auto_archive":false}\n'
                '    // 19. leave_chat（批量退群/取消订阅）: {"type":"leave_chat","targets":"@group1\\n@chan2","delete_history":false,"interval":"1-3","ignore_errors":true}\n'
                '    // 20. manage_chat（批量删除/拉黑/解封/静音归档；action: delete_and_block|block_only|unblock|delete_history|mute_archive|unarchive）: {"type":"manage_chat","targets":"@spam_bot","action":"delete_and_block","revoke":false,"interval":"1-3"}\n'
                '    // 21. cleanup_dialogs（按条件扫描清理会话，支持 dry_run 预览）: {"type":"cleanup_dialogs","chat_types":["group","channel","deleted"],"action":"leave","inactive_days":30,"exclude_pinned":true,"max_count":20,"dry_run":true}\n'
                '    // 批量节点(join_chat/start_bot/leave_chat/manage_chat)支持 shuffle_targets=true（防关联随机乱序）与 max_per_run（单次上限）\n'
                '    // 可选增强字段: click_button.follow_url=true（自动跟进 t.me 深链或安全 HTTP 外链）；check_result.save_to_vault=true, vault_category="voucher|code|link|reward"（自动存入战利品库）；任意节点支持 retry_count (0-3) 与 retry_delay (0-60s)\n'
                "  ],\n"
                '  "summary": "用一句大白话向用户总结生成的执行流程"\n'
                "}\n"
                "规则：\n"
                "1. 多个机器人执行相同步骤 -> 全部放入 target_bots 列表；多个机器人执行不同步骤 -> target_bots 放第一个，中间用 switch_target 切换。\n"
                "2. 说到定时/每天/每周几 -> category=scheduled，trigger_mode=daily 或 range；schedule_days 中 0=周一..6=周日，每天为空数组 []。\n"
                "3. 说到监听/监控/关键词/抢口令/转发提醒 -> category=monitor，trigger_mode=monitor，把关键词填入 monitor_config.keywords。\n"
                "4. 如果需要点击按钮且可能是首次打开机器人，可把 auto_start_target 设为 true。\n"
                "5. 模板变量优先使用易懂的中文占位符：{账号}、{目标}、{提取值}、{最新回复}、{关键词}、{正则提取}、{群名}、{发送者}、{消息内容}、{小程序凭证}、{账号变量.名称}、{全局变量.键名}。\n"
            )
            user_prompt = clean_prompt
            if preferred_category in {"scheduled", "monitor", "workflow"}:
                user_prompt = f"（当前页面分类参考：{preferred_category}，但请以用户实际描述为准）\n{clean_prompt}"

            try:
                import inspect
                import json_repair

                sig = inspect.signature(ai_tools.get_reply)
                params = [
                    p
                    for p in sig.parameters.values()
                    if p.name != "self"
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(params) >= 2:
                    raw_reply = await ai_tools.get_reply(system_prompt, user_prompt)
                else:
                    raw_reply = await ai_tools.get_reply(f"{system_prompt}\n\n用户需求：{user_prompt}")

                text_reply = str(raw_reply or "").strip()
                if text_reply.startswith("```"):
                    text_reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_reply, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json_repair.loads(text_reply)
                if isinstance(parsed, dict):
                    raw_obj = parsed
                    mode = "ai"
                else:
                    warnings.append("AI 返回内容格式异常，已自动使用本地规则解析生成。")
            except Exception as exc:
                warnings.append(f"AI 模型调用失败（{str(exc)[:120]}），已自动降级为本地规则解析生成。")
        else:
            warnings.append(
                "尚未在系统设置中配置 AI API Key，已使用本地规则智能解析生成；配置 AI 模型后可理解更复杂的口语需求。"
            )

        if raw_obj is None:
            raw_obj = self._heuristic_generate_workflow_draft(
                clean_prompt, preferred_category=preferred_category
            )
            mode = "local"

        draft, summary, sanitize_warnings = self._sanitize_generated_draft(
            raw_obj,
            original_prompt=clean_prompt,
            preferred_category=preferred_category,
        )
        warnings.extend(sanitize_warnings)

        return {
            "draft": draft,
            "mode": mode,
            "summary": summary,
            "warnings": warnings,
        }

    @staticmethod
    def _heuristic_generate_workflow_draft(
        prompt: str,
        *,
        preferred_category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Zero-dependency local natural-language parser for common TG automation requests."""
        text = prompt.strip()
        lower = text.lower()

        # 1. Extract targets (@username, t.me links, -100... IDs)
        found_targets: List[str] = []
        seen_t: set[str] = set()
        for m in re.finditer(
            r"(?:https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_+/?=&-]+|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
            text,
        ):
            val = m.group(0).strip().rstrip(".,;，。；、)）")
            k = val.lower()
            if k not in seen_t:
                seen_t.add(k)
                found_targets.append(val)

        # 2. Detect monitor vs scheduled vs workflow
        is_monitor = any(k in text for k in ("监控", "监听", "关键词", "盯群", "抢口令", "有人发", "当群里"))
        has_time_hint = bool(
            re.search(r"每天|每日|每周|周[一二三四五六日天]|定时|随机|\d{1,2}[:：点时]", text)
        )
        if is_monitor:
            category = "monitor"
            trigger_mode = "monitor"
        elif has_time_hint or preferred_category == "scheduled":
            category = "scheduled"
            trigger_mode = "daily"
        elif preferred_category == "monitor":
            category = "monitor"
            trigger_mode = "monitor"
        else:
            category = "workflow"
            trigger_mode = "manual"

        # 3. Parse time / random range / weekdays
        schedule_time = "08:00"
        range_start = "08:00"
        range_end = "09:30"
        schedule_days: List[int] = []

        def _fmt_hhmm(h_str: str, m_str: Optional[str], pm_hint: bool = False) -> str:
            h = int(h_str)
            m = 30 if m_str == "半" else (int(m_str) if m_str else 0)
            if pm_hint and 1 <= h <= 11:
                h += 12
            h = max(0, min(23, h))
            m = max(0, min(59, m))
            return f"{h:02d}:{m:02d}"

        if not is_monitor:
            is_pm = any(w in text for w in ("下午", "晚上", "傍晚", "晚间"))
            # Require at least one explicit clock delimiter (: / ： / 点 / 时) so "2-5 秒" is never misparsed as 02:00-05:00
            rng_m = re.search(
                r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)\s*(?:到|至|-|~|—)\s*(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?",
                text,
            )
            if rng_m and ("随机" in text or "之间" in text or "时段" in text or category == "scheduled"):
                trigger_mode = "range"
                category = "scheduled"
                range_start = _fmt_hhmm(rng_m.group(1), rng_m.group(2) or rng_m.group(3), is_pm)
                range_end = _fmt_hhmm(rng_m.group(4), rng_m.group(5) or rng_m.group(6), is_pm)
                schedule_time = range_start
            else:
                t_m = re.search(r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)", text)
                if t_m:
                    trigger_mode = "daily"
                    category = "scheduled"
                    schedule_time = _fmt_hhmm(t_m.group(1), t_m.group(2) or t_m.group(3), is_pm)

            day_map = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
            if "工作日" in text:
                schedule_days = [0, 1, 2, 3, 4]
            elif "周末" in text:
                schedule_days = [5, 6]
            else:
                wk_m = re.search(r"(?:每周|星期|周)([一二三四五六日天、,，和与]+)", text)
                if wk_m:
                    schedule_days = sorted({day_map[ch] for ch in wk_m.group(1) if ch in day_map})

        # 4. Build monitor config or steps
        steps: List[Dict[str, Any]] = []
        monitor_config: Dict[str, Any] = {
            "listen_chats": "",
            "keywords": "",
            "exclude_keywords": "",
            "match_mode": "contains",
            "case_sensitive": False,
            "ignore_self": True,
            "ignore_bots": False,
            "cooldown_seconds": 3,
            "quiet_hours": "",
        }

        if is_monitor:
            if found_targets:
                # If prompt mentions forwarding to a specific target like "转发到 @archive"
                fwd_m = re.search(
                    r"(?:转发|复制|发)(?:到|给|至)\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                    text,
                    flags=re.IGNORECASE,
                )
                fwd_target_raw = fwd_m.group(1) if fwd_m else ""
                listen_list = [
                    t for t in found_targets if t.lower() != fwd_target_raw.lower()
                ]
                monitor_config["listen_chats"] = "\n".join(listen_list)

            # Extract keywords
            kw_m = re.search(
                r"(?:关键词|关键字|监控|监听|包含|出现)\s*[：:「\"“]?\s*([^，。；\n」\"”]{1,60}?)(?:[」\"”]|后|时|就|自动|转发|推送|通知|回复|$)",
                text,
            )
            kws_raw = kw_m.group(1).strip() if kw_m else ""
            kws_raw = re.sub(r"^(?:群里|群组|频道|消息|有|带|含|出现|关键词|关键字)+", "", kws_raw).strip()
            if not kws_raw:
                kws_raw = "抽奖, 福利, 兑换码"
            monitor_config["keywords"] = kws_raw

            excl_m = re.search(r"(?:排除|屏蔽|忽略)\s*[：:「\"“]?\s*([^，。；\n」\"”]{1,40})", text)
            if excl_m:
                monitor_config["exclude_keywords"] = excl_m.group(1).strip()

            if any(w in text for w in ("转发", "收藏夹", "复制到")):
                fwd_m = re.search(
                    r"(?:转发|复制)(?:到|给|至)\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                    text,
                    flags=re.IGNORECASE,
                )
                tgt_chat = "me"
                if fwd_m:
                    val = fwd_m.group(1).strip()
                    tgt_chat = "me" if val in ("收藏夹", "me", "ME") else val
                steps.append(
                    {
                        "type": "forward_message",
                        "target_chat": tgt_chat,
                        "mode": "copy" if "复制" in text else "forward",
                    }
                )
            if any(w in text for w in ("推送", "通知", "提醒", "bark", "webhook")):
                ch = "bark" if "bark" in lower else ("webhook" if "webhook" in lower else "default")
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": ch,
                        "title": "TG-SignPulse 监控命中",
                        "body": "命中关键词「{关键词}」\n来源：{群名}\n内容：{消息内容}",
                        "include_url": True,
                    }
                )
            if any(w in text for w in ("回复", "抢楼", "跟发", "抢口令")):
                rep_m = re.search(r"(?:回复|跟发)\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
                rep_txt = rep_m.group(1).strip() if rep_m else "{正则提取}"
                steps.append({"type": "reply_message", "text": rep_txt, "quote_trigger": True})
            if "ai" in lower or "总结" in text:
                steps.append(
                    {
                        "type": "ai_reply",
                        "prompt": "请用简洁中文总结该消息核心信息，若包含兑换码或链接请一并提取：",
                        "action": "push",
                        "target_chat": "me",
                    }
                )
            if not steps:
                steps.append({"type": "forward_message", "target_chat": "me", "mode": "forward"})
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": "default",
                        "title": "TG-SignPulse 监控命中",
                        "body": "命中关键词「{关键词}」\n来源：{群名}\n内容：{消息内容}",
                        "include_url": True,
                    }
                )

            first_kw = monitor_config["keywords"].split(",")[0].split("、")[0].strip()[:12]
            return {
                "name": f"监控_{first_kw or '关键词'}",
                "description": text[:120],
                "category": "monitor",
                "trigger_mode": "monitor",
                "target_bots": [],
                "monitor_config": monitor_config,
                "steps": steps,
                "summary": f"实时监听关键词「{monitor_config['keywords']}」，命中后自动执行 {len(steps)} 个动作。",
            }

        # Non-monitor (scheduled / workflow)
        auto_start_target = any(w in lower for w in ("/start", "打开机器人", "启动机器人", "点按钮", "点击"))
        target_bots = list(found_targets)

        # Check if user explicitly wants chained switch_target ("先...再切到/再去 @bot2")
        wants_chain = len(found_targets) >= 2 and any(
            w in text for w in ("再切", "然后切", "切换", "再去", "接着去", "再给")
        )
        if wants_chain:
            target_bots = [found_targets[0]]

        # Detect slash commands like /checkin, /sign (excluding /start)
        slash_cmds = [
            cmd
            for cmd in re.findall(r"/[A-Za-z][A-Za-z0-9_]{1,24}", text)
            if cmd.lower() != "/start"
        ]
        for cmd in slash_cmds:
            steps.append({"type": "send_message", "text": cmd, "wait_reply_seconds": 2})

        # Detect plain send text like 发送「签到」
        send_m = re.search(r"(?:发送|发消息|发一句|输入)\s*[「\"“]([^」\"”]{1,60})[」\"”]", text)
        if send_m and send_m.group(1) not in slash_cmds:
            steps.append({"type": "send_message", "text": send_m.group(1).strip(), "wait_reply_seconds": 2})

        # Detect button clicks
        btn_matches = re.findall(r"(?:点击|点一下|按下|点)\s*[「\"“]([^」\"”]{1,30})[」\"”]", text)
        if btn_matches:
            for btn in btn_matches:
                steps.append({"type": "click_button", "button_text": btn.strip(), "wait_timeout": 15, "optional": False})
        elif any(w in text for w in ("点签到", "点击签到", "按钮签到", "点按钮")):
            steps.append({"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False})

        # Detect join_chat
        if any(w in text for w in ("加群", "加入群", "关注频道", "加入频道")):
            steps.append(
                {
                    "type": "join_chat",
                    "targets": "",
                    "auto_extract_from_reply": True,
                    "auto_verify_group": True,
                    "ignore_errors": True,
                }
            )

        # Detect open_webapp (Mini App verification / check-in)
        if any(w in lower for w in ("小程序", "mini app", "miniapp", "webapp", "web app")):
            steps.append(
                {
                    "type": "open_webapp",
                    "button_text": "",
                    "webapp_url": "",
                    "save_as": "webapp",
                    "fetch_page": True,
                    "captcha_auto_solve": True,
                    "confirm_button_text": "",
                    "optional": True,
                }
            )

        # Detect verify_group
        if any(w in text for w in ("验证", "算术", "人机", "captcha")) and not any(
            s.get("type") == "open_webapp" for s in steps
        ):
            steps.append({"type": "verify_group", "use_ai": True, "wait_timeout": 12, "optional": True})

        # Detect condition (e.g., 已签到跳过)
        if any(w in text for w in ("已签到就跳过", "已经签到", "跳过后续")):
            steps.append(
                {
                    "type": "condition",
                    "operator": "contains",
                    "keywords": "已签到, 已经签到",
                    "on_match": "stop_success",
                }
            )

        # If chained targets detected, append switch_target + follow-up click/send
        if wants_chain:
            for extra_t in found_targets[1:]:
                steps.append({"type": "switch_target", "target": extra_t, "auto_start": True, "wait_reply_seconds": 2})
                steps.append({"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False})

        # Detect check_result
        save_vault = any(w in lower for w in ("战利品", "卡密", "兑换码", "cdk", "代金券", "voucher", "loot"))
        if any(w in text for w in ("检查", "验证结果", "签到成功", "提取积分", "提取余额")) or save_vault:
            ok_m = re.search(r"(?:包含|出现|检查)\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
            ok_kws = ok_m.group(1).strip() if ok_m else "签到成功, 已签到, 积分"
            extract_regex = ""
            if "积分" in text:
                extract_regex = r"积分[:：\s]*(\d+)"
            elif "余额" in text:
                extract_regex = r"余额[:：\s]*([\d.]+)"
            elif save_vault:
                extract_regex = r"([A-Za-z0-9_-]{8,32})"
            steps.append(
                {
                    "type": "check_result",
                    "success_keywords": ok_kws,
                    "failure_keywords": "失败, 错误",
                    "extract_regex": extract_regex,
                    "save_to_vault": save_vault,
                    "vault_category": "code" if "cdk" in lower else "voucher",
                    "wait_timeout": 8,
                }
            )

        # Detect react_message
        if any(w in lower for w in ("点赞", "表情", "reaction", "标记已读", "点表情")):
            steps.append(
                {
                    "type": "react_message",
                    "target": "",
                    "emojis": "👍,🔥,🎉",
                    "count": 1,
                    "mark_read": True,
                    "react_trigger_message": category == "monitor",
                    "optional": True,
                }
            )

        # Detect loop
        loop_m = re.search(r"(?:循环|连续[抽领做]?|[抽领])\s*(\d{1,2})\s*次", text)
        if loop_m or ("循环" in text) or ("直到" in text):
            max_i = max(1, min(20, int(loop_m.group(1)))) if loop_m else 3
            brk_m = re.search(r"直到\s*[「\"“]?([^，。；\n」\"”]{1,30})[」\"”]?", text)
            steps.append(
                {
                    "type": "loop",
                    "max_iterations": max_i,
                    "target_step_id": "",
                    "break_pattern": brk_m.group(1).strip() if brk_m else "",
                    "break_match_mode": "contains",
                    "iteration_delay": "1",
                }
            )

        # Detect push notification at end
        if any(w in text for w in ("推送", "通知我", "发通知")):
            steps.append(
                {
                    "type": "push_notify",
                    "channel": "default",
                    "title": "TG-SignPulse 任务通知",
                    "body": "任务执行完成：{最新回复}",
                    "include_url": False,
                }
            )

        if not steps:
            if "签到" in text:
                steps = [
                    {"type": "click_button", "button_text": "签到", "wait_timeout": 15, "optional": False},
                    {
                        "type": "check_result",
                        "success_keywords": "签到成功, 已签到, 积分",
                        "failure_keywords": "失败, 错误",
                        "wait_timeout": 8,
                    },
                ]
            else:
                steps = [{"type": "send_message", "text": "/start", "wait_reply_seconds": 2}]

        primary_label = ""
        if target_bots:
            primary_label = target_bots[0].replace("https://t.me/", "").lstrip("@").split("?")[0]
        if len(target_bots) > 1:
            name = f"{primary_label or '多目标'} 等{len(target_bots)}目标签到"
        elif primary_label:
            name = f"{primary_label} 自动任务"
        else:
            name = "AI 生成定时任务" if category == "scheduled" else "AI 生成工作流"

        summary_parts = []
        if trigger_mode == "daily":
            summary_parts.append(f"每天 {schedule_time}")
        elif trigger_mode == "range":
            summary_parts.append(f"每天 {range_start}-{range_end} 随机")
        else:
            summary_parts.append("手动运行")
        if len(target_bots) > 1:
            summary_parts.append(f"依次执行 {len(target_bots)} 个目标")
        elif target_bots:
            summary_parts.append(f"针对 {target_bots[0]}")
        summary_parts.append(f"共 {len(steps)} 个步骤")

        return {
            "name": name[:36],
            "description": text[:120],
            "category": category,
            "trigger_mode": trigger_mode,
            "target_bots": target_bots,
            "auto_start_target": auto_start_target,
            "target_interval": "2-5",
            "continue_on_target_error": True,
            "schedule_time": schedule_time,
            "range_start": range_start,
            "range_end": range_end,
            "schedule_days": schedule_days,
            "retry_failed_after_minutes": 0,
            "monitor_config": monitor_config,
            "steps": steps,
            "summary": " · ".join(summary_parts),
        }

    def _sanitize_generated_draft(
        self,
        raw: Dict[str, Any],
        *,
        original_prompt: str,
        preferred_category: Optional[str] = None,
    ) -> tuple[Dict[str, Any], str, List[str]]:
        """Normalize and sanitize an AI/heuristic draft into guaranteed valid canvas state."""
        from backend.services.workflows import (
            SUPPORTED_STEP_TYPES,
            infer_workflow_category,
            normalize_edges,
            normalize_monitor_config,
            normalize_schedule_days,
            normalize_step,
            normalize_target_bots,
        )
        warnings: List[str] = []
        raw_mode = str(raw.get("trigger_mode") or "").strip().lower()
        if raw_mode not in {"manual", "daily", "range", "interval", "monitor"}:
            raw_cat = str(raw.get("category") or preferred_category or "workflow").strip().lower()
            raw_mode = "monitor" if raw_cat == "monitor" else ("daily" if raw_cat == "scheduled" else "manual")

        try:
            mode, t_sched, t_start, t_end = self._normalize_trigger(
                raw_mode,
                raw.get("schedule_time"),
                raw.get("range_start"),
                raw.get("range_end"),
            )
        except ValueError:
            mode, t_sched, t_start, t_end = (raw_mode if raw_mode in {"manual", "daily", "range", "interval", "monitor"} else "manual", "08:00", "08:00", "09:30")

        category = infer_workflow_category(raw.get("category"), mode)
        if category == "monitor":
            mode = "monitor"

        raw_targets = raw.get("target_bots")
        raw_single = raw.get("target_bot") or ""
        target_bots = normalize_target_bots(raw_targets, str(raw_single), validate=False)
        target_bot = target_bots[0] if target_bots else ""

        mon_cfg = normalize_monitor_config(raw.get("monitor_config"), require_keywords=False)
        if mode == "monitor" and not mon_cfg.get("keywords"):
            mon_cfg["keywords"] = "抽奖, 福利"
            warnings.append("未能从描述中识别具体监控关键词，已填入示例关键词，请按需修改。")

        raw_steps = raw.get("steps")
        if not isinstance(raw_steps, list):
            raw_steps = []
        clean_steps: List[Dict[str, Any]] = []
        for idx, st in enumerate(raw_steps):
            if not isinstance(st, dict):
                continue
            st_copy = dict(st)
            st_copy.setdefault("id", f"ai_step_{idx + 1}_{uuid.uuid4().hex[:4]}")
            st_copy["enabled"] = True
            # Fill safe placeholder for optional missing required field so normalize_step succeeds cleanly
            st_type = str(st_copy.get("type") or "").strip()
            if st_type not in SUPPORTED_STEP_TYPES:
                continue
            if st_type == "click_button" and not str(st_copy.get("button_text") or "").strip():
                st_copy["button_text"] = "签到"
            elif st_type == "send_message" and not str(st_copy.get("text") or "").strip():
                st_copy["text"] = "/checkin"
            elif st_type == "forward_message" and not str(st_copy.get("target_chat") or "").strip():
                st_copy["target_chat"] = "me"
            elif st_type == "reply_message" and not str(st_copy.get("text") or "").strip():
                st_copy["text"] = "{正则提取}"
            elif st_type == "ai_reply" and not str(st_copy.get("prompt") or "").strip():
                st_copy["prompt"] = "请总结该消息的核心信息"
            elif st_type == "condition" and not str(st_copy.get("keywords") or "").strip():
                st_copy["keywords"] = "已签到"
            elif st_type == "switch_target" and not str(st_copy.get("target") or "").strip():
                continue
            try:
                norm = normalize_step(st_copy)
                norm["x"] = 40 + (len(clean_steps) + 1) * 256
                norm["y"] = 140
                clean_steps.append(norm)
            except ValueError:
                continue

        if not clean_steps:
            fallback_step = (
                normalize_step({"type": "forward_message", "target_chat": "me", "mode": "forward"})
                if mode == "monitor"
                else normalize_step({"type": "click_button", "button_text": "签到"})
            )
            fallback_step["x"] = 296
            fallback_step["y"] = 140
            clean_steps = [fallback_step]

        edges = normalize_edges(None, clean_steps)
        name = str(raw.get("name") or "").strip()[:60] or (
            "AI 监控任务" if mode == "monitor" else ("AI 定时任务" if category == "scheduled" else "AI 工作流")
        )
        description = str(raw.get("description") or original_prompt[:120]).strip()[:300]
        summary = str(raw.get("summary") or "").strip() or f"已生成「{name}」，包含 {len(clean_steps)} 个可执行步骤。"

        try:
            retry_mins = max(0, min(int(raw.get("retry_failed_after_minutes") or 0), 120))
        except (TypeError, ValueError):
            retry_mins = 0
        draft = {
            "id": "",
            "name": name,
            "description": description,
            "category": category,
            "target_bot": target_bot,
            "target_bots": target_bots,
            "target_interval": str(raw.get("target_interval") or "2-5").strip() or "2-5",
            "continue_on_target_error": bool(raw.get("continue_on_target_error", True)),
            "auto_start_target": bool(raw.get("auto_start_target", False)),
            "account_names": ["*"],
            "account_interval": "2-5",
            "trigger_mode": mode,
            "schedule_time": t_sched,
            "range_start": t_start,
            "range_end": t_end,
            "schedule_days": normalize_schedule_days(raw.get("schedule_days")),
            "retry_failed_after_minutes": retry_mins,
            "monitor_config": mon_cfg,
            "enabled": True,
            "steps": clean_steps,
            "edges": edges,
        }
        return draft, summary, warnings

    async def edit_workflow_from_prompt(
        self,
        workflow_id: str,
        prompt: str,
        *,
        apply: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Modify an existing workflow via plain-language instruction (LLM + local fallback)."""
        existing = self.get_workflow(workflow_id)
        if not existing:
            return None
        clean_prompt = str(prompt or "").strip()
        if not clean_prompt:
            raise ValueError("请输入修改指令，例如：改成每天 09:30 执行，或再加一个目标 @cloud_bot")
        if len(clean_prompt) > 1200:
            clean_prompt = clean_prompt[:1200]

        warnings: List[str] = []
        mode = "local"
        updated_raw: Optional[Dict[str, Any]] = None
        change_summary = ""

        ai_tools = self._get_ai_tools()
        if ai_tools is not None:
            compact_existing = {
                "name": existing.get("name"),
                "description": existing.get("description"),
                "category": existing.get("category"),
                "trigger_mode": existing.get("trigger_mode"),
                "target_bots": existing.get("target_bots") or ([existing["target_bot"]] if existing.get("target_bot") else []),
                "auto_start_target": existing.get("auto_start_target", False),
                "target_interval": existing.get("target_interval", "2-5"),
                "continue_on_target_error": existing.get("continue_on_target_error", True),
                "schedule_time": existing.get("schedule_time", "08:00"),
                "range_start": existing.get("range_start", "08:00"),
                "range_end": existing.get("range_end", "09:30"),
                "schedule_days": existing.get("schedule_days", []),
                "retry_failed_after_minutes": existing.get("retry_failed_after_minutes", 0),
                "monitor_config": existing.get("monitor_config"),
                "enabled": existing.get("enabled", True),
                "steps": existing.get("steps", []),
            }
            system_prompt = (
                "你是 TG-SignPulse 的工作流编辑助手。请严格根据用户的修改指令更新现有的工作流 JSON，"
                "保留未要求改动的所有字段和步骤，只返回修改后的完整 JSON 对象（不要输出 Markdown 代码块），"
                '并在 JSON 中包含字段 "change_summary"（一句简洁中文说明做了什么修改）。'
            )
            user_prompt = (
                f"当前工作流配置：\n{json.dumps(compact_existing, ensure_ascii=False)}\n\n"
                f"用户修改指令：{clean_prompt}"
            )
            try:
                import inspect
                import json_repair

                sig = inspect.signature(ai_tools.get_reply)
                params = [
                    p
                    for p in sig.parameters.values()
                    if p.name != "self"
                    and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                ]
                if len(params) >= 2:
                    raw_reply = await ai_tools.get_reply(system_prompt, user_prompt)
                else:
                    raw_reply = await ai_tools.get_reply(f"{system_prompt}\n\n{user_prompt}")

                text_reply = str(raw_reply or "").strip()
                if text_reply.startswith("```"):
                    text_reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_reply, flags=re.IGNORECASE | re.DOTALL).strip()
                parsed = json_repair.loads(text_reply)
                if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
                    updated_raw = parsed
                    change_summary = str(parsed.get("change_summary") or "").strip()
                    mode = "ai"
                else:
                    warnings.append("模型返回结构异常，已自动使用本地规则执行修改。")
            except Exception as exc:
                warnings.append(f"AI 模型调用失败（{str(exc)[:100]}），已自动使用本地规则执行修改。")

        if updated_raw is None:
            updated_raw, change_summary = self._heuristic_edit_workflow(existing, clean_prompt)
            mode = "local"

        draft, _, san_warnings = self._sanitize_generated_draft(
            updated_raw,
            original_prompt=clean_prompt,
            preferred_category=existing.get("category"),
        )
        warnings.extend(san_warnings)
        # Preserve original account binding, interval, and enabled state unless explicitly modified
        draft["account_names"] = existing.get("account_names") or ["*"]
        draft["account_interval"] = existing.get("account_interval") or "2-5"
        if "enabled" in updated_raw:
            draft["enabled"] = bool(updated_raw["enabled"])
        else:
            draft["enabled"] = bool(existing.get("enabled", True))

        final_wf: Dict[str, Any] = {**existing, **draft, "id": existing["id"]}
        if apply:
            saved = self.update_workflow(
                existing["id"],
                name=draft["name"],
                description=draft["description"],
                category=draft["category"],
                account_names=draft["account_names"],
                account_interval=draft["account_interval"],
                target_bot=draft["target_bot"],
                target_bots=draft["target_bots"],
                target_interval=draft["target_interval"],
                continue_on_target_error=draft["continue_on_target_error"],
                auto_start_target=draft["auto_start_target"],
                trigger_mode=draft["trigger_mode"],
                schedule_time=draft["schedule_time"],
                range_start=draft["range_start"],
                range_end=draft["range_end"],
                schedule_days=draft["schedule_days"],
                retry_failed_after_minutes=draft["retry_failed_after_minutes"],
                monitor_config=draft["monitor_config"],
                enabled=draft["enabled"],
                steps=draft["steps"],
                edges=draft["edges"],
            )
            if saved:
                final_wf = saved

        return {
            "workflow": final_wf,
            "change_summary": change_summary or f"已按指令更新「{final_wf['name']}」",
            "mode": mode,
            "applied": bool(apply),
            "warnings": warnings,
        }

    @staticmethod
    def _heuristic_edit_workflow(
        existing: Dict[str, Any],
        prompt: str,
    ) -> tuple[Dict[str, Any], str]:
        """Deterministic local natural-language editor for modifying an existing workflow."""
        from backend.services.workflows import normalize_target_bots
        import copy

        wf = copy.deepcopy(existing)
        text = prompt.strip()
        lower = text.lower()
        changes: List[str] = []

        # 1. Rename
        rename_m = re.search(r"(?:改名|重命名|名字改)(?:为|成)?\s*[「\"“]?([^，。；\n」\"”]{1,40})[」\"”]?", text)
        if rename_m:
            new_name = rename_m.group(1).strip()
            if new_name:
                wf["name"] = new_name
                changes.append(f"重命名为「{new_name}」")

        # 2. Enable / Pause
        if any(w in text for w in ("暂停", "禁用", "关闭定时", "停用", "停止监控")):
            wf["enabled"] = False
            changes.append("已暂停任务")
        elif any(w in text for w in ("启用", "开启", "恢复执行", "打开定时")):
            wf["enabled"] = True
            changes.append("已启用任务")

        # 3. Retry failed after N minutes
        retry_m = re.search(r"(\d{1,3})\s*分钟.*(?:补跑|重试)", text)
        if retry_m:
            mins = max(0, min(int(retry_m.group(1)), 120))
            wf["retry_failed_after_minutes"] = mins
            changes.append(f"失败后 {mins} 分钟自动补跑")
        elif "关闭补跑" in text or "不补跑" in text:
            wf["retry_failed_after_minutes"] = 0
            changes.append("关闭失败补跑")

        # 4. Schedule time / random range / weekdays / manual
        def _fmt_hhmm(h_str: str, m_str: Optional[str], pm_hint: bool = False) -> str:
            h = int(h_str)
            m = 30 if m_str == "半" else (int(m_str) if m_str else 0)
            if pm_hint and 1 <= h <= 11:
                h += 12
            return f"{max(0, min(23, h)):02d}:{max(0, min(59, m)):02d}"

        if "手动" in text and ("改" in text or "切" in text):
            wf["trigger_mode"] = "manual"
            wf["category"] = "workflow"
            changes.append("切换为手动触发")
        elif wf.get("trigger_mode") != "monitor":
            is_pm = any(w in text for w in ("下午", "晚上", "傍晚", "晚间"))
            # Require at least one explicit clock delimiter (: / ： / 点 / 时) so "2-5 秒" is never misparsed as 02:00-05:00
            rng_m = re.search(
                r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)\s*(?:到|至|-|~|—)\s*(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)?",
                text,
            )
            if rng_m:
                rs = _fmt_hhmm(rng_m.group(1), rng_m.group(2) or rng_m.group(3), is_pm)
                re_ = _fmt_hhmm(rng_m.group(4), rng_m.group(5) or rng_m.group(6), is_pm)
                wf["trigger_mode"] = "range"
                wf["category"] = "scheduled"
                wf["range_start"] = rs
                wf["range_end"] = re_
                changes.append(f"改为随机时段 {rs}-{re_}")
            else:
                t_m = re.search(r"(\d{1,2})(?:[:：](\d{1,2})|[点时](半|\d{1,2})?)", text)
                if t_m:
                    st = _fmt_hhmm(t_m.group(1), t_m.group(2) or t_m.group(3), is_pm)
                    wf["trigger_mode"] = "daily"
                    wf["category"] = "scheduled"
                    wf["schedule_time"] = st
                    changes.append(f"定时改为 {st}")

            day_map = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
            if "工作日" in text:
                wf["schedule_days"] = [0, 1, 2, 3, 4]
                changes.append("周期改为工作日")
            elif "周末" in text:
                wf["schedule_days"] = [5, 6]
                changes.append("周期改为周末")
            elif "每天都" in text or "恢复每天" in text:
                wf["schedule_days"] = []
                changes.append("周期恢复为每天")
            else:
                wk_m = re.search(r"(?:每周|星期|周)([一二三四五六日天、,，和与]+)", text)
                if wk_m:
                    days = sorted({day_map[ch] for ch in wk_m.group(1) if ch in day_map})
                    if days:
                        wf["schedule_days"] = days
                        changes.append(f"周期改为指定星期({len(days)}天)")

        # 5. Add or remove target_bots
        found_targets = [
            m.group(0).strip().rstrip(".,;，。；、)）")
            for m in re.finditer(
                r"(?:https?://(?:t\.me|telegram\.me)/[A-Za-z0-9_+/?=&-]+|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})",
                text,
            )
        ]
        cur_targets = normalize_target_bots(wf.get("target_bots"), wf.get("target_bot"), validate=False)
        steps: List[Dict[str, Any]] = list(wf.get("steps") or [])

        if found_targets:
            if any(w in text for w in ("切到", "切换目标", "切换到", "再切")):
                for ft in found_targets:
                    steps.append({"type": "switch_target", "target": ft, "auto_start": True, "wait_reply_seconds": 2})
                    changes.append(f"追加切换目标 {ft}")
            elif any(w in text for w in ("移除", "删除", "去掉", "删掉")):
                rm_set = {x.lower() for x in found_targets}
                kept = [x for x in cur_targets if x.lower() not in rm_set]
                if len(kept) != len(cur_targets):
                    cur_targets = kept
                    changes.append(f"移除目标 {', '.join(found_targets)}")
            elif not any(w in text for w in ("转发到", "转发给", "转发至")):
                seen = {x.lower() for x in cur_targets}
                added = []
                for ft in found_targets:
                    if ft.lower() not in seen:
                        seen.add(ft.lower())
                        cur_targets.append(ft)
                        added.append(ft)
                if added:
                    changes.append(f"新增目标 {', '.join(added)}")
        wf["target_bots"] = cur_targets
        wf["target_bot"] = cur_targets[0] if cur_targets else ""

        # 6. Monitor keywords append
        if wf.get("trigger_mode") == "monitor":
            kw_add = re.search(r"(?:加|增加|添加|补充)\s*(?:关键词|关键字)\s*[：:「\"“]?([^，。；\n」\"”]{1,50})[」\"”]?", text)
            if kw_add:
                mon = dict(wf.get("monitor_config") or {})
                cur_kw = str(mon.get("keywords") or "").strip()
                new_kw = kw_add.group(1).strip()
                mon["keywords"] = f"{cur_kw}, {new_kw}" if cur_kw else new_kw
                wf["monitor_config"] = mon
                changes.append(f"新增监控关键词「{new_kw}」")

        # 7. Step removal or additions
        rm_step_m = re.search(r"(?:删除|去掉|删掉)第\s*(\d+)\s*步", text)
        if rm_step_m and steps:
            idx = int(rm_step_m.group(1)) - 1
            if 0 <= idx < len(steps) and len(steps) > 1:
                removed = steps.pop(idx)
                changes.append(f"删除第 {idx + 1} 步（{removed.get('type')}）")
        elif any(w in text for w in ("删除最后一步", "去掉最后一步", "删掉最后一步")) and len(steps) > 1:
            removed = steps.pop()
            changes.append(f"删除最后一步（{removed.get('type')}）")

        if any(w in text for w in ("加", "增加", "追加", "最后", "补充")):
            if any(w in text for w in ("推送", "通知")):
                ch = "bark" if "bark" in lower else ("webhook" if "webhook" in lower else "default")
                steps.append(
                    {
                        "type": "push_notify",
                        "channel": ch,
                        "title": f"{wf.get('name', '任务')} 通知",
                        "body": "执行结果：{最新回复}",
                        "include_url": False,
                    }
                )
                changes.append("末尾添加「推送通知」节点")
            if any(w in text for w in ("过验证", "验证码", "人机")):
                steps.append({"type": "verify_group", "use_ai": True, "wait_timeout": 12, "optional": True})
                changes.append("添加「智能过验证」节点")
            btn_m = re.search(r"(?:点击|点)\s*[「\"“]([^」\"”]{1,30})[」\"”]", text)
            if btn_m:
                steps.append({"type": "click_button", "button_text": btn_m.group(1).strip(), "wait_timeout": 15})
                changes.append(f"添加点击按钮「{btn_m.group(1).strip()}」")
            cmd_m = re.search(r"(?:发送|发)\s*(/[A-Za-z][A-Za-z0-9_]{1,24}|[「\"“][^」\"”]{1,50}[」\"”])", text)
            if cmd_m:
                msg_txt = cmd_m.group(1).strip("「\"”」")
                steps.append({"type": "send_message", "text": msg_txt, "wait_reply_seconds": 2})
                changes.append(f"添加发送消息「{msg_txt}」")
            if any(w in text for w in ("转发到", "转发给", "转发至", "转发收藏夹")):
                fwd_m = re.search(r"(?:转发)(?:到|给|至)?\s*(me|收藏夹|@[A-Za-z][A-Za-z0-9_]{2,}|-100\d{5,})", text, re.IGNORECASE)
                tgt = "me"
                if fwd_m:
                    v = fwd_m.group(1).strip()
                    tgt = "me" if v in ("收藏夹", "me", "ME") else v
                steps.append({"type": "forward_message", "target_chat": tgt, "mode": "forward"})
                changes.append(f"添加转发至 {tgt}")

        wf["steps"] = steps
        if not changes:
            raise ValueError(
                "未识别到明确的修改项；试试说「改成每天 09:30」「再加一个目标 @cloud_bot」「最后加一步推送通知」或「暂停任务」。"
            )
        return wf, "；".join(changes)

