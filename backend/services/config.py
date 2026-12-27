"""
配置管理服务
提供任务配置的导入导出功能
"""

from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.config import get_settings
from backend.core.logging_utils import redact_sensitive_text
from backend.utils.names import validate_storage_name
from backend.utils.secret_box import (
    chmod_private,
    decrypt_secret,
    encrypt_secret,
    is_encrypted_secret,
)
from backend.utils.storage import (
    clear_data_dir_override,
    is_writable_dir,
    load_data_dir_override,
    save_data_dir_override,
)
from tg_signer.utils import atomic_write_json

settings = get_settings()
logger = logging.getLogger("backend.config")

_GLOBAL_SECRET_FIELDS = (
    "telegram_bot_token",
    "notify_bark_url",
    "notify_webhook_url",
    "global_proxy",
    "captcha_api_key",
    "captcha_proxy",
)
_MASKED_SECRET_RE = re.compile(r"(?:\*{3,}|•{3,}|●{3,})")


def is_masked_secret_placeholder(value: Any) -> bool:
    """Detect masked secret placeholders (e.g. '***', '****', 'sk-1****abcd', 'https://u:***@h')."""
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned:
        return False
    return bool(_MASKED_SECRET_RE.search(cleaned))


class ConfigService:
    """配置管理服务类"""

    def __init__(self):
        self.workdir = settings.resolve_workdir()
        self.signs_dir = self.workdir / "signs"
        self.monitors_dir = self.workdir / "monitors"
        self._cache_lock = threading.RLock()
        self._global_settings_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, Any]]] = None
        self._ai_config_cache: Optional[Tuple[Tuple[Any, ...], Optional[Dict[str, Any]]]] = None
        self._telegram_config_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, Any]]] = None

        # 确保目录存在
        self.signs_dir.mkdir(parents=True, exist_ok=True)
        self.monitors_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _file_cache_sig(path: Path) -> Tuple[str, int, int]:
        try:
            st = path.stat()
            return (str(path), int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            return (str(path), -1, -1)

    @staticmethod
    def _copy_settings_dict(data: Dict[str, Any]) -> Dict[str, Any]:
        copied = dict(data)
        if isinstance(copied.get("notify_channels"), list):
            copied["notify_channels"] = list(copied["notify_channels"])
        return copied

    def _invalidate_config_caches(self) -> None:
        with self._cache_lock:
            self._global_settings_cache = None
            self._ai_config_cache = None
            self._telegram_config_cache = None

    def list_sign_tasks(self) -> List[str]:
        """获取所有签到任务名称列表"""
        tasks = []

        if self.signs_dir.exists():
            # 扫描顶层目录 (兼容旧版)
            for path in self.signs_dir.iterdir():
                if path.is_dir():
                    # Check if it's a task directory (has config.json)
                    if (path / "config.json").exists():
                        tasks.append(path.name)
                    else:
                        # Check if it's an account directory containing tasks
                        for task_dir in path.iterdir():
                            if task_dir.is_dir() and (task_dir / "config.json").exists():
                                tasks.append(task_dir.name)

        return sorted(set(tasks))  # 去重并排序

    def list_monitor_tasks(self) -> List[str]:
        """获取所有监控任务名称列表"""
        tasks = []

        if self.monitors_dir.exists():
            for task_dir in self.monitors_dir.iterdir():
                if task_dir.is_dir():
                    config_file = task_dir / "config.json"
                    if config_file.exists():
                        tasks.append(task_dir.name)

        return sorted(tasks)

    def _find_sign_task_dirs(self, task_name: str) -> List[Path]:
        matches = []
        if not self.signs_dir.exists():
            return matches

        # 1. 旧版结构: signs/task
        direct_dir = self.signs_dir / task_name
        if (direct_dir / "config.json").exists():
            matches.append(direct_dir)

        # 2. 新版结构: signs/account/task
        for acc_dir in self.signs_dir.iterdir():
            if acc_dir.is_dir():
                nested_task_dir = acc_dir / task_name
                if (nested_task_dir / "config.json").exists():
                    matches.append(nested_task_dir)

        return matches

    def get_sign_config(
        self, task_name: str, account_name: Optional[str] = None
    ) -> Optional[Dict]:
        """
        获取签到任务配置

        Args:
            task_name: 任务名称
            account_name: 账号名称（可选）

        Returns:
            配置字典，如果不存在则返回 None
        """
        task_name = validate_storage_name(task_name, field_name="task_name")
        if account_name:
            account_name = validate_storage_name(account_name, field_name="account_name")
            task_dir = self.signs_dir / account_name / task_name
            config_file = task_dir / "config.json"
            if not config_file.exists():
                return None
        else:
            matches = self._find_sign_task_dirs(task_name)
            if not matches:
                return None
            if len(matches) > 1:
                raise ValueError(f"任务 {task_name} 存在于多个账号中，请指定 account_name")
            task_dir = matches[0]
            config_file = task_dir / "config.json"

        try:
            with open(config_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return None

    def save_sign_config(self, task_name: str, config: Dict) -> bool:
        """
        保存签到任务配置

        Args:
            task_name: 任务名称
            config: 配置字典

        Returns:
            是否成功保存
        """
        task_name = validate_storage_name(task_name, field_name="task_name")
        account_name = config.get("account_name", "")

        if account_name:
            account_name = validate_storage_name(account_name, field_name="account_name")
            # 使用新版结构: signs/account/task
            task_dir = self.signs_dir / account_name / task_name
        else:
            # 兼容旧版或无账号: signs/task
            task_dir = self.signs_dir / task_name

        task_dir.mkdir(parents=True, exist_ok=True)
        config_file = task_dir / "config.json"

        try:
            atomic_write_json(config_file, config, indent=2)
            return True
        except OSError:
            return False

    def delete_sign_config(
        self, task_name: str, account_name: Optional[str] = None
    ) -> bool:
        """
        删除签到任务配置

        Args:
            task_name: 任务名称
            account_name: 账号名称（可选）

        Returns:
            是否成功删除
        """
        task_name = validate_storage_name(task_name, field_name="task_name")
        if account_name:
            account_name = validate_storage_name(account_name, field_name="account_name")
            task_dir = self.signs_dir / account_name / task_name
            if not task_dir.exists():
                return False
        else:
            matches = self._find_sign_task_dirs(task_name)
            if not matches:
                return False
            if len(matches) > 1:
                raise ValueError(f"任务 {task_name} 存在于多个账号中，请指定 account_name")
            task_dir = matches[0]

        try:
            # 删除配置文件
            config_file = task_dir / "config.json"
            if config_file.exists():
                config_file.unlink()

            # 删除签到记录文件
            record_file = task_dir / "sign_record.json"
            if record_file.exists():
                record_file.unlink()

            # 删除目录
            # 注意：如果是嵌套结构，这里只删除了任务目录，没有删除可能变空的账号目录
            # 这通常是可以接受的，或者我们可以检查父目录是否为空并删除
            import shutil
            shutil.rmtree(task_dir)

            return True
        except OSError:
            return False

    def export_sign_task(
        self, task_name: str, account_name: Optional[str] = None
    ) -> Optional[str]:
        """
        导出签到任务配置为 JSON 字符串

        Args:
            task_name: 任务名称
            account_name: 账号名称（可选）

        Returns:
            JSON 字符串，如果任务不存在则返回 None
        """
        config = self.get_sign_config(task_name, account_name=account_name)

        if config is None:
            return None

        config = dict(config)
        config.pop("last_run", None)
        # Keep exported payload account-agnostic for cross-account imports.
        config.pop("account_name", None)

        # 添加元数据
        export_data = {
            "task_name": task_name,
            "task_type": "sign",
            "config": config,
        }

        return json.dumps(export_data, ensure_ascii=False, indent=2)

    def import_sign_task(
        self,
        json_str: str,
        task_name: Optional[str] = None,
        account_name: Optional[str] = None,
    ) -> bool:
        """
        导入签到任务配置

        Args:
            json_str: JSON 字符串
            task_name: 新任务名称（可选，如果不提供则使用原名称）
            account_name: 新账号名称（可选，如果不提供则使用原名称）

        Returns:
            是否成功导入
        """
        try:
            data = json.loads(json_str)

            # 验证数据格式
            if not isinstance(data, dict) or not isinstance(data.get("config"), dict):
                return False

            # 确定任务名称
            final_task_name = validate_storage_name(
                task_name or data.get("task_name", "imported_task"),
                field_name="task_name",
            )

            config = dict(data["config"])
            if account_name:
                account_name = validate_storage_name(
                    account_name, field_name="account_name"
                )
                config["account_name"] = account_name

            # 保存配置
            return self.save_sign_config(final_task_name, config)

        except (json.JSONDecodeError, KeyError, TypeError):
            return False

    def export_all_configs(self, include_secrets: bool = False) -> str:
        """
        导出所有配置（默认脱敏，不包含任何账号凭据、API 密钥或 Webhook 密钥）
        """
        all_configs = {
            "signs": {},
            "monitors": {},
            "workflows": [],
            "account_metadata": {},
            "settings": {},
        }

        # 导出所有签到任务
        if self.signs_dir.exists():
            # 1. 扫描顶层 (旧版)
            for path in self.signs_dir.iterdir():
                if path.is_dir() and (path / "config.json").exists():
                    try:
                        with open(path / "config.json", "r", encoding="utf-8") as f:
                            config = json.load(f)
                            config.pop("last_run", None)
                            key = path.name
                            if key in all_configs["signs"]:
                                key = f"{key}_{config.get('account_name', 'default')}"
                            all_configs["signs"][key] = config
                    except Exception:
                        pass

                # 2. 扫描账号层
                if path.is_dir():
                    for task_dir in path.iterdir():
                        if task_dir.is_dir() and (task_dir / "config.json").exists():
                            try:
                                with open(task_dir / "config.json", "r", encoding="utf-8") as f:
                                    config = json.load(f)
                                    config.pop("last_run", None)
                                    key = f"{task_dir.name}_{path.name}"
                                    account_name = config.get("account_name")
                                    if account_name:
                                        key = f"{config.get('name', task_dir.name)}@{account_name}"
                                    else:
                                        key = config.get("name", task_dir.name)

                                    if key in all_configs["signs"]:
                                        import uuid
                                        key = f"{key}_{str(uuid.uuid4())[:8]}"

                                    all_configs["signs"][key] = config
                            except Exception:
                                pass

        # 导出所有监控任务
        for task_name in self.list_monitor_tasks():
            config_file = self.monitors_dir / task_name / "config.json"
            if config_file.exists():
                try:
                    with open(config_file, "r", encoding="utf-8") as f:
                        config = json.load(f)
                        config.pop("last_run", None)
                        all_configs["monitors"][task_name] = config
                except (json.JSONDecodeError, OSError):
                    pass

        # 导出工作流
        try:
            from backend.services.workflows import get_workflow_service

            workflows_export = get_workflow_service().export_workflows()
            if not include_secrets and isinstance(workflows_export, list):
                scrubbed_wfs = []
                for wf in workflows_export:
                    if isinstance(wf, dict):
                        item = dict(wf)
                        item.pop("webhook_secret", None)
                        scrubbed_wfs.append(item)
                workflows_export = scrubbed_wfs
            all_configs["workflows"] = workflows_export
        except Exception:
            all_configs["workflows"] = []

        # 导出账号非敏感元数据（仅 remark / tags / vars，绝不包含 session_string 或 proxy 凭据）
        try:
            from backend.utils.tg_session import get_account_profile, list_account_names

            meta_map: Dict[str, Dict[str, Any]] = {}
            for acc_name in list_account_names():
                profile = get_account_profile(acc_name)
                remark = str(profile.get("remark") or "").strip()
                tags = list(profile.get("tags") or [])
                acc_vars = dict(profile.get("vars") or {})
                if remark or tags or acc_vars:
                    meta_map[acc_name] = {
                        "remark": remark,
                        "tags": tags,
                        "vars": acc_vars,
                    }
            all_configs["account_metadata"] = meta_map
        except Exception:
            all_configs["account_metadata"] = {}

        # 导出设置（对外导出默认移除所有敏感凭据与密钥）
        global_cfg = dict(self.get_global_settings() or {})
        ai_cfg = dict(self.get_ai_config() or {})
        tg_cfg = dict(self.get_telegram_config() or {})
        if not include_secrets:
            for secret_key in (
                "telegram_bot_token",
                "notify_bark_url",
                "notify_webhook_url",
                "global_proxy",
                "captcha_api_key",
                "captcha_proxy",
            ):
                if secret_key in global_cfg:
                    global_cfg[secret_key] = ""
            if "api_key" in ai_cfg:
                ai_cfg["api_key"] = ""
            if "api_hash" in tg_cfg:
                tg_cfg["api_hash"] = ""
            if "api_id" in tg_cfg:
                tg_cfg["api_id"] = ""
            if isinstance(global_cfg.get("captcha_base_url"), str) and global_cfg["captcha_base_url"]:
                global_cfg["captcha_base_url"] = redact_sensitive_text(global_cfg["captcha_base_url"])

        all_configs["settings"] = {
            "global": global_cfg,
            "ai": ai_cfg,
            "telegram": tg_cfg,
        }

        # 导出自动核销规则与代理池节点（脱敏模式下代理地址打码，绝不泄露凭据）
        try:
            from backend.core.database import get_session_local
            from backend.models.loot_redeem_rule import LootRedeemRule
            from backend.models.proxy_node import ProxyNode
            from backend.services.proxy_pool import decrypt_proxy_url, mask_proxy_url

            db = get_session_local()()
            try:
                rule_rows = db.query(LootRedeemRule).order_by(LootRedeemRule.id.asc()).all()
                all_configs["loot_redeem_rules"] = [
                    {
                        "name": str(r.name or ""),
                        "enabled": bool(r.enabled),
                        "category_filter": str(r.category_filter or ""),
                        "source_workflow_id": r.source_workflow_id or None,
                        "value_regex": str(r.value_regex or ""),
                        "target_workflow_id": str(r.target_workflow_id or ""),
                        "account_mode": str(r.account_mode or "same"),
                        "auto_mark_used": bool(r.auto_mark_used),
                    }
                    for r in rule_rows
                ]
                proxy_rows = db.query(ProxyNode).order_by(ProxyNode.id.asc()).all()
                proxy_exports = []
                for p in proxy_rows:
                    dec = decrypt_proxy_url(str(p.url or ""))
                    if include_secrets:
                        proxy_exports.append(
                            {
                                "name": str(p.name or ""),
                                "enabled": bool(p.enabled),
                                "url": dec,
                                "redacted": False,
                            }
                        )
                    else:
                        proxy_exports.append(
                            {
                                "name": str(p.name or ""),
                                "enabled": bool(p.enabled),
                                "url": mask_proxy_url(dec) if dec else "",
                                "redacted": True,
                            }
                        )
                all_configs["proxy_pool"] = proxy_exports
            finally:
                db.close()
        except Exception:
            all_configs["loot_redeem_rules"] = []
            all_configs["proxy_pool"] = []

        return json.dumps(all_configs, ensure_ascii=False, indent=2)

    def import_all_configs(
        self, json_str: str, overwrite: bool = False
    ) -> Dict[str, Any]:
        """
        导入所有配置
        """
        result = {
            "signs_imported": 0,
            "signs_skipped": 0,
            "monitors_imported": 0,
            "monitors_skipped": 0,
            "workflows_imported": 0,
            "workflows_skipped": 0,
            "account_metadata_imported": 0,
            "redeem_rules_imported": 0,
            "proxies_imported": 0,
            "settings_imported": 0,
            "errors": [],
        }

        try:
            data = json.loads(json_str)

            if not isinstance(data, dict):
                result["errors"].append("Invalid config root: expected JSON object")
                return result

            # 导入签到任务
            raw_signs = data.get("signs", {})
            if isinstance(raw_signs, dict):
                for key, config in raw_signs.items():
                    if not isinstance(config, dict):
                        result["errors"].append(f"Invalid sign task entry: {key}")
                        continue
                    raw_task_name = config.get("name") or str(key).split("@")[0]
                    try:
                        task_name = validate_storage_name(str(raw_task_name), field_name="task_name")
                        raw_account = config.get("account_name")
                        account_name = (
                            validate_storage_name(str(raw_account), field_name="account_name")
                            if raw_account
                            else ""
                        )
                    except ValueError as ve:
                        result["errors"].append(f"Skipped unsafe sign task '{key}': {ve}")
                        continue

                    if not overwrite:
                        exists = (
                            (self.signs_dir / account_name / task_name).exists()
                            if account_name
                            else (self.signs_dir / task_name).exists()
                        )
                        if exists:
                            result["signs_skipped"] += 1
                            continue

                    if self.save_sign_config(task_name, config):
                        result["signs_imported"] += 1
                    else:
                        result["errors"].append(f"Failed to import sign task: {task_name}")

            # 导入监控任务
            raw_monitors = data.get("monitors", {})
            if isinstance(raw_monitors, dict):
                for raw_task_name, config in raw_monitors.items():
                    if not isinstance(config, dict):
                        result["errors"].append(f"Invalid monitor task entry: {raw_task_name}")
                        continue
                    try:
                        task_name = validate_storage_name(str(raw_task_name), field_name="task_name")
                    except ValueError as ve:
                        result["errors"].append(f"Skipped unsafe monitor task '{raw_task_name}': {ve}")
                        continue

                    task_dir = self.monitors_dir / task_name
                    config_file = task_dir / "config.json"

                    if not overwrite and config_file.exists():
                        result["monitors_skipped"] += 1
                        continue

                    task_dir.mkdir(parents=True, exist_ok=True)
                    try:
                        atomic_write_json(config_file, config, indent=2)
                        result["monitors_imported"] += 1
                    except OSError:
                        result["errors"].append(
                            f"Failed to import monitor task: {task_name}"
                        )

            # 导入工作流
            raw_workflows = data.get("workflows")
            if isinstance(raw_workflows, list) and raw_workflows:
                try:
                    from backend.services.workflows import get_workflow_service

                    wf_res = get_workflow_service().import_workflows(
                        raw_workflows, overwrite=overwrite
                    )
                    result["workflows_imported"] += int(wf_res.get("imported", 0))
                    result["workflows_skipped"] += int(wf_res.get("skipped", 0))
                    for err in wf_res.get("errors", []):
                        result["errors"].append(str(err))
                except Exception as e:
                    result["errors"].append(f"Failed to import workflows: {redact_sensitive_text(str(e))}")

            # 导入账号非敏感元数据（仅恢复 remark / tags / vars，不触碰 session 或代理凭据）
            raw_acc_meta = data.get("account_metadata")
            if isinstance(raw_acc_meta, dict):
                try:
                    from backend.utils.tg_session import get_account_profile, set_account_profile

                    for raw_acc_name, meta in raw_acc_meta.items():
                        if not isinstance(meta, dict):
                            continue
                        try:
                            acc_name = validate_storage_name(
                                str(raw_acc_name), field_name="account_name"
                            )
                        except ValueError as ve:
                            result["errors"].append(
                                f"Skipped unsafe account_metadata '{raw_acc_name}': {ve}"
                            )
                            continue

                        existing_profile = get_account_profile(acc_name)
                        remark_val = meta.get("remark")
                        tags_val = meta.get("tags")
                        vars_val = meta.get("vars")

                        next_remark = (
                            str(remark_val).strip()
                            if isinstance(remark_val, str)
                            and (overwrite or not str(existing_profile.get("remark") or "").strip())
                            else None
                        )
                        next_tags = (
                            list(tags_val)
                            if isinstance(tags_val, list)
                            and (overwrite or not existing_profile.get("tags"))
                            else None
                        )
                        next_vars = (
                            dict(vars_val)
                            if isinstance(vars_val, dict)
                            and (overwrite or not existing_profile.get("vars"))
                            else None
                        )
                        if next_remark is not None or next_tags is not None or next_vars is not None:
                            set_account_profile(
                                acc_name,
                                remark=next_remark,
                                tags=next_tags,
                                vars=next_vars,
                            )
                            result["account_metadata_imported"] += 1
                except Exception as e:
                    result["errors"].append(f"Failed to import account metadata: {redact_sensitive_text(str(e))}")

            # 导入自动核销规则与代理池节点（跳过脱敏/掩码占位代理）
            raw_redeem_rules = data.get("loot_redeem_rules")
            raw_proxy_pool = data.get("proxy_pool")
            if isinstance(raw_redeem_rules, list) or isinstance(raw_proxy_pool, list):
                try:
                    from backend.core.database import get_session_local
                    from backend.models.loot_redeem_rule import LootRedeemRule
                    from backend.services.loot_redeem import create_redeem_rule
                    from backend.services.proxy_pool import add_proxy_node

                    db = get_session_local()()
                    try:
                        if isinstance(raw_redeem_rules, list):
                            existing_sigs = {
                                (
                                    str(r.name or ""),
                                    str(r.target_workflow_id or ""),
                                    str(r.value_regex or ""),
                                )
                                for r in db.query(LootRedeemRule).all()
                            }
                            for entry in raw_redeem_rules[:200]:
                                if not isinstance(entry, dict):
                                    continue
                                target_wf = str(entry.get("target_workflow_id") or "").strip()
                                if not target_wf:
                                    continue
                                sig = (
                                    str(entry.get("name") or "").strip()[:80],
                                    target_wf[:64],
                                    str(entry.get("value_regex") or "").strip()[:200],
                                )
                                if not overwrite and sig in existing_sigs:
                                    continue
                                try:
                                    create_redeem_rule(
                                        db,
                                        name=sig[0],
                                        enabled=bool(entry.get("enabled", True)),
                                        category_filter=str(entry.get("category_filter") or ""),
                                        source_workflow_id=entry.get("source_workflow_id"),
                                        value_regex=sig[2],
                                        target_workflow_id=sig[1],
                                        account_mode=str(entry.get("account_mode") or "same"),
                                        auto_mark_used=bool(entry.get("auto_mark_used", True)),
                                    )
                                    existing_sigs.add(sig)
                                    result["redeem_rules_imported"] += 1
                                except Exception as re_exc:
                                    result["errors"].append(f"Skipped redeem rule: {redact_sensitive_text(str(re_exc))}")
                        if isinstance(raw_proxy_pool, list):
                            for entry in raw_proxy_pool[:200]:
                                if not isinstance(entry, dict):
                                    continue
                                if bool(entry.get("redacted", False)):
                                    continue
                                raw_url = str(entry.get("url") or "").strip()
                                if not raw_url or "***" in raw_url or is_masked_secret_placeholder(raw_url):
                                    continue
                                try:
                                    add_proxy_node(
                                        db,
                                        url=raw_url,
                                        name=str(entry.get("name") or ""),
                                        enabled=bool(entry.get("enabled", True)),
                                    )
                                    result["proxies_imported"] += 1
                                except Exception as px_exc:
                                    result["errors"].append(f"Skipped proxy node: {redact_sensitive_text(str(px_exc))}")
                    finally:
                        db.close()
                except Exception as e:
                    result["errors"].append(f"Failed to import automation assets: {redact_sensitive_text(str(e))}")

            # 导入设置 (新增)
            settings_data = data.get("settings", {})

            # 导入全局设置（若导入文件为脱敏导出或包含掩码占位符，绝不覆盖现有有效凭据）
            if isinstance(settings_data, dict) and isinstance(settings_data.get("global"), dict):
                try:
                    existing_global = self.get_global_settings() or {}
                    merged_global = dict(settings_data["global"])
                    # Never allow imported backup JSON to hijack local filesystem data_dir
                    merged_global.pop("data_dir", None)
                    for secret_key in _GLOBAL_SECRET_FIELDS:
                        incoming_val = merged_global.get(secret_key)
                        incoming_str = str(incoming_val or "").strip()
                        existing_str = str(existing_global.get(secret_key) or "").strip()
                        if (not incoming_str or is_masked_secret_placeholder(incoming_str)):
                            if existing_str:
                                merged_global[secret_key] = existing_global[secret_key]
                            elif is_masked_secret_placeholder(incoming_str):
                                merged_global[secret_key] = None
                    self.save_global_settings(merged_global)
                    result["settings_imported"] += 1
                except Exception as e:
                    result["errors"].append(f"Failed to import global settings: {redact_sensitive_text(str(e))}")

            # 导入 AI 配置（跳过空密钥或掩码占位符，防止破坏现有已加密密钥）
            if isinstance(settings_data, dict) and isinstance(settings_data.get("ai"), dict):
                try:
                    ai_conf = settings_data["ai"]
                    raw_ai_key = str(ai_conf.get("api_key") or "").strip()
                    existing_ai = self.get_ai_config() or {}
                    if raw_ai_key and not is_masked_secret_placeholder(raw_ai_key):
                        self.save_ai_config(raw_ai_key, ai_conf.get("base_url"), ai_conf.get("model"))
                        result["settings_imported"] += 1
                    elif existing_ai.get("api_key") and (
                        ai_conf.get("base_url") is not None or ai_conf.get("model") is not None
                    ):
                        self.save_ai_config(
                            existing_ai["api_key"],
                            ai_conf.get("base_url", existing_ai.get("base_url")),
                            ai_conf.get("model", existing_ai.get("model")),
                        )
                        result["settings_imported"] += 1
                except Exception as e:
                    result["errors"].append(f"Failed to import AI config: {redact_sensitive_text(str(e))}")

            # 导入 Telegram 配置（拒绝掩码占位符覆盖真实 api_hash）
            if isinstance(settings_data, dict) and isinstance(settings_data.get("telegram"), dict):
                try:
                    tg_conf = settings_data["telegram"]
                    raw_tg_id = str(tg_conf.get("api_id") or "").strip()
                    raw_tg_hash = str(tg_conf.get("api_hash") or "").strip()
                    if (
                        tg_conf.get("is_custom")
                        and raw_tg_id
                        and raw_tg_hash
                        and not is_masked_secret_placeholder(raw_tg_hash)
                    ):
                        self.save_telegram_config(raw_tg_id, raw_tg_hash)
                        result["settings_imported"] += 1
                except Exception as e:
                    result["errors"].append(f"Failed to import Telegram config: {redact_sensitive_text(str(e))}")

            self._invalidate_config_caches()

            # 关键修复：清除 SignTaskService 缓存，否则前端刷新也看不到新任务
            try:
                from backend.services.sign_tasks import get_sign_task_service
                get_sign_task_service()._tasks_cache = None

                # 可选：触发调度同步？
                # 如果导入了新任务，调度器并不知道。
                # 只有 _tasks_cache 清除后，下次调用 list_tasks 才会读文件，但调度器是内存常驻的。
                # 我们应该调用 sync_jobs!

                # 由于 sync_jobs 是 async 的，而这里是同步方法，可能不太好直接调。
                # 但 FastAPI 路由是 async 的，我们可以在路由层调用 sync_jobs。
                # 这里的职责主要是文件操作。清理 cache 是必须的。
                pass
            except Exception as e:
                logger.warning("Failed to clear sign task cache after import: %s", e)

        except (json.JSONDecodeError, KeyError) as e:
            result["errors"].append(f"Invalid JSON format: {str(e)}")

        return result

    # ============ AI 配置 ============

    def _get_ai_config_file(self) -> Path:
        """获取 AI 配置文件路径"""
        return self.workdir / ".openai_config.json"

    def get_ai_config(self) -> Optional[Dict]:
        """
        获取 AI 配置

        Returns:
            配置字典，如果不存在则返回 None
        """
        config_file = self._get_ai_config_file()
        with self._cache_lock:
            sig = self._file_cache_sig(config_file)
            if self._ai_config_cache is not None and self._ai_config_cache[0] == sig:
                cached = self._ai_config_cache[1]
                return dict(cached) if isinstance(cached, dict) else None

            if not config_file.exists():
                self._ai_config_cache = (sig, None)
                return None

            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    return None
                raw_key = data.get("api_key")
                if isinstance(raw_key, str) and raw_key:
                    if is_encrypted_secret(raw_key):
                        decrypted = decrypt_secret(raw_key)
                        data["api_key"] = decrypted or ""
                    else:
                        # Transparently migrate legacy plaintext AI API key to encrypted at-rest storage
                        migrated = dict(data)
                        migrated["api_key"] = encrypt_secret(raw_key)
                        try:
                            atomic_write_json(config_file, migrated, indent=2)
                            chmod_private(config_file)
                        except OSError:
                            pass
                final_sig = self._file_cache_sig(config_file)
                self._ai_config_cache = (final_sig, dict(data))
                return data
            except (json.JSONDecodeError, OSError):
                return None

    def save_ai_config(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ) -> bool:
        """
        保存 AI 配置

        Args:
            api_key: OpenAI API Key
            base_url: API Base URL（可选）
            model: 模型名称（可选）

        Returns:
            是否成功保存
        """
        clean_base_url = str(base_url or "").strip() or None
        if clean_base_url:
            from backend.utils.url_safety import is_safe_outbound_url

            if not is_safe_outbound_url(clean_base_url):
                raise ValueError("AI Base URL 地址不安全或格式无效")

        with self._cache_lock:
            existing = self.get_ai_config() or {}
            normalized_api_key = (api_key or "").strip()
            if not normalized_api_key or is_masked_secret_placeholder(normalized_api_key):
                final_api_key = str(existing.get("api_key") or "").strip()
            else:
                final_api_key = normalized_api_key
            if not final_api_key:
                raise ValueError("API Key 不能为空")

            config = {"api_key": encrypt_secret(final_api_key)}
            config["base_url"] = clean_base_url
            config["model"] = str(model).strip() if model and str(model).strip() else None

            config_file = self._get_ai_config_file()

            try:
                atomic_write_json(config_file, config, indent=2)
                chmod_private(config_file)
                self._ai_config_cache = None
                return True
            except OSError:
                return False

    def delete_ai_config(self) -> bool:
        """
        删除 AI 配置

        Returns:
            是否成功删除
        """
        config_file = self._get_ai_config_file()

        with self._cache_lock:
            if not config_file.exists():
                self._ai_config_cache = None
                return True

            try:
                config_file.unlink()
                self._ai_config_cache = None
                return True
            except OSError:
                return False

    async def test_ai_connection(self) -> Dict:
        """
        测试 AI 连接

        Returns:
            测试结果
        """
        from backend.core.logging_utils import redact_sensitive_text

        config = self.get_ai_config()

        if not config:
            return {"success": False, "message": "未配置 AI API Key"}

        api_key = config.get("api_key")
        base_url = config.get("base_url")
        model = config.get("model", "gpt-4o")

        if not api_key:
            return {"success": False, "message": "API Key 为空"}

        if base_url:
            from backend.utils.url_safety import is_safe_outbound_url_async

            if not await is_safe_outbound_url_async(str(base_url)):
                return {"success": False, "message": "AI Base URL 地址不安全，已拦截连接"}

        client = None
        try:
            from tg_signer.ai_tools import get_openai_client

            client = get_openai_client(
                api_key=api_key,
                base_url=base_url,
                timeout=15.0,
                max_retries=0,
            )
            if client is None:
                return {"success": False, "message": "无法初始化 AI 客户端，请检查 API Key 与地址"}

            # 发送一个简单的测试请求
            response = await client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "Say 'test ok' in 2 words"}],
                max_tokens=16,
            )

            choices = getattr(response, "choices", None) or []
            reply_content = (
                getattr(getattr(choices[0], "message", None), "content", "")
                if choices
                else ""
            )
            return {
                "success": True,
                "message": f"连接成功！模型响应: {reply_content}",
                "model_used": model,
            }
        except Exception as e:
            return {
                "success": False,
                "message": f"连接失败: {redact_sensitive_text(str(e))}",
            }
        finally:
            if client is not None:
                try:
                    await client.close()
                except Exception:
                    pass

    # ============ 全局设置 ============

    def _get_global_settings_file(self) -> Path:
        """获取全局设置文件路径"""
        return self.workdir / ".global_settings.json"

    def get_global_settings(self) -> Dict:
        """
        获取全局设置

        Returns:
            设置字典
        """
        config_file = self._get_global_settings_file()

        with self._cache_lock:
            override_data_dir = load_data_dir_override()
            override_str = str(override_data_dir) if override_data_dir else None
            cache_sig = (*self._file_cache_sig(config_file), override_str)
            if (
                self._global_settings_cache is not None
                and self._global_settings_cache[0] == cache_sig
            ):
                return self._copy_settings_dict(self._global_settings_cache[1])

            default_settings = {
                "sign_interval": None,  # None 表示使用随机 1-120 秒
                "log_retention_days": 7,
                "data_dir": override_str,
                "global_proxy": None,
                "tg_global_concurrency": 1,
                "web_chat_dialog_limit": 25,
                "web_chat_message_limit": 20,
                "web_chat_idle_ttl_seconds": 90,
                "telegram_bot_notify_enabled": False,
                "telegram_bot_login_notify_enabled": False,
                "telegram_bot_task_failure_enabled": True,
                "telegram_bot_token": None,
                "telegram_bot_chat_id": None,
                "telegram_bot_message_thread_id": None,
                "captcha_provider": "",
                "captcha_api_key": None,
                "captcha_proxy": None,
                "captcha_base_url": None,
                "notify_channel": "telegram",
                "notify_channels": [],
                "notify_bark_url": None,
                "notify_webhook_url": None,
                "notify_webhook_preset": "custom",
                "notify_cooldown_minutes": 0,
                "notify_quiet_hours": "",
                "notify_title_prefix": "",
                "control_bot_enabled": False,
                "telegram_login_enabled": False,
                "telegram_login_temp_minutes": 120,
                "preferred_login_method": "password",
                "daily_digest_enabled": False,
                "daily_digest_time": "22:00",
                "account_health_check_enabled": False,
                "account_health_check_time": "07:30",
                "daily_catchup_enabled": False,
                "daily_catchup_time": "21:30",
                "proxy_strict_no_direct": False,
                "proxy_auto_failover": True,
                "proxy_health_check_enabled": False,
                "proxy_health_check_interval_hours": 6,
                "spambot_check_enabled": False,
                "humanize_typing": False,
                "daily_account_action_budget": 0,
                "alpha_radar_enabled": False,
                "alpha_radar_chats": "",
                "alpha_radar_min_score": 5,
                "alpha_radar_push_min_score": 8,
                "warmup_enabled": False,
                "warmup_channels": "@telegram",
                "warmup_interval_hours": 24,
                "warmup_react_enabled": True,
                "account_breaker_threshold": 3,
                "account_breaker_cooldown_hours": 12,
                "loot_auto_redeem_retry_enabled": True,
            }

            if not config_file.exists():
                self._global_settings_cache = (cache_sig, self._copy_settings_dict(default_settings))
                return default_settings

            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    settings = json.load(f)
                if not isinstance(settings, dict):
                    return default_settings
                # Transparently decrypt sensitive global settings and migrate legacy plaintext
                needs_migration = False
                for field in _GLOBAL_SECRET_FIELDS:
                    val = settings.get(field)
                    if isinstance(val, str) and val.strip():
                        if is_encrypted_secret(val):
                            settings[field] = decrypt_secret(val) or ""
                        else:
                            needs_migration = True
                if needs_migration:
                    migrated = dict(settings)
                    for field in _GLOBAL_SECRET_FIELDS:
                        val = migrated.get(field)
                        if isinstance(val, str) and val.strip():
                            migrated[field] = encrypt_secret(val)
                    try:
                        atomic_write_json(config_file, migrated, indent=2)
                        chmod_private(config_file)
                    except OSError:
                        pass
                # 合并默认设置
                for key, value in default_settings.items():
                    if key not in settings:
                        settings[key] = value
                final_sig = (*self._file_cache_sig(config_file), override_str)
                self._global_settings_cache = (final_sig, self._copy_settings_dict(settings))
                return settings
            except (json.JSONDecodeError, OSError):
                return default_settings

    def save_global_settings(self, settings: Dict) -> bool:
        """
        保存全局设置

        Args:
            settings: 设置字典

        Returns:
            是否成功保存
        """
        if not isinstance(settings, dict):
            raise ValueError("settings must be a dictionary")

        config_file = self._get_global_settings_file()
        with self._cache_lock:
            existing = dict(self.get_global_settings())
            merged = dict(existing)
            for key, val in settings.items():
                if key in _GLOBAL_SECRET_FIELDS and is_masked_secret_placeholder(val):
                    # Preserve existing real secret rather than overwriting with masked placeholder
                    if str(existing.get(key) or "").strip():
                        merged[key] = existing[key]
                    else:
                        merged[key] = None
                else:
                    merged[key] = val

            data_dir_value = merged.get("data_dir")
            if isinstance(data_dir_value, str):
                data_dir_value = data_dir_value.strip()
            if data_dir_value:
                if "\x00" in str(data_dir_value):
                    raise ValueError("数据路径包含非法字符")
                resolved = Path(str(data_dir_value)).expanduser()
                resolved.mkdir(parents=True, exist_ok=True)
                if not is_writable_dir(resolved):
                    raise ValueError(f"数据路径不可写: {resolved}")
                save_data_dir_override(resolved)
                merged["data_dir"] = str(resolved)
            elif data_dir_value is None or data_dir_value == "":
                clear_data_dir_override()
                merged["data_dir"] = None

            # Defense-in-depth SSRF validation for outbound URLs even on direct service / import calls
            from backend.utils.url_safety import is_safe_outbound_url

            for url_field, label in (
                ("notify_bark_url", "Bark 推送地址"),
                ("notify_webhook_url", "Webhook 推送地址"),
                ("captcha_base_url", "打码平台地址"),
            ):
                if url_field in settings:
                    raw_u = str(merged.get(url_field) or "").strip()
                    if raw_u and not is_masked_secret_placeholder(raw_u):
                        if not is_safe_outbound_url(raw_u, resolve_dns=False):
                            raise ValueError(f"{label}不安全或格式无效")

            to_persist = dict(merged)
            for field in _GLOBAL_SECRET_FIELDS:
                val = to_persist.get(field)
                if isinstance(val, str) and val.strip():
                    to_persist[field] = encrypt_secret(val.strip())

            try:
                atomic_write_json(config_file, to_persist, indent=2)
                chmod_private(config_file)
                self._global_settings_cache = None
            except OSError:
                return False

        # Apply concurrency change at runtime
        concurrency_val = merged.get("tg_global_concurrency")
        if concurrency_val is not None:
            try:
                from backend.utils.tg_session import update_global_semaphore
                update_global_semaphore(int(concurrency_val))
            except Exception:
                pass

        # Apply Web Chat idle TTL change at runtime
        idle_ttl_val = merged.get("web_chat_idle_ttl_seconds")
        if idle_ttl_val is not None:
            try:
                from backend.services.web_chat import get_web_chat_service
                get_web_chat_service().set_idle_ttl(int(idle_ttl_val))
            except Exception:
                pass

        return True

    # ============ Telegram API 配置 ============

    # 默认的 Telegram API 凭证
    DEFAULT_TG_API_ID = "611335"
    DEFAULT_TG_API_HASH = "d524b414d21f4d37f08684c1df41ac9c"

    def _get_telegram_config_file(self) -> Path:
        """获取 Telegram API 配置文件路径"""
        return self.workdir / ".telegram_api.json"

    def get_telegram_config(self) -> Dict:
        """
        获取 Telegram API 配置

        Returns:
            配置字典，包含 api_id, api_hash, is_custom (是否为自定义配置)
        """
        config_file = self._get_telegram_config_file()
        # 默认配置
        default_config = {
            "api_id": self.DEFAULT_TG_API_ID,
            "api_hash": self.DEFAULT_TG_API_HASH,
            "is_custom": False,
        }

        with self._cache_lock:
            sig = self._file_cache_sig(config_file)
            if (
                self._telegram_config_cache is not None
                and self._telegram_config_cache[0] == sig
            ):
                return dict(self._telegram_config_cache[1])

            if not config_file.exists():
                self._telegram_config_cache = (sig, dict(default_config))
                return default_config

            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
                if not isinstance(config, dict):
                    return default_config
                raw_hash = config.get("api_hash")
                if isinstance(raw_hash, str) and raw_hash:
                    if is_encrypted_secret(raw_hash):
                        config["api_hash"] = decrypt_secret(raw_hash) or ""
                    else:
                        migrated = dict(config)
                        migrated["api_hash"] = encrypt_secret(raw_hash)
                        try:
                            atomic_write_json(config_file, migrated, indent=2)
                            chmod_private(config_file)
                        except OSError:
                            pass
                # 如果有自定义配置，标记为自定义
                if config.get("api_id") and config.get("api_hash"):
                    config["is_custom"] = True
                    final_sig = self._file_cache_sig(config_file)
                    self._telegram_config_cache = (final_sig, dict(config))
                    return config
                return default_config
            except (json.JSONDecodeError, OSError):
                return default_config

    def save_telegram_config(self, api_id: str, api_hash: str) -> bool:
        """
        保存 Telegram API 配置

        Args:
            api_id: Telegram API ID
            api_hash: Telegram API Hash

        Returns:
            是否成功保存
        """
        clean_id = str(api_id or "").strip()
        if not clean_id or not clean_id.isdigit() or int(clean_id) <= 0:
            raise ValueError("Telegram API ID 必须为正整数")

        with self._cache_lock:
            raw_hash = str(api_hash or "").strip()
            if not raw_hash or is_masked_secret_placeholder(raw_hash):
                existing = self.get_telegram_config()
                if existing.get("is_custom") and existing.get("api_hash"):
                    final_hash = str(existing["api_hash"]).strip()
                else:
                    raise ValueError("Telegram API Hash 不能为空或掩码占位符")
            else:
                final_hash = raw_hash

            config = {
                "api_id": clean_id,
                "api_hash": encrypt_secret(final_hash),
            }

            config_file = self._get_telegram_config_file()

            try:
                atomic_write_json(config_file, config, indent=2)
                chmod_private(config_file)
                self._telegram_config_cache = None
                return True
            except OSError:
                return False

    def reset_telegram_config(self) -> bool:
        """
        重置 Telegram API 配置（恢复默认）

        Returns:
            是否成功重置
        """
        config_file = self._get_telegram_config_file()

        with self._cache_lock:
            if not config_file.exists():
                self._telegram_config_cache = None
                return True

            try:
                config_file.unlink()
                self._telegram_config_cache = None
                return True
            except OSError:
                return False

    # ============ 配置快照与一键回滚 ============

    MAX_SNAPSHOTS = 10
    _SNAPSHOT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")

    def _get_backups_dir(self) -> Path:
        backups_dir = self.workdir / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        return backups_dir

    def _validate_snapshot_id(self, snapshot_id: str) -> str:
        sid = str(snapshot_id or "").strip()
        if not self._SNAPSHOT_ID_RE.match(sid):
            raise ValueError("INVALID_SNAPSHOT_ID")
        return sid

    def _snapshot_file(self, snapshot_id: str) -> Path:
        sid = self._validate_snapshot_id(snapshot_id)
        backups_dir = self._get_backups_dir().resolve()
        target = (backups_dir / f"{sid}.json").resolve()
        if target.parent != backups_dir:
            raise ValueError("INVALID_SNAPSHOT_ID")
        return target

    def list_config_snapshots(self) -> List[Dict[str, Any]]:
        """列出本地配置快照（按时间倒序）"""
        backups_dir = self._get_backups_dir()
        items: List[Dict[str, Any]] = []
        for path in backups_dir.glob("*.json"):
            if not path.is_file():
                continue
            try:
                stat = path.stat()
                with open(path, "r", encoding="utf-8") as f:
                    envelope = json.load(f)
                if not isinstance(envelope, dict):
                    continue
                sid = str(envelope.get("id") or path.stem)
                if not self._SNAPSHOT_ID_RE.match(sid):
                    continue
                items.append(
                    {
                        "id": sid,
                        "label": str(envelope.get("label") or "").strip(),
                        "created_at": str(
                            envelope.get("created_at")
                            or datetime.fromtimestamp(stat.st_mtime).isoformat()
                        ),
                        "size_bytes": int(stat.st_size),
                        "workflows_count": int(envelope.get("workflows_count") or 0),
                        "sign_tasks_count": int(envelope.get("sign_tasks_count") or 0),
                        "monitor_tasks_count": int(envelope.get("monitor_tasks_count") or 0),
                    }
                )
            except (OSError, json.JSONDecodeError, ValueError):
                continue

        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items

    def create_config_snapshot(self, label: str = "") -> Dict[str, Any]:
        """创建配置快照并自动滚动清理超出上限的旧快照"""
        now = datetime.now()
        snapshot_id = f"snap_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        clean_label = str(label or "").strip()[:80]

        raw_export = self.export_all_configs(include_secrets=True)
        payload = json.loads(raw_export)
        workflows_count = len(payload.get("workflows") or []) if isinstance(payload.get("workflows"), list) else 0
        sign_tasks_count = len(payload.get("signs") or {}) if isinstance(payload.get("signs"), dict) else 0
        monitor_tasks_count = len(payload.get("monitors") or {}) if isinstance(payload.get("monitors"), dict) else 0

        envelope = {
            "id": snapshot_id,
            "label": clean_label,
            "created_at": now.isoformat(),
            "workflows_count": workflows_count,
            "sign_tasks_count": sign_tasks_count,
            "monitor_tasks_count": monitor_tasks_count,
            "payload_enc": encrypt_secret(raw_export, purpose="tg-snapshot-at-rest"),
        }
        target = self._snapshot_file(snapshot_id)
        atomic_write_json(target, envelope, indent=2)
        chmod_private(target)
        size_bytes = target.stat().st_size if target.exists() else 0

        # Prune oldest snapshots beyond MAX_SNAPSHOTS
        all_snaps = self.list_config_snapshots()
        if len(all_snaps) > self.MAX_SNAPSHOTS:
            for old in all_snaps[self.MAX_SNAPSHOTS :]:
                try:
                    old_path = self._snapshot_file(old["id"])
                    if old_path.exists():
                        old_path.unlink()
                except Exception:
                    pass

        return {
            "id": snapshot_id,
            "label": clean_label,
            "created_at": envelope["created_at"],
            "size_bytes": int(size_bytes),
            "workflows_count": workflows_count,
            "sign_tasks_count": sign_tasks_count,
            "monitor_tasks_count": monitor_tasks_count,
        }

    def restore_config_snapshot(self, snapshot_id: str) -> Dict[str, Any]:
        """从指定快照恢复全部配置（覆写模式）"""
        target = self._snapshot_file(snapshot_id)
        if not target.exists():
            raise FileNotFoundError("SNAPSHOT_NOT_FOUND")
        with open(target, "r", encoding="utf-8") as f:
            envelope = json.load(f)
        if not isinstance(envelope, dict):
            raise ValueError("INVALID_SNAPSHOT_PAYLOAD")
        payload_enc = envelope.get("payload_enc")
        if isinstance(payload_enc, str) and payload_enc:
            raw_json = decrypt_secret(payload_enc, purpose="tg-snapshot-at-rest")
            if not raw_json:
                raise ValueError("INVALID_SNAPSHOT_PAYLOAD")
            return self.import_all_configs(raw_json, overwrite=True)
        payload = envelope.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("INVALID_SNAPSHOT_PAYLOAD")
        raw_json = json.dumps(payload, ensure_ascii=False)
        return self.import_all_configs(raw_json, overwrite=True)

    def delete_config_snapshot(self, snapshot_id: str) -> bool:
        """删除指定配置快照"""
        target = self._snapshot_file(snapshot_id)
        if not target.exists():
            return False
        target.unlink()
        return True

    def _global_vars_path(self) -> Path:
        return Path(get_settings().resolve_base_dir()) / "global_vars.json"

    def get_global_vars(self) -> Dict[str, str]:
        """Load and decrypt global shared variables ({global.<key>}) with stat-based caching."""
        path = self._global_vars_path()
        if not path.exists():
            return {}
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        cached = getattr(self, "_global_vars_cache", None)
        if sig is not None and cached is not None and cached[0] == sig:
            return dict(cached[1])
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        src = raw.get("vars") if isinstance(raw.get("vars"), dict) else raw
        out: Dict[str, str] = {}
        for k, v in src.items():
            key = str(k or "").strip()
            if not re.match(r"^[a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_\u4e00-\u9fff]{0,31}$", key):
                continue
            val_str = str(v if v is not None else "")
            if is_encrypted_secret(val_str):
                out[key] = decrypt_secret(val_str, purpose="tg-global-vars") or ""
            else:
                out[key] = val_str
        if sig is not None:
            self._global_vars_cache = (sig, dict(out))
        return out

    def save_global_vars(self, vars_map: Dict[str, Any]) -> Dict[str, str]:
        """Validate, encrypt, and atomically persist global shared variables."""
        if len(vars_map or {}) > 100:
            raise ValueError("全局变量最多支持 100 项")
        cleaned: Dict[str, str] = {}
        encrypted: Dict[str, str] = {}
        for raw_k, raw_v in (vars_map or {}).items():
            key = str(raw_k or "").strip()
            if not key:
                continue
            if not re.match(r"^[a-zA-Z_\u4e00-\u9fff][a-zA-Z0-9_\u4e00-\u9fff]{0,31}$", key):
                raise ValueError(f"变量名「{key}」仅支持中文、字母、数字与下划线（不超过 32 字）")
            val = str(raw_v if raw_v is not None else "").strip()[:1000]
            cleaned[key] = val
            encrypted[key] = encrypt_secret(val, purpose="tg-global-vars") if val else ""
        path = self._global_vars_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"vars": encrypted})
        chmod_private(path)
        self._global_vars_cache = None
        return cleaned


# 创建全局实例
_config_service: Optional[ConfigService] = None
_config_service_lock = threading.Lock()


def get_config_service() -> ConfigService:
    global _config_service
    if _config_service is None:
        with _config_service_lock:
            if _config_service is None:
                _config_service = ConfigService()
    return _config_service
