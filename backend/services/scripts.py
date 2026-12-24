"""Local script runner, directory browser/editor, and Fernet-encrypted env store.

Designed to run trusted self-authored automation scripts (Python / Node.js / Shell)
while preserving directory layout (shared helper modules & state directories),
enforcing path sandboxing within `scripts_dir`, stripping sensitive TG-SignPulse
host environment variables, and encrypting user script env vars at rest.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Callable, Dict, List, Optional

from backend.core.config import get_settings
from backend.core.logging_utils import redact_sensitive_text
from backend.services.config import is_masked_secret_placeholder
from backend.utils.secret_box import decrypt_secret, encrypt_secret
from tg_signer.utils import atomic_write_json

logger = logging.getLogger("backend.scripts")

_ENV_STORE_LOCK = Lock()
_SCRIPT_CONFIG_LOCK = Lock()

SUPPORTED_SCRIPT_EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".sh"}
EDITABLE_EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".sh", ".json", ".txt", ".yaml", ".yml", ".ini", ".env"}
_SKIP_DIR_NAMES = {"__pycache__", ".git", ".svn", ".venv", "venv", "node_modules", ".mypy_cache", ".pytest_cache"}
_MAX_SCRIPT_FILE_BYTES = 512 * 1024  # 512 KB
_MAX_OUTPUT_CHARS = 180_000
_MAX_OUTPUT_LINES = 2000

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")

# Safe minimal OS environment keys passed through to child script processes.
# Sensitive TG-SignPulse secrets (JWT_SECRET, APP_ENCRYPTION_KEY, API_HASH,
# TELEGRAM_BOT_TOKEN, OPENAI_API_KEY, DATABASE_URL, etc.) are intentionally excluded.
_SAFE_HOST_ENV_KEYS = {
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "PLAYWRIGHT_BROWSERS_PATH",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
}

_SENSITIVE_ENV_MARKERS = (
    "JWT_SECRET",
    "APP_ENCRYPTION_KEY",
    "ENCRYPTION_KEY",
    "TG_SESSION",
    "SESSION_STRING",
    "DATABASE_URL",
    "ADMIN_PASSWORD",
    "APP_SECRET",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _script_config_path() -> Path:
    return get_settings().resolve_workdir() / "scripts_config.json"


def _env_store_path() -> Path:
    return get_settings().resolve_workdir() / "script_envs.json"


def _default_scripts_dir() -> Path:
    env_override = str(os.getenv("TG_SCRIPTS_DIR") or "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    return (get_settings().resolve_base_dir() / "scripts").resolve()


def get_scripts_config() -> Dict[str, Any]:
    """Return configured scripts root directory and runtime capabilities."""
    custom_dir = ""
    with _SCRIPT_CONFIG_LOCK:
        cfg_path = _script_config_path()
        if cfg_path.exists():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    custom_dir = str(raw.get("scripts_dir") or "").strip()
            except Exception:
                custom_dir = ""

    if custom_dir:
        root = Path(custom_dir).expanduser().resolve()
    else:
        root = _default_scripts_dir()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    node_bin = shutil.which("node")
    sh_bin = shutil.which("bash") or shutil.which("sh")
    return {
        "scripts_dir": str(root),
        "custom_scripts_dir": custom_dir,
        "exists": root.exists() and root.is_dir(),
        "python_executable": sys.executable,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "node_available": bool(node_bin),
        "shell_available": bool(sh_bin),
    }


def save_scripts_config(*, scripts_dir: Optional[str] = None) -> Dict[str, Any]:
    """Update scripts root directory (empty string resets to default /data/scripts)."""
    clean = str(scripts_dir or "").strip()
    if clean:
        candidate = Path(clean).expanduser().resolve()
        if not candidate.exists():
            try:
                candidate.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"脚本目录无法创建或访问: {exc}") from exc
        if not candidate.is_dir():
            raise ValueError("指定路径不是有效目录")
        clean = str(candidate)

    with _SCRIPT_CONFIG_LOCK:
        cfg_path = _script_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            cfg_path,
            {"scripts_dir": clean, "updated_at": _utc_now_iso()},
            indent=2,
        )
    return get_scripts_config()


def get_scripts_root() -> Path:
    cfg = get_scripts_config()
    return Path(cfg["scripts_dir"]).resolve()


def resolve_script_path(rel_path: str, *, must_exist: bool = True) -> Path:
    """Resolve a relative script path strictly within scripts_dir (blocks traversal/symlinks)."""
    raw = str(rel_path or "").strip().replace("\\", "/")
    if not raw:
        raise ValueError("脚本路径不能为空")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("请填写相对于脚本根目录的路径，不允许绝对路径")
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError("脚本路径包含非法目录跳转")

    root = get_scripts_root()
    target = (root / Path(*parts)).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("安全拦截：脚本路径超出脚本根目录范围") from exc

    if must_exist:
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"脚本文件不存在: {raw}")
    return target


def list_script_files(*, include_non_runnable: bool = False) -> List[Dict[str, Any]]:
    """Recursively list files inside scripts_dir."""
    root = get_scripts_root()
    if not root.exists() or not root.is_dir():
        return []

    allowed_exts = EDITABLE_EXTENSIONS if include_non_runnable else SUPPORTED_SCRIPT_EXTENSIONS
    items: List[Dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith(".")
        )
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            fpath = Path(dirpath) / fname
            ext = fpath.suffix.lower()
            if ext not in allowed_exts:
                continue
            try:
                resolved = fpath.resolve()
                rel = resolved.relative_to(root).as_posix()
                st = resolved.stat()
            except (ValueError, OSError):
                continue
            folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
            items.append(
                {
                    "path": rel,
                    "name": fname,
                    "folder": folder,
                    "extension": ext,
                    "runnable": ext in SUPPORTED_SCRIPT_EXTENSIONS,
                    "size_bytes": int(st.st_size),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
    items.sort(key=lambda x: (x["folder"], x["name"]))
    return items


def read_script_file(rel_path: str) -> Dict[str, Any]:
    target = resolve_script_path(rel_path, must_exist=True)
    ext = target.suffix.lower()
    if ext not in EDITABLE_EXTENSIONS:
        raise ValueError(f"不支持在线读取的文件类型: {ext}")
    st = target.stat()
    if st.st_size > _MAX_SCRIPT_FILE_BYTES:
        raise ValueError(f"文件超过 {_MAX_SCRIPT_FILE_BYTES // 1024}KB 限制，不支持在线编辑")
    content = target.read_text(encoding="utf-8", errors="replace")
    root = get_scripts_root()
    return {
        "path": target.relative_to(root).as_posix(),
        "name": target.name,
        "extension": ext,
        "runnable": ext in SUPPORTED_SCRIPT_EXTENSIONS,
        "size_bytes": int(st.st_size),
        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "content": content,
    }


def save_script_file(rel_path: str, content: str) -> Dict[str, Any]:
    target = resolve_script_path(rel_path, must_exist=False)
    ext = target.suffix.lower()
    if ext not in EDITABLE_EXTENSIONS:
        raise ValueError(f"不支持保存的文件类型: {ext or '(无扩展名)'}")
    encoded = str(content if content is not None else "").encode("utf-8")
    if len(encoded) > _MAX_SCRIPT_FILE_BYTES:
        raise ValueError(f"脚本内容超过 {_MAX_SCRIPT_FILE_BYTES // 1024}KB 大小上限")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(f"{target.suffix}.tmp.{os.getpid()}")
    tmp.write_bytes(encoded)
    os.replace(tmp, target)
    return read_script_file(rel_path)


def delete_script_file(rel_path: str) -> bool:
    target = resolve_script_path(rel_path, must_exist=True)
    target.unlink()
    return True


# ==================== Encrypted Script Environment Variable Store ====================


def _load_env_store_unlocked() -> Dict[str, Any]:
    path = _env_store_path()
    if not path.exists():
        return {"items": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return raw
    except Exception:
        pass
    return {"items": []}


def _save_env_store_unlocked(data: Dict[str, Any]) -> None:
    path = _env_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, data, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _mask_single_secret(plain: str) -> str:
    s = str(plain or "")
    if not s:
        return ""
    if len(s) <= 6:
        return "****"
    return f"{s[:3]}****{s[-2:]}"


def _mask_env_value(plain: str) -> str:
    if not plain:
        return ""
    lines = plain.splitlines()
    if len(lines) > 1:
        first = _mask_single_secret(lines[0])
        return f"{first} (+{len(lines) - 1} 行)"
    return _mask_single_secret(plain)


def _serialize_env_item(item: Dict[str, Any], *, reveal: bool = False) -> Dict[str, Any]:
    enc_val = str(item.get("value_encrypted") or "")
    plain = decrypt_secret(enc_val) if enc_val else ""
    line_count = len([ln for ln in plain.splitlines() if ln.strip()]) if plain else 0
    out: Dict[str, Any] = {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "remark": str(item.get("remark") or ""),
        "enabled": bool(item.get("enabled", True)),
        "value_masked": _mask_env_value(plain),
        "line_count": line_count,
        "has_value": bool(plain),
        "updated_at": str(item.get("updated_at") or ""),
    }
    if reveal:
        out["value"] = plain
    return out


def list_script_envs(*, reveal: bool = False) -> List[Dict[str, Any]]:
    with _ENV_STORE_LOCK:
        store = _load_env_store_unlocked()
        items = list(store.get("items") or [])
    items.sort(key=lambda x: str(x.get("name") or "").lower())
    return [_serialize_env_item(it, reveal=reveal) for it in items]


def upsert_script_env(
    *,
    name: str,
    value: Optional[str] = None,
    remark: str = "",
    enabled: bool = True,
    env_id: Optional[str] = None,
) -> Dict[str, Any]:
    clean_name = str(name or "").strip()
    if not _ENV_NAME_RE.match(clean_name):
        raise ValueError("环境变量名仅支持字母、数字和下划线，且不能以数字开头")
    upper_name = clean_name.upper()
    if any(marker in upper_name for marker in _SENSITIVE_ENV_MARKERS):
        raise ValueError(f"安全限制：不允许覆盖系统保留变量名 {clean_name}")

    now_iso = _utc_now_iso()
    with _ENV_STORE_LOCK:
        store = _load_env_store_unlocked()
        items: List[Dict[str, Any]] = list(store.get("items") or [])
        target: Optional[Dict[str, Any]] = None
        if env_id:
            for it in items:
                if str(it.get("id") or "") == env_id:
                    target = it
                    break
            if target is None:
                raise KeyError(f"环境变量不存在: {env_id}")
        else:
            for it in items:
                if str(it.get("name") or "") == clean_name:
                    target = it
                    break

        # Prevent duplicate names when renaming an existing entry
        for it in items:
            if it is not target and str(it.get("name") or "") == clean_name:
                raise ValueError(f"环境变量名已存在: {clean_name}")

        if target is None:
            if value is None or not str(value):
                raise ValueError("新建环境变量时必须填写变量值")
            target = {
                "id": uuid.uuid4().hex[:12],
                "name": clean_name,
                "value_encrypted": encrypt_secret(str(value)),
                "remark": str(remark or "").strip()[:200],
                "enabled": bool(enabled),
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            items.append(target)
        else:
            target["name"] = clean_name
            target["remark"] = str(remark or "").strip()[:200]
            target["enabled"] = bool(enabled)
            if value is not None:
                raw_val = str(value)
                if raw_val and not is_masked_secret_placeholder(raw_val):
                    target["value_encrypted"] = encrypt_secret(raw_val)
            target["updated_at"] = now_iso

        store["items"] = items
        _save_env_store_unlocked(store)
        return _serialize_env_item(target, reveal=False)


def delete_script_env(env_id: str) -> bool:
    with _ENV_STORE_LOCK:
        store = _load_env_store_unlocked()
        items = list(store.get("items") or [])
        kept = [it for it in items if str(it.get("id") or "") != env_id]
        if len(kept) == len(items):
            return False
        store["items"] = kept
        _save_env_store_unlocked(store)
        return True


def batch_import_script_envs(raw_text: str, *, overwrite: bool = True) -> Dict[str, Any]:
    """Import KEY=VALUE lines (supports export prefix and quoted values)."""
    imported = 0
    skipped = 0
    errors: List[str] = []
    existing_names = {it["name"] for it in list_script_envs(reveal=False)}

    for idx, raw_line in enumerate(str(raw_text or "").splitlines()[:300], start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            errors.append(f"第 {idx} 行缺少 '='")
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1].replace("\\n", "\n")
        if not overwrite and k in existing_names:
            skipped += 1
            continue
        try:
            upsert_script_env(name=k, value=v, enabled=True)
            existing_names.add(k)
            imported += 1
        except ValueError as exc:
            errors.append(f"第 {idx} 行 ({k}): {exc}")

    return {"imported": imported, "skipped": skipped, "errors": errors[:20]}


def get_decrypted_script_env_map() -> Dict[str, str]:
    """Return {NAME: plaintext_value} for all enabled script env vars."""
    out: Dict[str, str] = {}
    with _ENV_STORE_LOCK:
        store = _load_env_store_unlocked()
        items = list(store.get("items") or [])
    for it in items:
        if not bool(it.get("enabled", True)):
            continue
        name = str(it.get("name") or "").strip()
        enc = str(it.get("value_encrypted") or "")
        if name and enc:
            out[name] = decrypt_secret(enc)
    return out


def parse_extra_env_text(raw_text: str) -> Dict[str, str]:
    """Parse multiline KEY=VALUE text for per-step/per-run env overrides."""
    parsed: Dict[str, str] = {}
    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if not _ENV_NAME_RE.match(k):
            continue
        if any(marker in k.upper() for marker in _SENSITIVE_ENV_MARKERS):
            continue
        parsed[k] = v.strip()
    return parsed


# ==================== Safe Subprocess Script Execution ====================


def _resolve_interpreter_cmd(script_path: Path) -> List[str]:
    ext = script_path.suffix.lower()
    if ext == ".py":
        return [sys.executable, "-u", str(script_path)]
    if ext in (".js", ".mjs", ".cjs"):
        node_bin = shutil.which("node")
        if not node_bin:
            raise RuntimeError("当前运行环境未安装 Node.js，无法执行 .js 脚本（请使用 :browser 镜像或安装 node）")
        return [node_bin, str(script_path)]
    if ext == ".sh":
        sh_bin = shutil.which("bash") or shutil.which("sh")
        if not sh_bin:
            raise RuntimeError("当前运行环境未找到 bash/sh，无法执行 .sh 脚本")
        return [sh_bin, str(script_path)]
    raise ValueError(f"不支持执行的脚本扩展名: {ext}")


def _build_secret_redaction_pairs(env_map: Dict[str, str]) -> List[tuple[str, str]]:
    """Build (plaintext_line, placeholder) pairs sorted longest-first for output redaction."""
    pairs: List[tuple[str, str]] = []
    seen: set[str] = set()
    for name, val in (env_map or {}).items():
        if not val:
            continue
        for raw_ln in str(val).splitlines():
            token = raw_ln.strip()
            if len(token) < 8 or token in seen:
                continue
            seen.add(token)
            pairs.append((token, f"[REDACTED_ENV:{name}]"))
            # Also redact individual whitespace-separated credential tokens >= 10 chars
            for part in token.split():
                p = part.strip()
                if len(p) >= 10 and p not in seen and not p.startswith(("http://", "https://")):
                    seen.add(p)
                    pairs.append((p, f"[REDACTED_ENV:{name}]"))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def redact_script_output(text: str, secret_pairs: List[tuple[str, str]]) -> str:
    out = str(text or "")
    if not out:
        return ""
    for secret_val, replacement in secret_pairs:
        if secret_val in out:
            out = out.replace(secret_val, replacement)
    return redact_sensitive_text(out)


def _discover_chromium_binary() -> Optional[str]:
    for cand in ("chromium", "google-chrome", "google-chrome-stable"):
        found = shutil.which(cand)
        if found:
            return found
    pw_root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "/opt/pw-browsers")
    if pw_root.exists() and pw_root.is_dir():
        for name in ("chrome", "headless_shell"):
            for p in sorted(pw_root.glob(f"chromium-*/**/{name}")):
                if p.is_file():
                    return str(p)
    return None


def _build_child_env(
    extra_env: Optional[Dict[str, str]] = None,
    *,
    decrypted_envs: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    env: Dict[str, str] = {}
    for k in _SAFE_HOST_ENV_KEYS:
        val = os.environ.get(k)
        if val is not None:
            env[k] = val
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["TG_SIGNPULSE_SCRIPT"] = "1"
    chrome_bin = _discover_chromium_binary()
    if chrome_bin:
        env.setdefault("CHROME_PATH", chrome_bin)
        env.setdefault("CHROMIUM_PATH", chrome_bin)

    # Inject encrypted user script envs
    env.update(decrypted_envs if decrypted_envs is not None else get_decrypted_script_env_map())

    # Inject per-step / per-run overrides (filtering sensitive system names)
    if extra_env:
        for k, v in extra_env.items():
            ck = str(k or "").strip()
            if not _ENV_NAME_RE.match(ck):
                continue
            if any(marker in ck.upper() for marker in _SENSITIVE_ENV_MARKERS):
                continue
            env[ck] = str(v if v is not None else "")
    return env


def _terminate_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Force-terminate the child process and any spawned descendant processes (e.g. Chromium)."""
    pid = getattr(proc, "pid", None)
    if pid is None or proc.returncode is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            return
        except Exception:
            pass
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


async def run_script_subprocess(
    rel_path: str,
    *,
    timeout_seconds: float = 180.0,
    extra_env: Optional[Dict[str, str]] = None,
    on_output: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Run a script file inside scripts_dir as an isolated subprocess with bounded output, redaction & tree kill."""
    target = resolve_script_path(rel_path, must_exist=True)
    cmd = _resolve_interpreter_cmd(target)
    safe_timeout = max(5.0, min(float(timeout_seconds or 180.0), 1800.0))
    decrypted_envs = get_decrypted_script_env_map()
    secret_pairs = _build_secret_redaction_pairs(decrypted_envs)
    child_env = _build_child_env(extra_env, decrypted_envs=decrypted_envs)

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(target.parent),
        "env": child_env,
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    started_mono = time.monotonic()
    proc = await asyncio.create_subprocess_exec(*cmd, **popen_kwargs)

    lines: List[str] = []
    total_chars = 0
    truncated = False
    timed_out = False

    async def _pump_stdout() -> None:
        nonlocal total_chars, truncated
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            text = redact_script_output(
                raw_line.decode("utf-8", errors="replace").rstrip("\r\n"),
                secret_pairs,
            )
            if on_output is not None and text:
                try:
                    on_output(text[:500])
                except Exception:
                    pass
            if len(lines) < _MAX_OUTPUT_LINES and total_chars < _MAX_OUTPUT_CHARS:
                lines.append(text)
                total_chars += len(text) + 1
            else:
                truncated = True

    try:
        await asyncio.wait_for(
            asyncio.gather(_pump_stdout(), proc.wait()),
            timeout=safe_timeout,
        )
    except asyncio.TimeoutError:
        timed_out = True
        _terminate_process_tree(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except Exception:
            pass
    except asyncio.CancelledError:
        _terminate_process_tree(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except Exception:
            pass
        raise

    duration_ms = int((time.monotonic() - started_mono) * 1000)
    exit_code = int(proc.returncode) if proc.returncode is not None else -1
    output_text = "\n".join(lines)
    if truncated:
        output_text += "\n... [输出超出上限，已截断]"

    ok = (not timed_out) and exit_code == 0
    err_msg = ""
    if timed_out:
        err_msg = f"脚本执行超时（超过 {safe_timeout:g} 秒），已强制终止进程树"
    elif exit_code != 0:
        tail = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
        err_msg = f"脚本退出码 {exit_code}" + (f": {tail[:180]}" if tail else "")

    return {
        "ok": ok,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "output": output_text,
        "truncated": truncated,
        "error": err_msg,
        "interpreter": Path(cmd[0]).name,
        "path": target.relative_to(get_scripts_root()).as_posix(),
    }


# ==================== Async Background Test-Run Manager (No 504 Proxy Timeout) ====================

_MAX_TRACKED_RUNS = 30
_ACTIVE_SCRIPT_RUNS: Dict[str, Dict[str, Any]] = {}
_ACTIVE_SCRIPT_TASKS: Dict[str, asyncio.Task] = {}


def _prune_old_script_runs() -> None:
    if len(_ACTIVE_SCRIPT_RUNS) <= _MAX_TRACKED_RUNS:
        return
    finished = [
        (rid, st.get("started_at") or "")
        for rid, st in _ACTIVE_SCRIPT_RUNS.items()
        if st.get("status") != "running"
    ]
    finished.sort(key=lambda x: x[1])
    for rid, _ in finished[: max(0, len(_ACTIVE_SCRIPT_RUNS) - _MAX_TRACKED_RUNS)]:
        _ACTIVE_SCRIPT_RUNS.pop(rid, None)
        _ACTIVE_SCRIPT_TASKS.pop(rid, None)


def start_script_run(
    rel_path: str,
    *,
    timeout_seconds: float = 180.0,
    extra_env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Start an asynchronous script test run so reverse proxies never 504 and users can stop mid-run."""
    target = resolve_script_path(rel_path, must_exist=True)
    # Validate interpreter availability upfront before spawning
    cmd = _resolve_interpreter_cmd(target)
    run_id = uuid.uuid4().hex[:12]
    norm_path = target.relative_to(get_scripts_root()).as_posix()
    state: Dict[str, Any] = {
        "run_id": run_id,
        "path": norm_path,
        "status": "running",
        "ok": None,
        "exit_code": None,
        "timed_out": False,
        "duration_ms": 0,
        "interpreter": Path(cmd[0]).name,
        "lines": [],
        "output": "",
        "error": "",
        "started_at": _utc_now_iso(),
        "finished_at": None,
        "_started_mono": time.monotonic(),
    }
    _ACTIVE_SCRIPT_RUNS[run_id] = state
    _prune_old_script_runs()

    def _on_line(ln: str) -> None:
        buf: List[str] = state["lines"]
        if len(buf) < _MAX_OUTPUT_LINES:
            buf.append(ln)

    async def _runner() -> None:
        try:
            res = await run_script_subprocess(
                norm_path,
                timeout_seconds=timeout_seconds,
                extra_env=extra_env,
                on_output=_on_line,
            )
            state["ok"] = bool(res.get("ok"))
            state["exit_code"] = res.get("exit_code")
            state["timed_out"] = bool(res.get("timed_out"))
            state["duration_ms"] = int(res.get("duration_ms") or 0)
            state["output"] = str(res.get("output") or "")
            state["error"] = str(res.get("error") or "")
            state["status"] = "finished"
        except asyncio.CancelledError:
            state["ok"] = False
            state["exit_code"] = -1
            state["duration_ms"] = int((time.monotonic() - state["_started_mono"]) * 1000)
            state["output"] = "\n".join(state["lines"])
            state["error"] = "已手动中止脚本执行"
            state["status"] = "cancelled"
        except Exception as exc:
            state["ok"] = False
            state["exit_code"] = -1
            state["duration_ms"] = int((time.monotonic() - state["_started_mono"]) * 1000)
            state["output"] = "\n".join(state["lines"])
            state["error"] = redact_sensitive_text(str(exc))
            state["status"] = "failed"
        finally:
            state["finished_at"] = _utc_now_iso()
            _ACTIVE_SCRIPT_TASKS.pop(run_id, None)

    task = asyncio.create_task(_runner(), name=f"script-run-{run_id}")
    _ACTIVE_SCRIPT_TASKS[run_id] = task
    return get_script_run(run_id) or {}


def get_script_run(run_id: str) -> Optional[Dict[str, Any]]:
    st = _ACTIVE_SCRIPT_RUNS.get(str(run_id or "").strip())
    if not st:
        return None
    is_running = st.get("status") == "running"
    output = "\n".join(st["lines"]) if is_running else str(st.get("output") or "\n".join(st["lines"]))
    duration_ms = (
        int((time.monotonic() - st["_started_mono"]) * 1000)
        if is_running
        else int(st.get("duration_ms") or 0)
    )
    return {
        "run_id": st["run_id"],
        "path": st["path"],
        "status": st["status"],
        "ok": st["ok"],
        "exit_code": st["exit_code"],
        "timed_out": st["timed_out"],
        "duration_ms": duration_ms,
        "interpreter": st["interpreter"],
        "output": output,
        "line_count": len(st["lines"]),
        "error": st["error"],
        "started_at": st["started_at"],
        "finished_at": st["finished_at"],
    }


async def stop_script_run(run_id: str) -> Optional[Dict[str, Any]]:
    clean_id = str(run_id or "").strip()
    st = _ACTIVE_SCRIPT_RUNS.get(clean_id)
    if not st:
        return None
    task = _ACTIVE_SCRIPT_TASKS.get(clean_id)
    if task is not None and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
        except Exception:
            pass
    return get_script_run(clean_id)
