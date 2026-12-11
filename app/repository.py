from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.config import Settings
from app.db import get_connection
from app.schemas import PeriodType


class ConflictError(Exception):
    def __init__(self, message: str, active_entry: dict[str, Any] | None = None):
        super().__init__(message)
        self.active_entry = active_entry


class NotFoundError(Exception):
    pass


class ValidationError(Exception):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_iso_utc(dt: datetime | None) -> str | None:
    utc = _as_utc(dt)
    if utc is None:
        return None
    return utc.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def _compute_elapsed(row: dict[str, Any], now_utc: datetime) -> int:
    status = row["status"]
    if status == "completed":
        return int(row["duration_seconds"] or 0)
    acc = int(row["accumulated_seconds"] or 0)
    last_resumed = _as_utc(row["last_resumed_at"])
    if status == "running" and last_resumed is not None:
        delta = int((now_utc - last_resumed).total_seconds())
        return acc + max(0, delta)
    return acc


def _serialize_entry(row: dict[str, Any], now_utc: datetime | None = None) -> dict[str, Any]:
    now = now_utc or _utc_now()
    elapsed = _compute_elapsed(row, now)
    return {
        "id": int(row["id"]),
        "project_id": int(row["project_id"]),
        "project_slug": row["project_slug"],
        "project_name": row["project_name"],
        "project_color": row["project_color"],
        "description": row["description"] or "",
        "started_at": _to_iso_utc(row["started_at"]),
        "ended_at": _to_iso_utc(row["ended_at"]),
        "last_resumed_at": _to_iso_utc(row["last_resumed_at"]),
        "accumulated_seconds": int(row["accumulated_seconds"] or 0),
        "duration_seconds": int(row["duration_seconds"] or 0),
        "elapsed_seconds": elapsed,
        "status": row["status"],
    }


_ENTRY_SELECT = """
    SELECT
        te.id,
        te.project_id,
        p.slug AS project_slug,
        p.name AS project_name,
        p.color AS project_color,
        te.description,
        te.started_at,
        te.ended_at,
        te.last_resumed_at,
        te.accumulated_seconds,
        te.duration_seconds,
        te.status
    FROM time_entries te
    JOIN projects p ON p.id = te.project_id
"""


def _period_bounds_utc(
    period: PeriodType,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> tuple[datetime | None, datetime | None]:
    if start_utc is not None or end_utc is not None:
        return _as_utc(start_utc), _as_utc(end_utc)

    if period == "all":
        return None, None

    local_now = datetime.now().astimezone()
    if period == "today":
        local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == "week":
        days_since_monday = local_now.weekday()
        local_start = (local_now - timedelta(days=days_since_monday)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    elif period == "month":
        local_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        return None, None

    return local_start.astimezone(timezone.utc), None


def _get_project_by_slug(cur: Any, slug: str) -> dict[str, Any]:
    cur.execute("SELECT id, slug, name, color FROM projects WHERE slug = %s", (slug.strip().lower(),))
    row = cur.fetchone()
    if not row:
        raise NotFoundError(f"Unknown project: {slug}")
    return row


def _get_active_row(cur: Any) -> dict[str, Any] | None:
    cur.execute(
        _ENTRY_SELECT
        + " WHERE te.status IN ('running', 'paused') ORDER BY te.started_at DESC LIMIT 1"
    )
    return cur.fetchone()


def list_projects(settings: Settings | None = None) -> list[dict[str, Any]]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, slug, name, color FROM projects ORDER BY id ASC")
            return list(cur.fetchall())


def get_active_timer(settings: Settings | None = None) -> dict[str, Any] | None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            row = _get_active_row(cur)
            if not row:
                return None
            return _serialize_entry(row)


def _finalize_entry_row(cur: Any, row: dict[str, Any], now_utc: datetime, description: str | None = None) -> None:
    final_seconds = _compute_elapsed(row, now_utc)
    final_desc = row["description"] if description is None else description.strip()
    cur.execute(
        """
        UPDATE time_entries
        SET status = 'completed',
            ended_at = %s,
            last_resumed_at = NULL,
            accumulated_seconds = %s,
            duration_seconds = %s,
            description = %s,
            updated_at = NOW()
        WHERE id = %s
        """,
        (now_utc, final_seconds, final_seconds, final_desc, row["id"]),
    )


def start_timer(
    project_slug: str,
    description: str = "",
    stop_active: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    now_utc = _utc_now()
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            project = _get_project_by_slug(cur, project_slug)
            active = _get_active_row(cur)
            if active is not None:
                if not stop_active:
                    raise ConflictError(
                        f"A timer is already active for {active['project_name']}.",
                        active_entry=_serialize_entry(active, now_utc),
                    )
                _finalize_entry_row(cur, active, now_utc)

            cur.execute(
                """
                INSERT INTO time_entries
                    (project_id, description, started_at, ended_at, last_resumed_at,
                     accumulated_seconds, duration_seconds, status)
                VALUES (%s, %s, %s, NULL, %s, 0, 0, 'running')
                RETURNING id
                """,
                (project["id"], description.strip(), now_utc, now_utc),
            )
            entry_id = cur.fetchone()["id"]
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (entry_id,))
            return _serialize_entry(cur.fetchone(), now_utc)


def pause_timer(settings: Settings | None = None) -> dict[str, Any]:
    now_utc = _utc_now()
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            active = _get_active_row(cur)
            if active is None:
                raise NotFoundError("No active timer to pause.")
            if active["status"] == "paused":
                return _serialize_entry(active, now_utc)

            elapsed = _compute_elapsed(active, now_utc)
            cur.execute(
                """
                UPDATE time_entries
                SET status = 'paused',
                    accumulated_seconds = %s,
                    last_resumed_at = NULL,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (elapsed, active["id"]),
            )
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (active["id"],))
            return _serialize_entry(cur.fetchone(), now_utc)


def resume_timer(settings: Settings | None = None) -> dict[str, Any]:
    now_utc = _utc_now()
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            active = _get_active_row(cur)
            if active is None:
                raise NotFoundError("No active timer to resume.")
            if active["status"] == "running":
                return _serialize_entry(active, now_utc)

            cur.execute(
                """
                UPDATE time_entries
                SET status = 'running',
                    last_resumed_at = %s,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (now_utc, active["id"]),
            )
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (active["id"],))
            return _serialize_entry(cur.fetchone(), now_utc)


def stop_timer(description: str | None = None, settings: Settings | None = None) -> dict[str, Any]:
    now_utc = _utc_now()
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            active = _get_active_row(cur)
            if active is None:
                raise NotFoundError("No active timer to stop.")
            _finalize_entry_row(cur, active, now_utc, description=description)
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (active["id"],))
            return _serialize_entry(cur.fetchone(), now_utc)


def discard_timer(settings: Settings | None = None) -> dict[str, Any]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            active = _get_active_row(cur)
            if active is None:
                raise NotFoundError("No active timer to discard.")
            serialized = _serialize_entry(active)
            cur.execute("DELETE FROM time_entries WHERE id = %s", (active["id"],))
            return serialized


def create_manual_entry(
    project_slug: str,
    duration_minutes: float,
    description: str = "",
    ended_at: datetime | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    duration_seconds = max(1, int(round(duration_minutes * 60)))
    end_utc = _as_utc(ended_at) or _utc_now()
    start_utc = end_utc - timedelta(seconds=duration_seconds)

    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            project = _get_project_by_slug(cur, project_slug)
            cur.execute(
                """
                INSERT INTO time_entries
                    (project_id, description, started_at, ended_at, last_resumed_at,
                     accumulated_seconds, duration_seconds, status)
                VALUES (%s, %s, %s, %s, NULL, %s, %s, 'completed')
                RETURNING id
                """,
                (project["id"], description.strip(), start_utc, end_utc, duration_seconds, duration_seconds),
            )
            entry_id = cur.fetchone()["id"]
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (entry_id,))
            return _serialize_entry(cur.fetchone())


def update_entry(
    entry_id: int,
    project_slug: str | None = None,
    description: str | None = None,
    duration_seconds: int | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (entry_id,))
            row = cur.fetchone()
            if not row:
                raise NotFoundError(f"Time entry {entry_id} not found.")

            updates: list[str] = []
            params: list[Any] = []

            if project_slug is not None:
                project = _get_project_by_slug(cur, project_slug)
                updates.append("project_id = %s")
                params.append(project["id"])

            if description is not None:
                updates.append("description = %s")
                params.append(description.strip())

            if duration_seconds is not None:
                if row["status"] != "completed":
                    raise ValidationError("Cannot edit duration of an active timer.")
                updates.append("duration_seconds = %s")
                params.append(duration_seconds)
                updates.append("accumulated_seconds = %s")
                params.append(duration_seconds)
                new_ended = _as_utc(row["started_at"]) + timedelta(seconds=duration_seconds)
                updates.append("ended_at = %s")
                params.append(new_ended)

            if updates:
                updates.append("updated_at = NOW()")
                params.append(entry_id)
                cur.execute(f"UPDATE time_entries SET {', '.join(updates)} WHERE id = %s", tuple(params))

            cur.execute(_ENTRY_SELECT + " WHERE te.id = %s", (entry_id,))
            return _serialize_entry(cur.fetchone())


def delete_entry(entry_id: int, settings: Settings | None = None) -> None:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM time_entries WHERE id = %s", (entry_id,))
            if cur.rowcount == 0:
                raise NotFoundError(f"Time entry {entry_id} not found.")


def list_entries(
    period: PeriodType = "all",
    project_slug: str | None = None,
    search: str | None = None,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    limit: int = 200,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    bound_start, bound_end = _period_bounds_utc(period, start_utc, end_utc)
    where = ["te.status = 'completed'"]
    params: list[Any] = []

    if bound_start is not None:
        where.append("te.started_at >= %s")
        params.append(bound_start)
    if bound_end is not None:
        where.append("te.started_at < %s")
        params.append(bound_end)
    if project_slug:
        where.append("p.slug = %s")
        params.append(project_slug.strip().lower())
    if search:
        where.append("te.description ILIKE %s")
        params.append(f"%{search.strip()}%")

    sql = (
        _ENTRY_SELECT
        + " WHERE "
        + " AND ".join(where)
        + " ORDER BY te.started_at DESC LIMIT %s"
    )
    params.append(max(1, min(limit, 1000)))

    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()
            now_utc = _utc_now()
            return [_serialize_entry(r, now_utc) for r in rows]


def get_summary(
    period: PeriodType = "today",
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    bound_start, bound_end = _period_bounds_utc(period, start_utc, end_utc)
    where = ["te.status = 'completed'"]
    params: list[Any] = []

    if bound_start is not None:
        where.append("te.started_at >= %s")
        params.append(bound_start)
    if bound_end is not None:
        where.append("te.started_at < %s")
        params.append(bound_end)

    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, slug, name, color FROM projects ORDER BY id ASC")
            projects = list(cur.fetchall())

            cur.execute(
                f"""
                SELECT
                    te.project_id,
                    COALESCE(SUM(te.duration_seconds), 0) AS total_seconds,
                    COUNT(*) AS session_count
                FROM time_entries te
                WHERE {' AND '.join(where)}
                GROUP BY te.project_id
                """,
                tuple(params),
            )
            stats_by_project = {int(r["project_id"]): r for r in cur.fetchall()}

            active_row = _get_active_row(cur)
            active_entry = _serialize_entry(active_row) if active_row else None

    total_seconds = sum(int(r["total_seconds"] or 0) for r in stats_by_project.values())
    total_sessions = sum(int(r["session_count"] or 0) for r in stats_by_project.values())

    project_summaries = []
    for p in projects:
        stat = stats_by_project.get(int(p["id"]))
        p_seconds = int(stat["total_seconds"]) if stat else 0
        p_sessions = int(stat["session_count"]) if stat else 0
        pct = round((p_seconds / total_seconds) * 100, 1) if total_seconds > 0 else 0.0
        project_summaries.append(
            {
                "id": int(p["id"]),
                "slug": p["slug"],
                "name": p["name"],
                "color": p["color"],
                "total_seconds": p_seconds,
                "session_count": p_sessions,
                "percentage": pct,
            }
        )

    return {
        "period": period,
        "total_seconds": total_seconds,
        "session_count": total_sessions,
        "projects": project_summaries,
        "active_entry": active_entry,
    }


def get_note(note_date: date, settings: Settings | None = None) -> dict[str, Any]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT content, updated_at FROM daily_notes WHERE note_date = %s",
                (note_date,),
            )
            row = cur.fetchone()
    return {
        "date": note_date.isoformat(),
        "content": row["content"] if row else "",
        "updated_at": _to_iso_utc(row["updated_at"]) if row else None,
    }


def list_notes(
    before: date,
    start: date | None = None,
    limit: int = 14,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """Non-empty notes in [start, before), newest first."""
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT note_date, content, updated_at FROM daily_notes
                WHERE note_date < %s
                  AND (%s::date IS NULL OR note_date >= %s::date)
                  AND btrim(content) <> ''
                ORDER BY note_date DESC
                LIMIT %s
                """,
                (before, start, start, limit),
            )
            rows = cur.fetchall()
    return [
        {
            "date": row["note_date"].isoformat(),
            "content": row["content"],
            "updated_at": _to_iso_utc(row["updated_at"]),
        }
        for row in rows
    ]


def save_note(note_date: date, content: str, settings: Settings | None = None) -> dict[str, Any]:
    with get_connection(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO daily_notes (note_date, content, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (note_date) DO UPDATE SET
                    content = EXCLUDED.content,
                    updated_at = NOW()
                RETURNING content, updated_at
                """,
                (note_date, content),
            )
            row = cur.fetchone()
    return {
        "date": note_date.isoformat(),
        "content": row["content"],
        "updated_at": _to_iso_utc(row["updated_at"]),
    }
