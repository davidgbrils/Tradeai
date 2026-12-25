"""SQLite session management with WAL mode, foreign keys, backup, and restore."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from nexus.config import get_settings
from nexus.db.models import Base

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
    finally:
        cursor.close()


def create_nexus_engine(db_path: Path | None = None) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite WAL safety."""
    settings = get_settings()
    resolved = db_path if db_path is not None else settings.resolved_db_path
    resolved.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{resolved.as_posix()}"
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 5.0},
        pool_pre_ping=True,
        future=True,
    )
    event.listen(engine, "connect", _configure_sqlite_pragmas)
    return engine


def get_engine() -> Engine:
    """Return lazily initialized singleton SQLAlchemy engine."""
    global _engine, _session_factory
    if _engine is None:
        _engine = create_nexus_engine()
        _session_factory = sessionmaker(
            bind=_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _engine


def SessionLocal() -> Session:
    """Create a new SQLAlchemy Session bound to the singleton engine."""
    global _session_factory
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory()


def reset_engine(db_path: Path | None = None) -> Engine:
    """Dispose current engine and optionally rebind to a new SQLite path."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = create_nexus_engine(db_path)
    _session_factory = sessionmaker(
        bind=_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    return _engine


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a managed SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(engine: Engine | None = None) -> None:
    """Ensure database directory exists and create missing tables (for dev/tests)."""
    target_engine = engine if engine is not None else get_engine()
    Base.metadata.create_all(bind=target_engine)


def check_db_health(engine: Engine | None = None) -> dict[str, Any]:
    """Run lightweight SQLite health and WAL verification checks."""
    target_engine = engine if engine is not None else get_engine()
    with target_engine.connect() as conn:
        journal_mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
        foreign_keys = conn.execute(text("PRAGMA foreign_keys;")).scalar()
        busy_timeout = conn.execute(text("PRAGMA busy_timeout;")).scalar()
        integrity = conn.execute(text("PRAGMA quick_check;")).scalar()
        table_count = conn.execute(
            text("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
        ).scalar()
    return {
        "ok": integrity == "ok",
        "journal_mode": str(journal_mode).lower(),
        "foreign_keys": bool(foreign_keys),
        "busy_timeout_ms": int(busy_timeout or 0),
        "integrity": str(integrity),
        "table_count": int(table_count or 0),
    }


def backup_sqlite(target_path: str | Path, source_path: str | Path | None = None) -> Path:
    """Create a consistent online backup of the WAL-mode SQLite database."""
    settings = get_settings()
    src = Path(source_path).resolve() if source_path else settings.resolved_db_path
    dst = Path(target_path).resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source SQLite database not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(dst.suffix + ".tmp")

    src_conn = sqlite3.connect(str(src), timeout=5.0)
    dst_conn = sqlite3.connect(str(tmp_dst))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    shutil.move(str(tmp_dst), str(dst))
    return dst


def restore_sqlite(source_path: str | Path, target_path: str | Path | None = None) -> Path:
    """Validate and restore a SQLite backup file atomically."""
    settings = get_settings()
    src = Path(source_path).resolve()
    dst = Path(target_path).resolve() if target_path else settings.resolved_db_path
    if not src.exists():
        raise FileNotFoundError(f"Backup SQLite file not found: {src}")

    # Verify integrity before touching the live database.
    check_conn = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    try:
        integrity = check_conn.execute("PRAGMA integrity_check;").fetchone()
        if not integrity or integrity[0] != "ok":
            raise ValueError(f"Backup failed integrity check: {integrity}")
    finally:
        check_conn.close()

    global _engine, _session_factory
    if _engine is not None and dst == settings.resolved_db_path:
        _engine.dispose()
        _engine = None
        _session_factory = None

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(dst.suffix + ".restore_tmp")
    shutil.copy2(str(src), str(tmp_dst))

    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(dst) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    shutil.move(str(tmp_dst), str(dst))
    return dst
