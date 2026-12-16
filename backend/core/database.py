from __future__ import annotations

import os
import sqlite3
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


def init_engine() -> None:
    global _engine, _SessionLocal
    if _engine is not None and _SessionLocal is not None:
        return

    settings = get_settings()
    engine = create_engine(
        settings.database_url,
        echo=False,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA cache_size=-8000")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.close()

    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    ensure_schema_migrations(engine)


def ensure_schema_migrations(engine: Optional[Engine] = None) -> None:
    """Apply lightweight, idempotent SQLite column additions for upgrades."""
    target = engine or _engine
    if target is None or not target.url.drivername.startswith("sqlite"):
        return
    try:
        with target.begin() as conn:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()
            }
            if cols and "totp_recovery_codes" not in cols:
                conn.execute(text("ALTER TABLE users ADD COLUMN totp_recovery_codes TEXT"))
    except Exception:
        pass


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
