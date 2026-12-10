from __future__ import annotations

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


@contextmanager
def get_connection(settings: Settings | None = None, *, ensure_init: bool = True) -> Iterator[psycopg.Connection]:
    cfg = settings or get_settings()
    if ensure_init:
        ensure_db_initialized(cfg)
    dsn = _require_db_url(cfg)
    conn = psycopg.connect(dsn, row_factory=dict_row)
    try:
        with conn.cursor() as cur:
            cur.execute("SET TIME ZONE 'UTC'")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
