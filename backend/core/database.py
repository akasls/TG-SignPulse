from __future__ import annotations

import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base, sessionmaker

from backend.core.config import get_settings

Base = declarative_base()

_engine: Optional[Engine] = None
_SessionLocal: Optional[sessionmaker] = None
_engine_lock = threading.Lock()


def init_engine() -> None:
    global _engine, _SessionLocal
    if _engine is not None and _SessionLocal is not None:
        return

    with _engine_lock:
        if _engine is not None and _SessionLocal is not None:
            return

        settings = get_settings()
        is_sqlite = str(settings.database_url or "").startswith("sqlite")
        connect_args = {"check_same_thread": False, "timeout": 30} if is_sqlite else {}
        engine = create_engine(
            settings.database_url,
            echo=False,
            connect_args=connect_args,
        )

        if is_sqlite:
            @event.listens_for(engine, "connect")
            def set_sqlite_pragma(dbapi_connection, connection_record):
                del connection_record
                cursor = dbapi_connection.cursor()
                try:
                    # Note: PRAGMA foreign_keys=ON is intentionally not forced globally
                    # because legacy TaskLog records (and existing regression tests) may
                    # store task_id rows without a parent row in the legacy tasks table.
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA busy_timeout=30000")
                    cursor.execute("PRAGMA synchronous=NORMAL")
                    cursor.execute("PRAGMA cache_size=-8000")
                    cursor.execute("PRAGMA temp_store=MEMORY")
                    cursor.execute("PRAGMA wal_autocheckpoint=1000")
                    cursor.execute("PRAGMA journal_size_limit=67108864")
                finally:
                    cursor.close()

        _engine = engine
        _SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        ensure_schema_migrations(engine)


def ensure_schema_migrations(engine: Optional[Engine] = None) -> None:
    """Apply lightweight, idempotent SQLite column additions and performance indexes."""
    target = engine or _engine
    if target is None or not target.url.drivername.startswith("sqlite"):
        return
    try:
        with target.begin() as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table'")
                ).fetchall()
            }
            if "users" in tables:
                cols = {
                    row[1]
                    for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
                }
                if cols and "totp_recovery_codes" not in cols:
                    conn.execute(
                        text("ALTER TABLE users ADD COLUMN totp_recovery_codes TEXT")
                    )

            if "proxy_nodes" in tables:
                p_cols = {
                    row[1]
                    for row in conn.execute(text("PRAGMA table_info(proxy_nodes)")).fetchall()
                }
                if p_cols:
                    for col_name in ("check_count", "success_count", "flood_count"):
                        if col_name not in p_cols:
                            conn.execute(
                                text(
                                    f"ALTER TABLE proxy_nodes ADD COLUMN {col_name} INTEGER NOT NULL DEFAULT 0"
                                )
                            )

            index_ddls = (
                (
                    "login_logs",
                    "CREATE INDEX IF NOT EXISTS ix_login_logs_created_at ON login_logs (created_at)",
                ),
                (
                    "task_logs",
                    "CREATE INDEX IF NOT EXISTS ix_task_logs_task_started ON task_logs (task_id, started_at)",
                ),
                (
                    "workflow_run_history",
                    "CREATE INDEX IF NOT EXISTS ix_wf_hist_wf_created ON workflow_run_history (workflow_id, created_at)",
                ),
                (
                    "workflow_run_history",
                    "CREATE INDEX IF NOT EXISTS ix_wf_hist_acc_created ON workflow_run_history (account_name, created_at)",
                ),
                (
                    "workflow_run_history",
                    "CREATE INDEX IF NOT EXISTS ix_wf_hist_created_id ON workflow_run_history (created_at, id)",
                ),
                (
                    "loot_items",
                    "CREATE INDEX IF NOT EXISTS ix_loot_items_status_expires ON loot_items (status, expires_at)",
                ),
                (
                    "ephemeral_joins",
                    "CREATE INDEX IF NOT EXISTS ix_ephemeral_joins_status_leave ON ephemeral_joins (status, leave_after_at)",
                ),
                (
                    "proxy_nodes",
                    "CREATE INDEX IF NOT EXISTS ix_proxy_nodes_enabled_status ON proxy_nodes (enabled, status)",
                ),
                (
                    "loot_redeem_rules",
                    "CREATE INDEX IF NOT EXISTS ix_loot_redeem_rules_enabled ON loot_redeem_rules (enabled)",
                ),
                (
                    "alpha_drops",
                    "CREATE INDEX IF NOT EXISTS ix_alpha_drops_status_score ON alpha_drops (status, score)",
                ),
                (
                    "alpha_drops",
                    "CREATE INDEX IF NOT EXISTS ix_alpha_drops_created_at ON alpha_drops (created_at)",
                ),
                (
                    "ephemeral_joins",
                    "CREATE INDEX IF NOT EXISTS ix_ephemeral_joins_created_at ON ephemeral_joins (created_at)",
                ),
            )
            for table_name, ddl in index_ddls:
                if table_name in tables:
                    conn.execute(text(ddl))
    except Exception as exc:
        import logging
        from backend.core.logging_utils import redact_sensitive_text

        logging.getLogger("backend.database").warning(
            "SQLite schema migration skipped: %s", redact_sensitive_text(str(exc))
        )


def get_engine() -> Engine:
    if _engine is None:
        init_engine()
    return _engine  # type: ignore[return-value]


def get_session_local() -> sessionmaker:
    if _SessionLocal is None:
        init_engine()
    return _SessionLocal  # type: ignore[return-value]


def get_db():
    session_local = get_session_local()
    db = session_local()
    try:
        yield db
    finally:
        db.close()


def backup_sqlite_database(
    *, max_backups: int = 7, backup_dir: Optional[Path] = None
) -> Optional[Path]:
    """Create an online crash-consistent SQLite backup and rotate older snapshots."""
    from sqlalchemy.engine.url import make_url

    settings = get_settings()
    try:
        parsed_url = get_engine().url
    except Exception:
        parsed_url = make_url(str(settings.database_url or ""))

    if not parsed_url.drivername.startswith("sqlite"):
        return None

    raw_db_path = str(parsed_url.database or "").strip()
    if not raw_db_path or raw_db_path == ":memory:":
        return None

    src_path = Path(raw_db_path).resolve()
    if not src_path.exists() or not src_path.is_file():
        return None

    target_dir = (backup_dir or (settings.resolve_base_dir() / "backups")).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    import uuid

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    tmp_path = target_dir / f".app_{stamp}_{uuid.uuid4().hex[:8]}.sqlite3.tmp"
    final_path = target_dir / f"app_{stamp}.sqlite3"

    src_conn = None
    dst_conn = None
    try:
        src_conn = sqlite3.connect(str(src_path), timeout=30)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=30)
        src_conn.backup(dst_conn)
    except Exception:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
            dst_conn = None
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    tmp_path.replace(final_path)
    try:
        os.chmod(final_path, 0o600)
    except OSError:
        pass

    keep = max(1, int(max_backups))
    existing = sorted(target_dir.glob("app_*.sqlite3"), key=lambda p: p.name, reverse=True)
    for stale in existing[keep:]:
        try:
            stale.unlink()
        except OSError:
            pass

    return final_path


def list_sqlite_backups(*, backup_dir: Optional[Path] = None) -> list[dict]:
    """List existing rolling SQLite backup snapshots (metadata only, newest first)."""
    settings = get_settings()
    target_dir = (backup_dir or (settings.resolve_base_dir() / "backups")).resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(target_dir.glob("app_*.sqlite3"), key=lambda p: p.name, reverse=True):
        try:
            st = path.stat()
            items.append(
                {
                    "filename": path.name,
                    "size_bytes": int(st.st_size),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
        except OSError:
            continue
    return items


_SAFE_SQLITE_BACKUP_RE = re.compile(r"^app_[A-Za-z0-9_.-]{6,64}\.sqlite3$")


def _resolve_sqlite_backup_file(filename: str, backup_dir: Optional[Path] = None) -> Path:
    clean = str(filename or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean or not _SAFE_SQLITE_BACKUP_RE.match(clean):
        raise ValueError("非法的数据库热备文件名")
    settings = get_settings()
    target_dir = (backup_dir or (settings.resolve_base_dir() / "backups")).resolve()
    candidate = (target_dir / clean).resolve()
    if candidate.parent != target_dir:
        raise ValueError("非法的数据库热备路径")
    return candidate


def delete_sqlite_backup(filename: str, *, backup_dir: Optional[Path] = None) -> bool:
    """Safely delete a named SQLite hot-backup snapshot."""
    target = _resolve_sqlite_backup_file(filename, backup_dir=backup_dir)
    if not target.exists() or not target.is_file():
        return False
    target.unlink()
    return True


def restore_sqlite_backup(
    filename: str, *, backup_dir: Optional[Path] = None, create_safety_backup: bool = True
) -> dict:
    """Verify and restore a SQLite hot-backup snapshot online using SQLite backup API."""
    from sqlalchemy.engine.url import make_url

    backup_path = _resolve_sqlite_backup_file(filename, backup_dir=backup_dir)
    if not backup_path.exists() or not backup_path.is_file():
        raise FileNotFoundError(f"数据库热备文件不存在: {backup_path.name}")

    # 1. Verify SQLite snapshot integrity before touching live DB
    verify_conn = None
    try:
        verify_conn = sqlite3.connect(str(backup_path), timeout=30)
        row = verify_conn.execute("PRAGMA quick_check").fetchone()
        if not row or str(row[0]).lower() != "ok":
            raise ValueError(f"热备文件校验失败: {row[0] if row else 'corrupted'}")
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"热备文件已损坏或非有效 SQLite 数据库: {exc}") from exc
    finally:
        if verify_conn is not None:
            verify_conn.close()

    # 2. Resolve live SQLite DB path
    settings = get_settings()
    try:
        engine = get_engine()
        parsed_url = engine.url
    except Exception:
        engine = None
        parsed_url = make_url(str(settings.database_url or ""))

    if not parsed_url.drivername.startswith("sqlite"):
        raise ValueError("当前数据库不是 SQLite，无法执行热备恢复")
    raw_db_path = str(parsed_url.database or "").strip()
    if not raw_db_path or raw_db_path == ":memory:":
        raise ValueError("内存 SQLite 数据库不支持热备恢复")
    live_path = Path(raw_db_path).resolve()

    # 3. Create an automatic safety backup of the current live DB first
    safety_path = None
    if create_safety_backup and live_path.exists():
        safety_path = backup_sqlite_database(max_backups=10, backup_dir=backup_dir)

    if engine is not None:
        engine.dispose()

    src_conn = None
    dst_conn = None
    try:
        src_conn = sqlite3.connect(str(backup_path), timeout=30)
        dst_conn = sqlite3.connect(str(live_path), timeout=30)
        src_conn.backup(dst_conn)
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    if engine is not None:
        ensure_schema_migrations(engine)

    return {
        "restored": backup_path.name,
        "safety_backup": safety_path.name if safety_path else None,
    }
