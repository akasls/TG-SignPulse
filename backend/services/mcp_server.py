"""Native zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server.

Implements MCP Streamable HTTP specification (2025-03-26 / 2024-11-05):
- `initialize`, `notifications/initialized`, `ping`
- `tools/list`, `tools/call` (strictly filtered & enforced by API token scope)
- `resources/list`, `resources/read` (live system overview, workflows, accounts, logs)
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logging_utils import redact_sensitive_text
from backend.services.agent_audit import record_agent_audit
from backend.services.agent_ops import (
    op_apply_workflow_heal,
    op_batch_unquarantine_accounts,
    op_batch_update_account_tags,
    op_check_proxy_pool,
    op_cleanup_ephemeral_joins,
    op_create_workflow,
    op_delete_workflow,
    op_diagnose_workflow,
    op_dry_run_workflow,
    op_get_daily_briefing,
    op_get_overview,
    op_get_points_ledger,
    op_get_recent_logs,
    op_get_workflow,
    op_get_workflow_history,
    op_get_workflow_run_status,
    op_list_accounts,
    op_list_alpha_drops,
    op_list_ephemeral_joins,
    op_list_loot_items,
    op_list_proxy_pool,
    op_list_workflows,
    op_propose_workflow_heal,
    op_retry_failed_accounts,
    op_run_workflow,
    op_stop_workflow,
    op_toggle_workflow,
    op_trigger_account_warmup,
    op_trigger_daily_catchup,
    op_update_workflow,
    op_validate_workflow,
)
from backend.services.api_tokens import scope_allows
from tg_signer import __version__ as APP_VERSION

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
_MAX_MCP_BATCH_SIZE = 20
_MAX_JSON_DEPTH = 20
_MAX_SAMPLE_REPLY_LEN = 4000
_MAX_QUERY_LEN = 200
_MAX_ACCOUNT_NAMES = 200
_SAFE_MCP_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,96}$")
_logger = logging.getLogger("backend.mcp")


def _exceeds_json_depth(obj: Any, max_depth: int = _MAX_JSON_DEPTH) -> bool:
    stack: List[Tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            return True
        if isinstance(cur, dict):
            for val in cur.values():
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
        elif isinstance(cur, list):
            for item in cur:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))
    return False


def _parse_bounded_int(raw: Any, *, default: int, minimum: int, maximum: int, name: str) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        try:
            if isinstance(raw, bool):
                raise ValueError
            parsed = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"参数 `{name}` 必须为整数") from exc
    else:
        parsed = raw
    return max(minimum, min(parsed, maximum))


def _sanitize_session_id(candidate: Optional[str]) -> Optional[str]:
    if not candidate:
        return None
    cleaned = str(candidate).strip()
    if _SAFE_MCP_SESSION_ID_RE.match(cleaned):
        return cleaned
    return None

MCP_TOOLS: List[Dict[str, Any]] = [
    # ---- READ SCOPE ----
    {
        "name": "get_system_overview",
        "scope": "read",
        "description": "获取 TG-SignPulse 系统运行状态概览（内存、磁盘、定时排程、运行中任务、异常任务与失效账号）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_daily_briefing",
        "scope": "read",
        "description": "一键获取今日巡检简报（今日成功率、失败任务与样本、掉线账号、当前运行中任务及即将执行的排程队列），适合 AI 单次调用汇总全盘情况。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_workflows",
        "scope": "read",
        "description": "列出所有自动化工作流及其启用状态、触发方式、目标机器人、下次预计执行时间和最近运行结果。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "按任务名称、ID 或目标关键词模糊搜索（可选）"},
                "enabled": {"type": "boolean", "description": "仅筛选启用(true)或暂停(false)的任务（可选）"},
                "trigger_mode": {
                    "type": "string",
                    "enum": ["range", "daily", "interval", "monitor", "manual"],
                    "description": "按触发方式筛选（可选）",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_workflow",
        "scope": "read",
        "description": "查询指定工作流的完整步骤编排、触发配置与当前实时运行状态（支持传工作流 ID 或名称）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称（支持模糊匹配唯一名称）"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_workflow_run_status",
        "scope": "read",
        "description": "查询指定工作流的当前执行状态、成功/失败账号数及最新实时日志。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_workflow_history",
        "scope": "read",
        "description": "获取指定工作流最近 N 次历史运行记录与各账号执行详情。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_accounts",
        "scope": "read",
        "description": "列出已登录的 Telegram 账号安全状态摘要（名称、备注、分组标签、在线状态、绑定任务数；绝不返回 Session 凭据）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_recent_logs",
        "scope": "read",
        "description": "查询全局最近的任务执行日志，可按账号名、成功/失败状态或日期过滤。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30},
                "account_name": {"type": "string", "description": "按 Telegram 账号名筛选（可选）"},
                "success": {"type": "boolean", "description": "仅看成功(true)或失败(false)记录（可选）"},
                "date": {"type": "string", "description": "按日期筛选，格式 YYYY-MM-DD（可选）"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_points_ledger",
        "scope": "read",
        "description": "查询签到积分/余额提取账本、连签天数及较上次变化。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_name": {"type": "string", "description": "按账号名筛选（可选）"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "additionalProperties": False,
        },
    },
    # ---- CONTROL SCOPE ----
    {
        "name": "run_workflow",
        "scope": "control",
        "description": "立即启动运行指定工作流，可选指定部分账号列表进行调试运行。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "account_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：仅对指定账号列表执行",
                },
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stop_workflow",
        "scope": "control",
        "description": "立即请求停止正在运行中的工作流。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "retry_failed_accounts",
        "scope": "control",
        "description": "仅重试指定工作流上次执行中失败的账号。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "toggle_workflow",
        "scope": "control",
        "description": "启用或暂停指定工作流，并立即同步后台定时排程与监控状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "enabled": {"type": "boolean", "description": "true=启用，false=暂停"},
            },
            "required": ["workflow", "enabled"],
            "additionalProperties": False,
        },
    },
    {
        "name": "diagnose_workflow",
        "scope": "control",
        "description": "对指定工作流执行静态健康预检、历史失败原因诊断，以及可选的无副作用模拟演练（dry-run）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "include_dry_run": {"type": "boolean", "default": False, "description": "是否同时运行模拟演练（不发送真实消息）"},
                "sample_reply": {"type": "string", "default": "", "description": "模拟演练时机器人返回的示例文本（可选）"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "validate_workflow",
        "scope": "read",
        "description": "对指定工作流运行只读静态配置健康检查（校验目标机器人、节点必填项、分支目标与定时配置，无任何副作用）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "dry_run_workflow",
        "scope": "read",
        "description": "对指定工作流进行无副作用模拟演练（dry-run），验证模板变量渲染、条件分支路径与提取正则（不连接 Telegram、不发真实消息）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "sample_reply": {"type": "string", "default": "", "description": "模拟机器人回复的示例文本（可选）"},
                "account_name": {"type": "string", "default": "", "description": "模拟使用的账号名称（可选，用于渲染 {var.xxx}）"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    # ---- WRITE SCOPE ----
    {
        "name": "create_workflow",
        "scope": "write",
        "description": "创建一条新的自动化工作流并同步定时调度（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "任务名称"},
                "description": {"type": "string"},
                "target_bot": {"type": "string", "description": "目标机器人/群组 @username 或链接"},
                "target_bots": {"type": "array", "items": {"type": "string"}},
                "account_names": {"type": "array", "items": {"type": "string"}, "description": "账号列表或 ['*']"},
                "trigger_mode": {"type": "string", "enum": ["range", "daily", "interval", "monitor", "manual"], "default": "range"},
                "schedule_time": {"type": "string", "default": "08:00"},
                "range_start": {"type": "string", "default": "08:00"},
                "range_end": {"type": "string", "default": "09:30"},
                "interval_minutes": {"type": "integer", "minimum": 5, "maximum": 1440},
                "shuffle_accounts": {"type": "boolean", "default": False},
                "max_accounts_per_run": {"type": "integer", "minimum": 0, "maximum": 500, "default": 0},
                "referral_mode": {"type": "string", "enum": ["off", "star", "ring"], "default": "off"},
                "referral_var": {"type": "string", "default": "ref_link"},
                "auto_reschedule_cooldown": {"type": "boolean", "default": False},
                "snipe_enabled": {"type": "boolean", "default": False},
                "snipe_time": {"type": "string"},
                "enabled": {"type": "boolean", "default": True},
                "steps": {"type": "array", "items": {"type": "object"}, "description": "工作流动作步骤数组"},
            },
            "required": ["name", "steps"],
        },
    },
    {
        "name": "update_workflow",
        "scope": "write",
        "description": "修改指定工作流的配置字段（如名称、定时、目标、步骤或启用状态，需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "要修改的工作流 ID 或名称"},
                "updates": {"type": "object", "description": "要更新的字段字典"},
            },
            "required": ["workflow", "updates"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_workflow",
        "scope": "write",
        "description": "永久删除指定工作流并同步移除定时任务（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "要删除的工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    # ---- AUTOMATION PARITY (READ & WRITE) ----
    {
        "name": "list_loot_items",
        "scope": "read",
        "description": "查询战利品/卡密库列表及状态汇总（支持按状态、分类、账号、关键词过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["unused", "used", "expired"]},
                "category": {"type": "string", "maxLength": 32},
                "account_name": {"type": "string", "maxLength": 64},
                "q": {"type": "string", "maxLength": 100},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_ephemeral_joins",
        "scope": "read",
        "description": "查询临时加群记录与到期退群汇总。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["active", "due", "left", "kept", "failed"]},
                "account_name": {"type": "string", "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 100},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_proxy_pool",
        "scope": "read",
        "description": "查看专属代理池节点健康状态摘要（已脱敏，绝不返回代理明文密码）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_alpha_drops",
        "scope": "read",
        "description": "查询 Alpha 线报发现雷达入库列表（支持按状态与最低评分过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["new", "drafted", "dismissed"]},
                "min_score": {"type": "integer", "minimum": 0, "maximum": 10, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "propose_workflow_heal",
        "scope": "read",
        "description": "基于最近一次失败快照，为指定工作流生成自愈步骤修改建议（只读，不修改任务）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
            },
            "required": ["workflow"],
            "additionalProperties": False,
        },
    },
    {
        "name": "apply_workflow_heal",
        "scope": "write",
        "description": "将自愈建议的新步骤应用到指定工作流并同步调度器（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流 ID 或名称"},
                "steps": {"type": "array", "items": {"type": "object"}, "description": "新的工作流步骤数组"},
            },
            "required": ["workflow", "steps"],
            "additionalProperties": False,
        },
    },
    {
        "name": "cleanup_ephemeral_joins",
        "scope": "write",
        "description": "立即执行到期临时群组自动退群清理（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_name": {"type": "string", "maxLength": 64},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "check_proxy_pool",
        "scope": "write",
        "description": "立即对代理池内所有启用节点执行连通性与延迟测活（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "trigger_daily_catchup",
        "scope": "write",
        "description": "立即扫描并补跑今日漏签的定时工作流（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "unquarantine_accounts",
        "scope": "write",
        "description": "批量解除指定账号的熔断隔离状态；不传 account_names 时解除全部已隔离账号（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_names": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 64},
                    "maxItems": 200,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "batch_update_account_tags",
        "scope": "write",
        "description": "批量为多个账号添加、覆盖或移除分组标签（需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account_names": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 64},
                    "minItems": 1,
                    "maxItems": 200,
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "maxItems": 30,
                },
                "mode": {"type": "string", "enum": ["add", "set", "remove"], "default": "add"},
            },
            "required": ["account_names", "tags"],
            "additionalProperties": False,
        },
    },
    {
        "name": "trigger_account_warmup",
        "scope": "write",
        "description": "立即执行一次账号轻互动保活巡检（防僵死，需要 write 权限密钥）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

_TOOL_MAP: Dict[str, Dict[str, Any]] = {t["name"]: t for t in MCP_TOOLS}

MCP_RESOURCES: List[Dict[str, Any]] = [
    {
        "uri": "tg-signpulse://overview",
        "name": "System Runtime Overview",
        "description": "实时系统状态、内存与磁盘、异常任务和失效账号汇总。",
        "mimeType": "application/json",
    },
    {
        "uri": "tg-signpulse://workflows",
        "name": "All Workflows",
        "description": "全部自动化工作流列表与最近执行摘要。",
        "mimeType": "application/json",
    },
    {
        "uri": "tg-signpulse://accounts",
        "name": "Telegram Accounts Health",
        "description": "已登录 Telegram 账号的健康状态列表（不含敏感凭据）。",
        "mimeType": "application/json",
    },
    {
        "uri": "tg-signpulse://logs/recent",
        "name": "Recent Execution Logs",
        "description": "最近 30 条自动化签到与任务执行日志。",
        "mimeType": "application/json",
    },
]


def _jsonrpc_result(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _tool_text_result(payload: Any, *, is_error: bool = False) -> Dict[str, Any]:
    text = (
        payload
        if isinstance(payload, str)
        else json.dumps(payload, ensure_ascii=False, indent=2)
    )
    text = redact_sensitive_text(text)
    res: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        res["isError"] = True
    return res


async def _execute_tool(
    name: str,
    arguments: Dict[str, Any],
    granted_scope: str,
    *,
    actor: str = "agent",
) -> Dict[str, Any]:
    meta = _TOOL_MAP.get(name)
    if not meta:
        return _tool_text_result({"error": f"Unknown tool: {redact_sensitive_text(name)[:128]}"}, is_error=True)

    required_scope = str(meta.get("scope") or "read")
    target_hint = str(arguments.get("workflow") or arguments.get("name") or "") if isinstance(arguments, dict) else ""
    if not scope_allows(granted_scope, required_scope):
        record_agent_audit(
            channel="mcp",
            action=name,
            actor=actor,
            scope=granted_scope,
            target=target_hint,
            ok=False,
            detail=f"INSUFFICIENT_SCOPE (needs {required_scope})",
        )
        return _tool_text_result(
            {
                "error": "INSUFFICIENT_SCOPE",
                "message": f"工具 `{name}` 需要 `{required_scope}` 权限，当前 API 密钥权限为 `{granted_scope}`",
            },
            is_error=True,
        )

    args = arguments if isinstance(arguments, dict) else {}
    should_audit = required_scope in ("control", "write")
    try:
        result: Optional[Dict[str, Any]] = None
        if name == "get_system_overview":
            result = _tool_text_result(op_get_overview())
        elif name == "get_daily_briefing":
            result = _tool_text_result(op_get_daily_briefing())
        elif name == "list_workflows":
            query_str = str(args.get("query") or "")
            if len(query_str) > _MAX_QUERY_LEN:
                raise ValueError(f"参数 `query` 长度不能超过 {_MAX_QUERY_LEN}")
            result = _tool_text_result(
                op_list_workflows(
                    query=query_str,
                    enabled=args.get("enabled") if isinstance(args.get("enabled"), bool) else None,
                    trigger_mode=args.get("trigger_mode"),
                )
            )
        elif name == "get_workflow":
            result = _tool_text_result(op_get_workflow(str(args.get("workflow") or "")[:200]))
        elif name == "get_workflow_run_status":
            result = _tool_text_result(op_get_workflow_run_status(str(args.get("workflow") or "")[:200]))
        elif name == "get_workflow_history":
            result = _tool_text_result(
                op_get_workflow_history(
                    str(args.get("workflow") or "")[:200],
                    limit=_parse_bounded_int(args.get("limit"), default=10, minimum=1, maximum=50, name="limit"),
                )
            )
        elif name == "list_accounts":
            result = _tool_text_result(op_list_accounts())
        elif name == "get_recent_logs":
            result = _tool_text_result(
                op_get_recent_logs(
                    limit=_parse_bounded_int(args.get("limit"), default=30, minimum=1, maximum=200, name="limit"),
                    account_name=str(args["account_name"])[:64] if args.get("account_name") else None,
                    success=args.get("success") if isinstance(args.get("success"), bool) else None,
                    date=str(args["date"])[:32] if args.get("date") else None,
                )
            )
        elif name == "get_points_ledger":
            result = _tool_text_result(
                op_get_points_ledger(
                    account_name=str(args["account_name"])[:64] if args.get("account_name") else None,
                    limit=_parse_bounded_int(args.get("limit"), default=50, minimum=1, maximum=200, name="limit"),
                )
            )
        elif name == "validate_workflow":
            result = _tool_text_result(op_validate_workflow(str(args.get("workflow") or "")[:200]))
        elif name == "dry_run_workflow":
            sample_reply = str(args.get("sample_reply") or "")
            if len(sample_reply) > _MAX_SAMPLE_REPLY_LEN:
                raise ValueError(f"参数 `sample_reply` 长度不能超过 {_MAX_SAMPLE_REPLY_LEN}")
            result = _tool_text_result(
                op_dry_run_workflow(
                    str(args.get("workflow") or "")[:200],
                    sample_reply=sample_reply,
                    account_name=str(args.get("account_name") or "")[:64],
                )
            )
        elif name == "run_workflow":
            acc_names = args.get("account_names")
            if acc_names is not None:
                if (
                    not isinstance(acc_names, list)
                    or len(acc_names) > _MAX_ACCOUNT_NAMES
                    or not all(isinstance(a, str) and len(a.strip()) <= 64 for a in acc_names)
                ):
                    raise ValueError(f"参数 `account_names` 必须为不超过 {_MAX_ACCOUNT_NAMES} 项的字符串数组")
            result = _tool_text_result(
                await op_run_workflow(
                    str(args.get("workflow") or "")[:200],
                    account_names=acc_names,
                )
            )
        elif name == "stop_workflow":
            result = _tool_text_result(await op_stop_workflow(str(args.get("workflow") or "")[:200]))
        elif name == "retry_failed_accounts":
            result = _tool_text_result(await op_retry_failed_accounts(str(args.get("workflow") or "")[:200]))
        elif name == "toggle_workflow":
            if "enabled" not in args or not isinstance(args.get("enabled"), bool):
                raise ValueError("参数 `enabled` 必须为布尔值 (true/false)")
            result = _tool_text_result(
                await op_toggle_workflow(str(args.get("workflow") or "")[:200], bool(args["enabled"]))
            )
        elif name == "diagnose_workflow":
            sample_reply = str(args.get("sample_reply") or "")
            if len(sample_reply) > _MAX_SAMPLE_REPLY_LEN:
                raise ValueError(f"参数 `sample_reply` 长度不能超过 {_MAX_SAMPLE_REPLY_LEN}")
            result = _tool_text_result(
                op_diagnose_workflow(
                    str(args.get("workflow") or "")[:200],
                    include_dry_run=bool(args.get("include_dry_run", False)),
                    sample_reply=sample_reply,
                )
            )
        elif name == "create_workflow":
            result = _tool_text_result(await op_create_workflow(args))
        elif name == "update_workflow":
            updates = args.get("updates")
            if not isinstance(updates, dict):
                raise ValueError("参数 `updates` 必须为对象字典")
            result = _tool_text_result(await op_update_workflow(str(args.get("workflow") or "")[:200], updates))
        elif name == "delete_workflow":
            result = _tool_text_result(await op_delete_workflow(str(args.get("workflow") or "")[:200]))
        elif name == "list_loot_items":
            result = _tool_text_result(
                op_list_loot_items(
                    status=str(args["status"])[:24] if args.get("status") else None,
                    category=str(args["category"])[:32] if args.get("category") else None,
                    account_name=str(args["account_name"])[:64] if args.get("account_name") else None,
                    q=str(args["q"])[:100] if args.get("q") else None,
                    limit=_parse_bounded_int(args.get("limit"), default=50, minimum=1, maximum=200, name="limit"),
                )
            )
        elif name == "list_ephemeral_joins":
            result = _tool_text_result(
                op_list_ephemeral_joins(
                    status=str(args["status"])[:24] if args.get("status") else None,
                    account_name=str(args["account_name"])[:64] if args.get("account_name") else None,
                    limit=_parse_bounded_int(args.get("limit"), default=100, minimum=1, maximum=200, name="limit"),
                )
            )
        elif name == "list_proxy_pool":
            result = _tool_text_result(op_list_proxy_pool())
        elif name == "list_alpha_drops":
            result = _tool_text_result(
                op_list_alpha_drops(
                    status=str(args["status"])[:24] if args.get("status") else None,
                    min_score=_parse_bounded_int(args.get("min_score"), default=0, minimum=0, maximum=10, name="min_score"),
                    limit=_parse_bounded_int(args.get("limit"), default=50, minimum=1, maximum=200, name="limit"),
                )
            )
        elif name == "propose_workflow_heal":
            result = _tool_text_result(await op_propose_workflow_heal(str(args.get("workflow") or "")[:200]))
        elif name == "apply_workflow_heal":
            steps_arg = args.get("steps")
            if not isinstance(steps_arg, list) or not steps_arg or len(steps_arg) > 100:
                raise ValueError("参数 `steps` 必须为 1-100 项的非空步骤数组")
            result = _tool_text_result(
                await op_apply_workflow_heal(str(args.get("workflow") or "")[:200], steps_arg)
            )
        elif name == "cleanup_ephemeral_joins":
            result = _tool_text_result(
                await op_cleanup_ephemeral_joins(
                    account_name=str(args["account_name"])[:64] if args.get("account_name") else None
                )
            )
        elif name == "check_proxy_pool":
            result = _tool_text_result(await op_check_proxy_pool())
        elif name == "trigger_daily_catchup":
            result = _tool_text_result(await op_trigger_daily_catchup())
        elif name == "unquarantine_accounts":
            acc_names = args.get("account_names")
            if acc_names is not None:
                if (
                    not isinstance(acc_names, list)
                    or len(acc_names) > _MAX_ACCOUNT_NAMES
                    or not all(isinstance(a, str) and len(a.strip()) <= 64 for a in acc_names)
                ):
                    raise ValueError(f"参数 `account_names` 必须为不超过 {_MAX_ACCOUNT_NAMES} 项的字符串数组")
            result = _tool_text_result(op_batch_unquarantine_accounts(acc_names or None))
        elif name == "batch_update_account_tags":
            acc_names = args.get("account_names")
            tags = args.get("tags")
            if (
                not isinstance(acc_names, list)
                or not acc_names
                or len(acc_names) > _MAX_ACCOUNT_NAMES
                or not all(isinstance(a, str) and len(a.strip()) <= 64 for a in acc_names)
            ):
                raise ValueError(f"参数 `account_names` 必须为 1-{_MAX_ACCOUNT_NAMES} 项的字符串数组")
            if (
                not isinstance(tags, list)
                or len(tags) > 30
                or not all(isinstance(t, str) and len(t) <= 64 for t in tags)
            ):
                raise ValueError("参数 `tags` 必须为不超过 30 项的字符串数组（单项不超过 64 字符）")
            mode_val = str(args.get("mode") or "add").strip().lower()
            if mode_val not in ("add", "set", "remove"):
                raise ValueError("参数 `mode` 仅支持 add / set / remove")
            result = _tool_text_result(
                op_batch_update_account_tags(acc_names, tags, mode=mode_val)
            )
        elif name == "trigger_account_warmup":
            result = _tool_text_result(await op_trigger_account_warmup())

        if result is not None:
            if should_audit:
                record_agent_audit(
                    channel="mcp",
                    action=name,
                    actor=actor,
                    scope=granted_scope,
                    target=target_hint,
                    ok=True,
                )
            return result
    except LookupError as exc:
        safe_msg = redact_sensitive_text(str(exc))
        if should_audit:
            record_agent_audit(channel="mcp", action=name, actor=actor, scope=granted_scope, target=target_hint, ok=False, detail=safe_msg)
        return _tool_text_result({"error": "NOT_FOUND", "message": safe_msg}, is_error=True)
    except ValueError as exc:
        safe_msg = redact_sensitive_text(str(exc))
        if should_audit:
            record_agent_audit(channel="mcp", action=name, actor=actor, scope=granted_scope, target=target_hint, ok=False, detail=safe_msg)
        return _tool_text_result({"error": "INVALID_ARGUMENT", "message": safe_msg}, is_error=True)
    except Exception as exc:
        _logger.exception("Unhandled MCP tool error tool=%s actor=%s: %s", name, actor, exc)
        if should_audit:
            record_agent_audit(channel="mcp", action=name, actor=actor, scope=granted_scope, target=target_hint, ok=False, detail=redact_sensitive_text(str(exc)))
        return _tool_text_result({"error": "EXECUTION_ERROR", "message": "Internal tool execution error"}, is_error=True)

    return _tool_text_result({"error": f"Unhandled tool: {name}"}, is_error=True)


async def handle_mcp_jsonrpc(
    payload: Any,
    *,
    granted_scope: str,
    incoming_session_id: Optional[str] = None,
    actor: str = "agent",
) -> Tuple[Optional[Any], Dict[str, str]]:
    """Process a single JSON-RPC 2.0 request/notification or batch.

    Returns (response_body_or_None_for_202, extra_headers).
    """
    extra_headers: Dict[str, str] = {}

    if _exceeds_json_depth(payload):
        return _jsonrpc_error(None, -32600, "Invalid Request: JSON nesting depth exceeds limit"), extra_headers

    if isinstance(payload, list):
        if not payload:
            return _jsonrpc_error(None, -32600, "Invalid Request: empty batch"), extra_headers
        if len(payload) > _MAX_MCP_BATCH_SIZE:
            return _jsonrpc_error(
                None,
                -32600,
                f"Invalid Request: batch size exceeds limit (max {_MAX_MCP_BATCH_SIZE})",
            ), extra_headers
        responses = []
        for item in payload:
            resp, hdrs = await _handle_single_rpc(
                item,
                granted_scope=granted_scope,
                incoming_session_id=incoming_session_id,
                actor=actor,
            )
            extra_headers.update(hdrs)
            if resp is not None:
                responses.append(resp)
        return (responses if responses else None), extra_headers

    return await _handle_single_rpc(
        payload,
        granted_scope=granted_scope,
        incoming_session_id=incoming_session_id,
        actor=actor,
    )


async def _handle_single_rpc(
    msg: Any,
    *,
    granted_scope: str,
    incoming_session_id: Optional[str],
    actor: str = "agent",
) -> Tuple[Optional[Dict[str, Any]], Dict[str, str]]:
    headers: Dict[str, str] = {}
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        req_id = msg.get("id") if isinstance(msg, dict) else None
        return _jsonrpc_error(req_id, -32600, "Invalid JSON-RPC 2.0 Request"), headers

    method = msg["method"]
    if len(method) > 128:
        return _jsonrpc_error(msg.get("id"), -32600, "Invalid Request: method name too long"), headers
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    has_id = "id" in msg and msg["id"] is not None
    req_id = msg.get("id")

    # Notifications (no id) -> 202 Accepted with empty body
    if method.startswith("notifications/"):
        return None, headers

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "").strip()
        negotiated = (
            requested
            if requested in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        session_id = _sanitize_session_id(incoming_session_id) or f"mcp_{secrets.token_urlsafe(18)}"
        headers["Mcp-Session-Id"] = session_id
        return (
            _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {
                        "name": "tg-signpulse",
                        "title": "TG-SignPulse Automation Studio",
                        "version": APP_VERSION,
                    },
                    "instructions": (
                        "TG-SignPulse MCP server lets you inspect system status, list/diagnose workflows, "
                        "read execution logs and points ledgers, and start/stop/toggle Telegram automation tasks."
                    ),
                },
            ),
            headers,
        )

    if method == "ping":
        return (_jsonrpc_result(req_id, {}) if has_id else None), headers

    if method == "tools/list":
        visible_tools = [
            {
                "name": t["name"],
                "description": t["description"],
                "inputSchema": t["inputSchema"],
            }
            for t in MCP_TOOLS
            if scope_allows(granted_scope, str(t.get("scope") or "read"))
        ]
        return _jsonrpc_result(req_id, {"tools": visible_tools}), headers

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        if not tool_name or len(tool_name) > 128:
            return _jsonrpc_error(req_id, -32602, "Missing or invalid param: name"), headers
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, -32602, "Param `arguments` must be an object"), headers
        res = await _execute_tool(tool_name, arguments, granted_scope=granted_scope, actor=actor)
        return _jsonrpc_result(req_id, res), headers

    if method == "resources/list":
        return _jsonrpc_result(req_id, {"resources": MCP_RESOURCES}), headers

    if method == "resources/read":
        uri = str(params.get("uri") or "").strip()
        if len(uri) > 256:
            return _jsonrpc_error(req_id, -32602, "Invalid param: uri too long"), headers
        try:
            if uri == "tg-signpulse://overview":
                data = op_get_overview()
            elif uri == "tg-signpulse://workflows":
                data = op_list_workflows()
            elif uri == "tg-signpulse://accounts":
                data = op_list_accounts()
            elif uri == "tg-signpulse://logs/recent":
                data = op_get_recent_logs(limit=30)
            else:
                return _jsonrpc_error(req_id, -32002, f"Resource not found: {redact_sensitive_text(uri)[:120]}"), headers
            serialized = redact_sensitive_text(json.dumps(data, ensure_ascii=False, indent=2))
            return (
                _jsonrpc_result(
                    req_id,
                    {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "application/json",
                                "text": serialized,
                            }
                        ]
                    },
                ),
                headers,
            )
        except Exception as exc:
            _logger.exception("Unhandled MCP resource read error uri=%s: %s", uri, exc)
            return _jsonrpc_error(req_id, -32603, "Internal resource read error"), headers

    if not has_id:
        return None, headers
    return _jsonrpc_error(req_id, -32601, f"Method not found: {redact_sensitive_text(method)[:128]}"), headers
