"""Redacted single-line shareable workflow recipe encoder/decoder."""

from __future__ import annotations

import base64
import copy
import json
import re
import zlib
from typing import Any, Dict, List

from backend.core.logging_utils import redact_sensitive_text

RECIPE_PREFIX = "tgsp-recipe:v1:"
MAX_RECIPE_LENGTH = 32768
MAX_DECOMPRESSED_BYTES = 131072

_SENSITIVE_HEADER_RE = re.compile(
    r"^(\s*(?:authorization|proxy-authorization|cookie|set-cookie|x-api-key|api-key|x-auth-token|x-access-token|x-csrf-token|x-auth|x-api-token|x-telegram-bot-api-secret-token|x-secret|token)\s*:\s*)(.+)$",
    flags=re.I | re.M,
)
_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-access-token",
        "x-csrf-token",
        "x-auth",
        "x-api-token",
        "x-telegram-bot-api-secret-token",
        "x-secret",
        "token",
    }
)
_PRIVATE_CHAT_ID_RE = re.compile(r"^-?\d{6,}$")
_URL_SECRET_PARAM_RE = re.compile(
    r"([?&](?:token|access_token|auth_token|secret|client_secret|signature|sig|auth|password|pass|key|api_key|apikey|clientKey)=)[^&#\s\"']+",
    flags=re.I,
)
_PORTABLE_FIELDS = (
    "name",
    "description",
    "category",
    "tags",
    "target_bot",
    "target_bots",
    "target_interval",
    "continue_on_target_error",
    "auto_start_target",
    "account_interval",
    "shuffle_accounts",
    "max_accounts_per_run",
    "referral_mode",
    "referral_var",
    "auto_reschedule_cooldown",
    "snipe_enabled",
    "snipe_time",
    "trigger_mode",
    "schedule_time",
    "daily_times",
    "range_start",
    "range_end",
    "interval_minutes",
    "quiet_hours",
    "schedule_days",
    "retry_failed_after_minutes",
    "max_consecutive_failures",
    "monitor_config",
    "steps",
    "edges",
)


def _redact_chat_targets(raw: str, redacted_fields: List[str], field_label: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    tokens = [t.strip() for t in re.split(r"[\n,，]+", text) if t.strip()]
    kept: List[str] = []
    removed = False
    for tok in tokens:
        low = tok.lower()
        if low == "me" or tok.startswith("@") or "t.me/" in low:
            kept.append(tok)
        elif _PRIVATE_CHAT_ID_RE.match(tok):
            removed = True
        else:
            kept.append(tok)
    if removed and field_label not in redacted_fields:
        redacted_fields.append(field_label)
    return ", ".join(kept)


def _redact_headers(raw_headers: str, redacted_fields: List[str]) -> str:
    text = str(raw_headers or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                changed = False
                sanitized: Dict[str, Any] = {}
                for k, v in obj.items():
                    if str(k).strip().lower() in _SENSITIVE_HEADER_KEYS:
                        sanitized[k] = "<REDACTED>"
                        changed = True
                    else:
                        sanitized[k] = v
                if changed and "http_request.headers" not in redacted_fields:
                    redacted_fields.append("http_request.headers")
                return json.dumps(sanitized, ensure_ascii=False)
        except Exception:
            pass
    new_text, count = _SENSITIVE_HEADER_RE.subn(r"\1<REDACTED>", text)
    if count > 0 and "http_request.headers" not in redacted_fields:
        redacted_fields.append("http_request.headers")
    return new_text


def _redact_url_value(raw_url: str, redacted_fields: List[str], field_label: str) -> str:
    text = str(raw_url or "").strip()
    if not text:
        return ""
    redacted = redact_sensitive_text(text)
    redacted = _URL_SECRET_PARAM_RE.sub(r"\1<REDACTED>", redacted)
    if redacted != text and field_label not in redacted_fields:
        redacted_fields.append(field_label)
    return redacted


def encode_workflow_recipe(wf: Dict[str, Any]) -> Dict[str, Any]:
    """Encode a workflow into a redacted single-line shareable recipe string."""
    if not isinstance(wf, dict):
        raise ValueError("无效的工作流对象")

    redacted_fields: List[str] = []
    if wf.get("account_names") and wf.get("account_names") != ["*"]:
        redacted_fields.append("account_names")
    if wf.get("webhook_enabled") or wf.get("webhook_secret"):
        redacted_fields.append("webhook_secret")

    payload: Dict[str, Any] = {"schema_version": 1}
    for key in _PORTABLE_FIELDS:
        if key in wf:
            payload[key] = copy.deepcopy(wf[key])

    payload["account_names"] = ["*"]
    payload["webhook_enabled"] = False
    payload["enabled"] = False

    if isinstance(payload.get("target_bot"), str) and _PRIVATE_CHAT_ID_RE.match(payload["target_bot"].strip()):
        payload["target_bot"] = ""
        if "target_bot" not in redacted_fields:
            redacted_fields.append("target_bot")
    if isinstance(payload.get("target_bots"), list):
        filtered_targets = []
        removed_t = False
        for tb in payload["target_bots"]:
            s = str(tb or "").strip()
            if _PRIVATE_CHAT_ID_RE.match(s):
                removed_t = True
            elif s:
                filtered_targets.append(s)
        payload["target_bots"] = filtered_targets
        if removed_t and "target_bots" not in redacted_fields:
            redacted_fields.append("target_bots")

    mon = payload.get("monitor_config")
    if isinstance(mon, dict) and mon.get("listen_chats"):
        mon["listen_chats"] = _redact_chat_targets(
            str(mon.get("listen_chats") or ""),
            redacted_fields,
            "monitor_config.listen_chats",
        )

    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            st_type = str(step.get("type") or "")
            if st_type == "http_request":
                if step.get("headers"):
                    step["headers"] = _redact_headers(str(step["headers"]), redacted_fields)
                if step.get("url"):
                    step["url"] = _redact_url_value(str(step["url"]), redacted_fields, "http_request.url")
                if step.get("body"):
                    raw_body = str(step["body"])
                    red_body = redact_sensitive_text(raw_body)
                    if red_body != raw_body:
                        step["body"] = red_body
                        if "http_request.body" not in redacted_fields:
                            redacted_fields.append("http_request.body")
            elif st_type == "open_webapp" and step.get("webapp_url"):
                step["webapp_url"] = _redact_url_value(
                    str(step["webapp_url"]), redacted_fields, "open_webapp.webapp_url"
                )
            elif st_type in ("forward_message", "ai_reply") and step.get("target_chat"):
                tc = str(step["target_chat"]).strip()
                if _PRIVATE_CHAT_ID_RE.match(tc):
                    step["target_chat"] = "me"
                    if f"{st_type}.target_chat" not in redacted_fields:
                        redacted_fields.append(f"{st_type}.target_chat")

    canonical = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    compressed = zlib.compress(canonical, level=6)
    encoded = base64.urlsafe_b64encode(compressed).rstrip(b"=").decode("ascii")
    recipe = f"{RECIPE_PREFIX}{encoded}"
    if len(recipe) > MAX_RECIPE_LENGTH:
        raise ValueError("工作流配方过大，无法生成单行分享口令")

    return {
        "recipe": recipe,
        "name": str(payload.get("name") or ""),
        "redacted_fields": redacted_fields,
    }


def _exceeds_json_depth(value: Any, max_depth: int = 12, _depth: int = 0) -> bool:
    if _depth > max_depth:
        return True
    if isinstance(value, dict):
        return any(_exceeds_json_depth(v, max_depth, _depth + 1) for v in value.values())
    if isinstance(value, list):
        return any(_exceeds_json_depth(v, max_depth, _depth + 1) for v in value)
    return False


def decode_workflow_recipe(code: str) -> Dict[str, Any]:
    """Parse and validate a single-line shareable workflow recipe string."""
    raw = str(code or "").strip()
    if not raw:
        raise ValueError("分享口令不能为空")
    if len(raw) > MAX_RECIPE_LENGTH:
        raise ValueError("分享口令长度超过安全上限")
    if not raw.startswith(RECIPE_PREFIX):
        raise ValueError(f"分享口令格式无效，应以 {RECIPE_PREFIX} 开头")

    b64_part = raw[len(RECIPE_PREFIX) :].strip()
    if not b64_part:
        raise ValueError("分享口令内容为空")
    padded = b64_part + ("=" * ((4 - len(b64_part) % 4) % 4))
    try:
        compressed = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise ValueError("分享口令 Base64 解码失败") from exc

    try:
        decompressor = zlib.decompressobj()
        decompressed = decompressor.decompress(compressed, MAX_DECOMPRESSED_BYTES + 1)
        if len(decompressed) > MAX_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
            raise ValueError("分享口令解压后体积超过安全上限")
        if not decompressor.eof:
            decompressed += decompressor.flush(MAX_DECOMPRESSED_BYTES + 1 - len(decompressed))
            if len(decompressed) > MAX_DECOMPRESSED_BYTES:
                raise ValueError("分享口令解压后体积超过安全上限")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("分享口令解压失败，可能已损坏") from exc

    try:
        data = json.loads(decompressed.decode("utf-8"))
    except Exception as exc:
        raise ValueError("分享口令 JSON 解析失败") from exc

    if not isinstance(data, dict):
        raise ValueError("分享口令数据结构无效")
    if _exceeds_json_depth(data, max_depth=12):
        raise ValueError("分享口令 JSON 嵌套过深")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("分享口令缺少有效的工作流节点 (steps)")
    if len(steps) > 100:
        raise ValueError("分享口令节点数量超过安全上限")
    if "name" in data and data["name"] is not None and not isinstance(data["name"], str):
        raise ValueError("分享口令 name 字段类型无效")
    if "tags" in data and data["tags"] is not None and not isinstance(data["tags"], (list, str)):
        raise ValueError("分享口令 tags 字段类型无效")

    from backend.services.workflows import normalize_step, normalize_workflow_tags

    normalized_steps = [normalize_step(step) for step in steps]
    out: Dict[str, Any] = {}
    for key in _PORTABLE_FIELDS:
        if key in data:
            out[key] = data[key]
    if "tags" in out:
        out["tags"] = normalize_workflow_tags(out.get("tags"))
    out["steps"] = normalized_steps
    out["account_names"] = ["*"]
    out["webhook_enabled"] = False
    out["enabled"] = False
    out.setdefault("name", "导入的分享配方")
    return out
