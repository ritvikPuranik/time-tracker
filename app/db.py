from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from app.config import Settings, get_settings

DEFAULT_PROJECTS = [
    ("prelist", "Prelist", "#6366f1"),
    ("mercor", "Mercor", "#10b981"),
    ("content", "Content", "#f59e0b"),
    ("other", "Other", "#64748b"),
]

_initialized_urls: set[str] = set()


def _require_db_url(settings: Settings) -> str:
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return settings.database_url


_idle: dict[str, list[psycopg.Connection]] = {}
_idle_lock = threading.Lock()
_MAX_IDLE = 4


def _checkout(dsn: str) -> psycopg.Connection:
    """Reuse a warm connection when one is idle; opening a new one to Neon costs a TLS handshake."""
    while True:
        with _idle_lock:
            conn = _idle.get(dsn, []).pop() if _idle.get(dsn) else None
        if conn is None:
            break
        if conn.closed:
            continue
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return conn
        except Exception:
            # Stale (e.g. the database suspended while idle): drop it and try the next one.
            try:
                conn.close()
            except Exception:
                pass
    conn = psycopg.connect(dsn, row_factory=dict_row, prepare_threshold=None)
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
    conn.commit()
    return conn


def _checkin(dsn: str, conn: psycopg.Connection) -> None:
    if conn.closed or conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        conn.close()
        return
    with _idle_lock:
        pool = _idle.setdefault(dsn, [])
        if len(pool) < _MAX_IDLE:
            pool.append(conn)
            return
    conn.close()


@contextmanager
def get_connection(settings: Settings | None = None, *, ensure_init: bool = True) -> Iterator[psycopg.Connection]:
    cfg = settings or get_settings()
    if ensure_init:
        ensure_db_initialized(cfg)
    dsn = _require_db_url(cfg)
    conn = _checkout(dsn)
    try:
        yield conn
        conn.commit()
    except BaseException:
        try:
            conn.rollback()
        except Exception:
            conn.close()
        raise
    finally:
        _checkin(dsn, conn)


def init_db(settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    dsn = _require_db_url(cfg)
    with get_connection(cfg, ensure_init=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id SERIAL PRIMARY KEY,
                    slug VARCHAR(64) NOT NULL UNIQUE,
                    name VARCHAR(120) NOT NULL,
                    color VARCHAR(16) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS time_entries (
                    id BIGSERIAL PRIMARY KEY,
                    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
                    description TEXT NOT NULL DEFAULT '',
                    started_at TIMESTAMPTZ NOT NULL,
                    ended_at TIMESTAMPTZ NULL,
                    last_resumed_at TIMESTAMPTZ NULL,
                    accumulated_seconds INTEGER NOT NULL DEFAULT 0,
                    duration_seconds INTEGER NOT NULL DEFAULT 0,
                    status VARCHAR(16) NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'paused', 'completed')),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_time_entries_status ON time_entries(status)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_time_entries_started_at ON time_entries(started_at)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_time_entries_project_started ON time_entries(project_id, started_at)"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_notes (
                    note_date DATE PRIMARY KEY,
                    content TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            for slug, name, color in DEFAULT_PROJECTS:
                cur.execute(
                    """
                    INSERT INTO projects (slug, name, color)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (slug) DO UPDATE SET
                        name = EXCLUDED.name,
                        color = EXCLUDED.color
                    """,
                    (slug, name, color),
                )
    _initialized_urls.add(dsn)


def ensure_db_initialized(settings: Settings | None = None) -> None:
    cfg = settings or get_settings()
    dsn = _require_db_url(cfg)
    if dsn not in _initialized_urls:
        init_db(cfg)
